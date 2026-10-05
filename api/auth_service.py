import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from .account_security import AccountAPIError, CODE_LIFETIME, RESEND_COOLDOWN
from .models import AccountProfile, AuthLoginAttempt, DeviceSession, EmailCode

User = get_user_model()
logger = logging.getLogger("api.auth")
LOGIN_WINDOW = timedelta(minutes=15)
EMAIL_SEND_WINDOW = timedelta(hours=1)
MAX_LOGIN_ATTEMPTS = 5
MAX_EMAIL_SENDS_PER_RECIPIENT = 5
MAX_EMAIL_SENDS_PER_IP = 10


def normalize_email(email):
    return email.strip().lower()


def _secret_hash(value):
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _request_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.META.get("REMOTE_ADDR", "") or "unknown"


def _matching_email_users(email):
    normalized = normalize_email(email)
    return list(
        User.objects.annotate(normalized_email=Lower(Trim("email")))
        .filter(normalized_email=normalized)
        .order_by("pk")
    )


def _new_username(email):
    local_part = normalize_email(email).split("@", 1)[0][:100] or "lifelog"
    username = local_part
    counter = 1
    while User.objects.filter(username__iexact=username).exists():
        suffix = f"-{counter}"
        username = f"{local_part[:150 - len(suffix)]}{suffix}"
        counter += 1
    return username


def _validate_password(password):
    if (
        len(password) < 8
        or not any(char.isupper() for char in password)
        or not any(char.islower() for char in password)
        or not any(char.isdigit() for char in password)
        or not any(not char.isalnum() for char in password)
    ):
        raise ValidationError({
            "password": [
                "Password must be at least 8 characters and include uppercase, lowercase, "
                "number, and symbol characters."
            ]
        })


def _get_or_create_profile(user):
    profile, _ = AccountProfile.objects.get_or_create(
        user=user,
        defaults={"status": AccountProfile.Status.ACTIVE},
    )
    return profile


def _device_info(request, device_id="", device_name=""):
    return {
        "device_id": device_id[:255],
        "device_name": device_name[:100],
        "user_agent": request.META.get("HTTP_USER_AGENT", "")[:512],
    }


def _access_token(user, device_session):
    access = AccessToken.for_user(user)
    access["session_id"] = str(device_session.pk)
    return str(access)


def _store_refresh_token(device_session):
    refresh = secrets.token_urlsafe(48)
    device_session.token_hash = hashlib.sha256(refresh.encode("utf-8")).hexdigest()
    device_session.save(update_fields=["token_hash"])
    return refresh


def create_session_tokens(user, request, *, device_id="", device_name=""):
    now = timezone.now()
    device_session = DeviceSession.objects.create(
        user=user,
        device_id=device_id[:255],
        device_name=device_name[:100],
        device_info=_device_info(request, device_id, device_name),
        last_activity_at=now,
        expires_at=now + timedelta(days=30),
    )
    profile = _get_or_create_profile(user)
    profile.last_active_at = now
    profile.last_activity_at = now
    profile.save(update_fields=["last_active_at", "last_activity_at"])
    refresh = _store_refresh_token(device_session)
    logger.info("auth_event event=login_success user_id=%s", user.pk)
    return {
        "access": _access_token(user, device_session),
        "refresh": refresh,
        "device_session": device_session,
    }


def _deliver_code(purpose, code, recipient):
    descriptions = {
        EmailCode.Purpose.SIGNUP: "create your LifeLog account",
        EmailCode.Purpose.LOGIN: "verify your LifeLog login",
        EmailCode.Purpose.RESET: "reset your LifeLog password",
        EmailCode.Purpose.CHANGE_EMAIL: "confirm your new LifeLog email address",
    }
    send_mail(
        subject="Your LifeLog verification code",
        message=(
            f"Your code to {descriptions[purpose]} is {code}. "
            "It expires in 10 minutes. If you didn't request this, you can ignore this email."
        ),
        from_email=None,
        recipient_list=[recipient],
        fail_silently=False,
    )


