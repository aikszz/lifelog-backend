import logging
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.utils import timezone
from rest_framework.exceptions import APIException

from .models import AccountChallenge, AccountProfile, DeviceSession

CODE_LIFETIME = timedelta(minutes=10)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_CODE_ATTEMPTS = 5
SESSION_INACTIVITY = timedelta(days=30)
logger = logging.getLogger("api.account_security")


class AccountAPIError(APIException):
    status_code = 400
    default_detail = "The request could not be completed."
    default_code = "account_error"

    def __init__(self, code, message, status_code=None, details=None):
        self.api_code = code
        self.api_message = message
        self.api_details = details
        if status_code is not None:
            self.status_code = status_code
        super().__init__(message, code)


def _deliver_code(purpose, code, recipient):
    descriptions = {
        AccountChallenge.Purpose.REGISTER: "verify your LifeLog email address",
        AccountChallenge.Purpose.PASSWORD_RESET: "reset your LifeLog password",
        AccountChallenge.Purpose.LOGIN_VERIFICATION: "verify this LifeLog login",
        AccountChallenge.Purpose.LOGIN_2FA: "complete your LifeLog sign-in",
        AccountChallenge.Purpose.EMAIL_CHANGE: "confirm your new LifeLog email address",
        AccountChallenge.Purpose.TWO_FACTOR_SETUP: "confirm two-factor authentication setup",
        AccountChallenge.Purpose.TWO_FACTOR_DISABLE: "confirm two-factor authentication disable",
    }
    send_mail(
        subject="Your LifeLog verification code",
        message=f"Your code to {descriptions[purpose]} is {code}. "
                "It expires in 10 minutes. If you did not request this, ignore this email.",
        from_email=None,
        recipient_list=[recipient],
        fail_silently=False,
    )


def issue_challenge(user, purpose, *, recipient=None, pending_email="", device_id="", device_name=""):
    now = timezone.now()
    challenge = (
        AccountChallenge.objects.filter(user=user, purpose=purpose)
        .order_by("-created_at")
        .first()
    )
    if challenge and now - challenge.last_sent_at < RESEND_COOLDOWN:
        retry_after = max(1, int((RESEND_COOLDOWN - (now - challenge.last_sent_at)).total_seconds()))
        raise AccountAPIError(
            "resend_cooldown",
            "Please wait before requesting another code.",
            status_code=429,
            details={"retry_after_seconds": retry_after},
        )

    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        _deliver_code(purpose, code, recipient or user.email)
    except Exception as exc:
        logger.error(
            "Verification email delivery failed for challenge purpose %s (error type %s).",
            purpose,
            type(exc).__name__,
        )
        raise AccountAPIError(
            "email_delivery_failed",
            "The verification email could not be sent. Please try again later.",
            status_code=503,
        ) from exc
    values = {
        "code_hash": make_password(code),
        "expires_at": now + CODE_LIFETIME,
        "last_sent_at": now,
        "attempts": 0,
        "pending_email": pending_email,
        "device_id": device_id,
        "device_name": device_name,
    }
    if challenge:
        for key, value in values.items():
            setattr(challenge, key, value)
        challenge.save(update_fields=list(values))
    else:
        challenge = AccountChallenge.objects.create(user=user, purpose=purpose, **values)
    return challenge


def verify_challenge(challenge, code):
    from django.db import transaction

    error = None
    with transaction.atomic():
        challenge = AccountChallenge.objects.select_for_update().get(pk=challenge.pk)
        if challenge.attempts >= MAX_CODE_ATTEMPTS:
            error = AccountAPIError(
                "attempts_exceeded",
                "Too many incorrect verification attempts. Request a new code.",
                status_code=429,
            )
        elif challenge.expires_at <= timezone.now():
            error = AccountAPIError("code_expired", "The verification code has expired.")
        elif not check_password(code, challenge.code_hash):
            challenge.attempts += 1
            challenge.save(update_fields=["attempts"])
            if challenge.attempts >= MAX_CODE_ATTEMPTS:
                error = AccountAPIError(
                    "attempts_exceeded",
                    "Too many incorrect verification attempts. Request a new code.",
                    status_code=429,
                )
            else:
                error = AccountAPIError("invalid_code", "The verification code is invalid.")
    if error:
        raise error


def create_device_session(user, *, device_id="", device_name=""):
    now = timezone.now()
    return DeviceSession.objects.create(
        user=user,
        device_id=device_id[:255],
        device_name=device_name[:100],
        last_activity_at=now,
        expires_at=now + SESSION_INACTIVITY,
    )


def issue_tokens(user, device_session):
    from rest_framework_simplejwt.tokens import RefreshToken

    refresh = RefreshToken.for_user(user)
    refresh["session_id"] = str(device_session.pk)
    return {"refresh": str(refresh), "access": str(refresh.access_token)}


def ensure_profile(user):
    profile, _ = AccountProfile.objects.get_or_create(
        user=user,
        defaults={"last_activity_at": user.last_login},
    )
    return profile