def issue_email_code(
    user,
    purpose,
    request,
    *,
    recipient=None,
    pending_email="",
    device_id="",
    device_name="",
):
    recipient = normalize_email(recipient or user.email)
    recipient_hash = _secret_hash(recipient)
    ip_hash = _secret_hash(_request_ip(request))
    now = timezone.now()

    with transaction.atomic():
        AccountProfile.objects.select_for_update().get_or_create(user=user)
        latest = EmailCode.objects.filter(
            user=user,
            purpose=purpose,
            used_at__isnull=True,
        ).order_by("-created_at").first()
        if latest and now - latest.created_at < RESEND_COOLDOWN:
            seconds = max(1, int((RESEND_COOLDOWN - (now - latest.created_at)).total_seconds()))
            raise AccountAPIError(
                "resend_cooldown",
                "Please wait before requesting another code.",
                status_code=429,
                details={"retry_after_seconds": seconds},
            )

        sent_to_email = EmailCode.objects.filter(
            recipient_hash=recipient_hash,
            created_at__gte=now - EMAIL_SEND_WINDOW,
        ).count()
        sent_from_ip = EmailCode.objects.filter(
            request_ip_hash=ip_hash,
            created_at__gte=now - EMAIL_SEND_WINDOW,
        ).count()
        if sent_to_email >= MAX_EMAIL_SENDS_PER_RECIPIENT or sent_from_ip >= MAX_EMAIL_SENDS_PER_IP:
            raise AccountAPIError(
                "email_send_limit",
                "The code request limit has been reached. Try again later.",
                status_code=429,
                details={"retry_after_seconds": int(EMAIL_SEND_WINDOW.total_seconds())},
            )

        code = f"{secrets.randbelow(1_000_000):06d}"
        try:
            _deliver_code(purpose, code, recipient)
        except Exception as exc:
            logger.error(
                "auth_event event=email_delivery_failed purpose=%s error_type=%s",
                purpose,
                type(exc).__name__,
            )
            raise AccountAPIError(
                "email_delivery_failed",
                "The verification email could not be sent. Please try again later.",
                status_code=503,
            ) from exc

        EmailCode.objects.filter(
            user=user,
            purpose=purpose,
            used_at__isnull=True,
        ).update(used_at=now)
        code_record = EmailCode.objects.create(
            user=user,
            purpose=purpose,
            code_hash=make_password(code),
            recipient_hash=recipient_hash,
            request_ip_hash=ip_hash,
            pending_email=pending_email,
            device_id=device_id[:255],
            device_name=device_name[:100],
            expires_at=now + CODE_LIFETIME,
        )
    logger.info("auth_event event=email_code_sent purpose=%s", purpose)
    return code_record


def verify_email_code(code_id, purpose, code, *, user=None):
    error = None
    verified_record = None
    with transaction.atomic():
        code_record = EmailCode.objects.select_for_update().filter(
            pk=code_id,
            purpose=purpose,
            used_at__isnull=True,
        ).first()
        if code_record is None or (user is not None and code_record.user_id != user.pk):
            error = AccountAPIError("invalid_code", "Wrong code.")
        elif code_record.expires_at <= timezone.now():
            code_record.used_at = timezone.now()
            code_record.save(update_fields=["used_at"])
            error = AccountAPIError("code_expired", "Code expired, request a new one.")
        elif code_record.attempts >= 5:
            code_record.used_at = timezone.now()
            code_record.save(update_fields=["used_at"])
            error = AccountAPIError("attempts_exceeded", "Too many attempts.", status_code=429)
        elif not check_password_value(code, code_record.code_hash):
            code_record.attempts += 1
            update_fields = ["attempts"]
            if code_record.attempts >= 5:
                code_record.used_at = timezone.now()
                update_fields.append("used_at")
            code_record.save(update_fields=update_fields)
            logger.info("auth_event event=email_code_failed purpose=%s", purpose)
            if code_record.attempts >= 5:
                error = AccountAPIError("attempts_exceeded", "Too many attempts.", status_code=429)
            else:
                error = AccountAPIError("invalid_code", "Wrong code.")
        else:
            code_record.used_at = timezone.now()
            code_record.save(update_fields=["used_at"])
            verified_record = code_record
    if error:
        raise error
    return verified_record


def check_password_value(raw, encoded):
    from django.contrib.auth.hashers import check_password

    return check_password(raw, encoded)


def _login_lock(email_hash, ip_hash, now):
    cutoff = now - LOGIN_WINDOW
    account_attempts = AuthLoginAttempt.objects.filter(
        email_hash=email_hash, created_at__gte=cutoff
    ).order_by("created_at")
    ip_attempts = AuthLoginAttempt.objects.filter(
        ip_hash=ip_hash, created_at__gte=cutoff
    ).order_by("created_at")
    locked_sets = [
        attempts for attempts in (account_attempts, ip_attempts)
        if attempts.count() >= MAX_LOGIN_ATTEMPTS
    ]
    if not locked_sets:
        return None
    oldest = min(attempts.first().created_at for attempts in locked_sets)
    return max(1, int((oldest + LOGIN_WINDOW - now).total_seconds() // 60) + 1)


def _record_failed_login(email_hash, ip_hash):
    AuthLoginAttempt.objects.create(email_hash=email_hash, ip_hash=ip_hash)
    logger.info("auth_event event=login_failed")


def login_account(email, password, request, *, username="", device_id="", device_name=""):
    email = normalize_email(email)
    if username:
        username_user = User.objects.filter(username__iexact=username).first()
        if username_user is None:
            email = normalize_email(email or username)
            candidates = []
        else:
            email = normalize_email(username_user.email)
            candidates = [username_user]
    else:
        candidates = _matching_email_users(email)
    email_hash = _secret_hash(email)
    ip_hash = _secret_hash(_request_ip(request))
    now = timezone.now()
    wait_minutes = _login_lock(email_hash, ip_hash, now)
    if wait_minutes:
        raise AccountAPIError(
            "login_locked",
            f"Too many attempts, try again in {wait_minutes} minutes.",
            status_code=429,
            details={"retry_after_minutes": wait_minutes},
        )

    matches = [candidate for candidate in candidates if candidate.check_password(password)]
    if len(matches) != 1:
        _record_failed_login(email_hash, ip_hash)
        wait_minutes = _login_lock(email_hash, ip_hash, timezone.now())
        if wait_minutes:
            raise AccountAPIError(
                "login_locked",
                f"Too many attempts, try again in {wait_minutes} minutes.",
                status_code=429,
                details={"retry_after_minutes": wait_minutes},
            )
        raise AccountAPIError("invalid_credentials", "Email or password is incorrect.", 401)

    user = matches[0]
    profile = _get_or_create_profile(user)
    if not user.is_active or profile.deleted_at is not None:
        raise AccountAPIError("invalid_credentials", "Email or password is incorrect.", 401)
    AuthLoginAttempt.objects.filter(
        Q(email_hash=email_hash) | Q(ip_hash=ip_hash),
        created_at__gte=now - LOGIN_WINDOW,
    ).delete()

    if profile.status == AccountProfile.Status.PENDING:
        record = issue_email_code(
            user,
            EmailCode.Purpose.SIGNUP,
            request,
            device_id=device_id,
            device_name=device_name,
        )
        logger.info("auth_event event=pending_account_login user_id=%s", user.pk)
        return {
            "verification_required": True,
            "challenge_id": str(record.pk),
            "purpose": EmailCode.Purpose.SIGNUP,
            "email": user.email,
        }

    if (
        profile.two_factor_enabled
        or
        profile.last_active_at is not None
        and now - profile.last_active_at > timedelta(days=30)
    ):
        record = issue_email_code(
            user,
            EmailCode.Purpose.LOGIN,
            request,
            device_id=device_id,
            device_name=device_name,
        )
        return {
            "verification_required": True,
            "challenge_id": str(record.pk),
            "purpose": EmailCode.Purpose.LOGIN,
            "email": user.email,
        }
    return create_session_tokens(
        user,
        request,
        device_id=device_id,
        device_name=device_name,
    )


def register_account(*, name, email, password, request, device_id="", device_name=""):
    email = normalize_email(email)
    _validate_password(password)
    if not name.strip():
        raise ValidationError({"name": ["This field may not be blank."]})

    with transaction.atomic():
        matching_users = _matching_email_users(email)
        active_users = []
        pending_users = []
        for existing in matching_users:
            profile = _get_or_create_profile(existing)
            if profile.deleted_at is not None:
                if profile.deleted_at + timedelta(days=30) > timezone.now():
                    active_users.append(existing)
                else:
                    existing.delete()
                    continue
            elif profile.status == AccountProfile.Status.ACTIVE:
                active_users.append(existing)
            else:
                pending_users.append((existing, profile))
        if active_users:
            raise AccountAPIError(
                "account_exists",
                "An account with this email already exists. Log in or reset your password.",
                status_code=409,
                details={"actions": ["login", "forgot_password"]},
            )
        if len(pending_users) > 1:
            raise AccountAPIError(
                "duplicate_email_review",
                "This email is associated with multiple pending accounts. Contact support.",
                status_code=409,
            )
        if pending_users:
            user, profile = pending_users[0]
            user.email = email
            user.first_name = name.strip()[:150]
            user.set_password(password)
            user.is_active = True
            user.save(update_fields=["email", "first_name", "password", "is_active"])
            profile.status = AccountProfile.Status.PENDING
            profile.email_verified = False
            profile.email_verified_at = None
            profile.deleted_at = None
            profile.save(update_fields=["status", "email_verified", "email_verified_at", "deleted_at"])
        else:
            user = User.objects.create_user(
                username=_new_username(email),
                email=email,
                first_name=name.strip()[:150],
                password=password,
            )
            profile = AccountProfile.objects.create(
                user=user,
                status=AccountProfile.Status.PENDING,
                email_verified=False,
            )
        record = issue_email_code(
            user,
            EmailCode.Purpose.SIGNUP,
            request,
            device_id=device_id,
            device_name=device_name,
        )

    logger.info("auth_event event=signup_created user_id=%s", user.pk)
    return {
        "id": user.pk,
        "email": user.email,
        "email_verified": False,
        "verification_required": True,
        "challenge_id": str(record.pk),
    }


def confirm_signup(challenge_id, code, request, *, device_id="", device_name=""):
    record = verify_email_code(challenge_id, EmailCode.Purpose.SIGNUP, code)
    user = record.user
    profile = _get_or_create_profile(user)
    profile.status = AccountProfile.Status.ACTIVE
    profile.email_verified = True
    profile.email_verified_at = timezone.now()
    profile.last_active_at = timezone.now()
    profile.last_activity_at = profile.last_active_at
    profile.save(update_fields=[
        "status", "email_verified", "email_verified_at", "last_active_at", "last_activity_at",
    ])
    user.is_active = True
    user.save(update_fields=["is_active"])
    return create_session_tokens(
        user,
        request,
        device_id=device_id,
        device_name=device_name,
    )


def confirm_signup_by_email(email, code, request):
    email_hash = _secret_hash(normalize_email(email))
    records = EmailCode.objects.filter(
        recipient_hash=email_hash,
        purpose=EmailCode.Purpose.SIGNUP,
        used_at__isnull=True,
        user__account_profile__status=AccountProfile.Status.PENDING,
    ).order_by("-created_at")
    matching = [record for record in records if check_password_value(code, record.code_hash)]
    if len(matching) != 1:
        if records.exists():
            verify_email_code(records.first().pk, EmailCode.Purpose.SIGNUP, code)
        raise AccountAPIError("invalid_code", "Wrong code.")
    return confirm_signup(matching[0].pk, code, request)


def resend_signup_code(email, request):
    email = normalize_email(email)
    users = _matching_email_users(email)
    pending = [
        user for user in users
        if user.is_active
        and getattr(user, "account_profile", None) is not None
        and user.account_profile.status == AccountProfile.Status.PENDING
        and user.account_profile.deleted_at is None
    ]
    if len(pending) == 1:
        try:
            latest = EmailCode.objects.filter(
                user=pending[0], purpose=EmailCode.Purpose.SIGNUP
            ).order_by("-created_at").first()
            issue_email_code(
                pending[0],
                EmailCode.Purpose.SIGNUP,
                request,
                device_id=latest.device_id if latest else "",
                device_name=latest.device_name if latest else "",
            )
        except AccountAPIError as exc:
            if exc.api_code not in (
                "resend_cooldown",
                "email_send_limit",
                "email_delivery_failed",
            ):
                raise
    logger.info("auth_event event=signup_resend_requested")


def request_password_reset(email, request):
    users = _matching_email_users(normalize_email(email))
    if len(users) == 1:
        user = users[0]
        profile = _get_or_create_profile(user)
        if user.is_active and profile.status == AccountProfile.Status.ACTIVE and profile.deleted_at is None:
            try:
                issue_email_code(user, EmailCode.Purpose.RESET, request)
            except AccountAPIError as exc:
                if exc.api_code not in ("resend_cooldown", "email_send_limit", "email_delivery_failed"):
                    raise
                logger.warning("auth_event event=password_reset_email_failed code=%s", exc.api_code)
    return {"message": "If this email has an account, we sent a code."}


def confirm_password_reset(email, code_id, code, new_password):
    _validate_password(new_password)
    email = normalize_email(email)
    matching = _matching_email_users(email)
    records = EmailCode.objects.filter(
        purpose=EmailCode.Purpose.RESET,
        user__in=matching,
        recipient_hash=_secret_hash(email),
        used_at__isnull=True,
    )
    if code_id:
        records = records.filter(pk=code_id)
    matches = [record for record in records.order_by("-created_at") if check_password_value(code, record.code_hash)]
    record = matches[0] if len(matches) == 1 else None
    if record is None:
        if records.exists():
            verify_email_code(records.order_by("-created_at").first().pk, EmailCode.Purpose.RESET, code)
        raise AccountAPIError("invalid_code", "Wrong code.")
    verified = verify_email_code(record.pk, EmailCode.Purpose.RESET, code, user=record.user)
    user = verified.user
    user.set_password(new_password)
    user.save(update_fields=["password"])
    DeviceSession.objects.filter(user=user, revoked_at__isnull=True).update(
        revoked_at=timezone.now(),
        token_hash=None,
    )
    logger.info("auth_event event=password_reset user_id=%s", user.pk)


def begin_email_change(user, new_email, request):
    new_email = normalize_email(new_email)
    existing = _matching_email_users(new_email)
    if any(existing_user.pk != user.pk for existing_user in existing):
        raise AccountAPIError("email_in_use", "That email address is already in use.", 400)
    record = issue_email_code(
        user,
        EmailCode.Purpose.CHANGE_EMAIL,
        request,
        recipient=new_email,
        pending_email=new_email,
    )
    return record


def confirm_email_change(user, code_id, code):
    record = verify_email_code(code_id, EmailCode.Purpose.CHANGE_EMAIL, code, user=user)
    new_email = normalize_email(record.pending_email)
    if any(existing.pk != user.pk for existing in _matching_email_users(new_email)):
        raise AccountAPIError("email_in_use", "That email address is already in use.", 400)
    user.email = new_email
    user.save(update_fields=["email"])
    profile = _get_or_create_profile(user)
    profile.email_verified = True
    profile.email_verified_at = timezone.now()
    profile.save(update_fields=["email_verified", "email_verified_at"])


def restore_account(email, password, request, *, device_id="", device_name=""):
    users = _matching_email_users(normalize_email(email))
    eligible = [
        candidate for candidate in users
        if getattr(candidate, "account_profile", None) is not None
        and candidate.account_profile.deleted_at is not None
        and candidate.account_profile.deleted_at + timedelta(days=30) > timezone.now()
    ]
    matches = [candidate for candidate in eligible if candidate.check_password(password)]
    if len(matches) != 1:
        raise AccountAPIError("invalid_credentials", "Email or password is incorrect.", 401)
    user = matches[0]
    profile = _get_or_create_profile(user)
    user.is_active = True
    user.save(update_fields=["is_active"])
    profile.deleted_at = None
    profile.status = AccountProfile.Status.ACTIVE
    profile.email_verified = True
    profile.email_verified_at = profile.email_verified_at or timezone.now()
    profile.save(update_fields=["deleted_at", "status", "email_verified", "email_verified_at"])
    return create_session_tokens(user, request, device_id=device_id, device_name=device_name)


def refresh_session(raw_token):
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = timezone.now()
    with transaction.atomic():
        session = DeviceSession.objects.select_for_update().filter(
            token_hash=token_hash,
            revoked_at__isnull=True,
            expires_at__gt=now,
        ).select_related("user").first()
        if session is None:
            raise AccountAPIError(
                "session_expired",
                "This session has expired or was revoked. Please sign in again.",
                status_code=401,
            )
        session.last_activity_at = now
        session.expires_at = now + timedelta(days=30)
        next_refresh = secrets.token_urlsafe(48)
        session.token_hash = hashlib.sha256(next_refresh.encode("utf-8")).hexdigest()
        session.save(update_fields=["last_activity_at", "expires_at", "token_hash"])
        profile = _get_or_create_profile(session.user)
        profile.last_active_at = now
        profile.last_activity_at = now
        profile.save(update_fields=["last_active_at", "last_activity_at"])
        logger.info("auth_event event=session_refreshed user_id=%s", session.user_id)
        return {"access": _access_token(session.user, session), "refresh": next_refresh, "session": session}


def refresh_legacy_jwt(raw_token):
    try:
        token = RefreshToken(raw_token)
    except TokenError as exc:
        raise AccountAPIError("invalid_token", "The refresh token is invalid or expired.", 401) from exc
    session_id = token.get("session_id")
    session = DeviceSession.objects.filter(
        pk=session_id,
        user_id=token.get("user_id"),
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).select_related("user").first()
    if session is None:
        raise AccountAPIError(
            "session_expired",
            "This session has expired or was revoked. Please sign in again.",
            status_code=401,
        )
    tokens = refresh_session_for_device(session)
    token.blacklist()
    return tokens


def refresh_session_for_device(session):
    now = timezone.now()
    with transaction.atomic():
        session = DeviceSession.objects.select_for_update().get(pk=session.pk)
        if session.revoked_at is not None or session.expires_at <= now:
            raise AccountAPIError(
                "session_expired",
                "This session has expired or was revoked. Please sign in again.",
                status_code=401,
            )
        refresh = secrets.token_urlsafe(48)
        session.token_hash = hashlib.sha256(refresh.encode("utf-8")).hexdigest()
        session.last_activity_at = now
        session.expires_at = now + timedelta(days=30)
        session.save(update_fields=["token_hash", "last_activity_at", "expires_at"])
        profile = _get_or_create_profile(session.user)
        profile.last_active_at = now
        profile.last_activity_at = now
        profile.save(update_fields=["last_active_at", "last_activity_at"])
        return {"access": _access_token(session.user, session), "refresh": refresh, "session": session}


def logout_session(device_session):
    device_session.revoked_at = timezone.now()
    device_session.token_hash = None
    device_session.save(update_fields=["revoked_at", "token_hash"])
    logger.info("auth_event event=logout user_id=%s", device_session.user_id)


def logout_all_sessions(user):
    count = DeviceSession.objects.filter(user=user, revoked_at__isnull=True).update(
        revoked_at=timezone.now(),
        token_hash=None,
    )
    logger.info("auth_event event=logout_all user_id=%s count=%s", user.pk, count)
    return count
