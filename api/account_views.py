import hmac
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, password_validation
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, permissions, serializers, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from .account_security import (
    AccountAPIError, SESSION_INACTIVITY, create_device_session, ensure_profile, issue_challenge,
    issue_tokens, verify_challenge,
)
from .models import (
    AccountChallenge, AccountProfile, CalendarEvent, DeviceSession, LifeItem,
    Reminder, Subscription, Task,
)
from .serializers import (
    AccountSettingsSerializer, CalendarEventSerializer, DeviceSessionSerializer,
    LifeItemSerializer, ReminderSerializer, RegisterSerializer,
    SubscriptionSerializer, TaskSerializer, UserProfileSerializer,
)

User = get_user_model()


class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            user = serializer.save()
            ensure_profile(user)
            challenge = issue_challenge(user, AccountChallenge.Purpose.REGISTER)
        return Response(
            {
                "id": user.pk,
                "email": user.email,
                "email_verified": False,
                "verification_required": True,
                "challenge_id": challenge.pk,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginInputSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True)
    device_id = serializers.CharField(required=False, allow_blank=True, max_length=255)
    device_name = serializers.CharField(required=False, allow_blank=True, max_length=100)


class ChallengeCodeSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    code = serializers.RegexField(r"^\d{6}$")


class ChallengeIdSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField()


class EmailVerificationSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(required=False)
    email = serializers.EmailField(required=False)
    code = serializers.RegexField(r"^\d{6}$")

    def validate(self, attrs):
        if ("challenge_id" in attrs) == ("email" in attrs):
            raise serializers.ValidationError("Provide exactly one of challenge_id or email.")
        return attrs


class EmailInputSerializer(serializers.Serializer):
    email = serializers.EmailField()


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = LoginInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(
            request,
            username=serializer.validated_data["username"],
            password=serializer.validated_data["password"],
        )
        if user is None:
            raise AccountAPIError("invalid_credentials", "The username or password is incorrect.", 401)

        profile = ensure_profile(user)
        if not profile.email_verified:
            raise AccountAPIError(
                "email_unverified",
                "Verify your email address before signing in.",
                403,
            )

        device = {
            "device_id": serializer.validated_data.get("device_id", ""),
            "device_name": serializer.validated_data.get("device_name", ""),
        }
        if profile.two_factor_enabled:
            purpose = AccountChallenge.Purpose.LOGIN_2FA
        elif (
            profile.last_activity_at is not None
            and timezone.now() - profile.last_activity_at > timedelta(days=30)
        ):
            purpose = AccountChallenge.Purpose.LOGIN_VERIFICATION
        else:
            session = create_device_session(user, **device)
            profile.last_activity_at = session.last_activity_at
            profile.save(update_fields=["last_activity_at"])
            return Response(issue_tokens(user, session))

        challenge = issue_challenge(user, purpose, **device)
        return Response(
            {
                "verification_required": True,
                "challenge_id": challenge.pk,
                "purpose": purpose,
                "email": user.email,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class VerifyRegistrationView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailVerificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if "challenge_id" in serializer.validated_data:
            challenge = _get_challenge(
                serializer.validated_data["challenge_id"],
                AccountChallenge.Purpose.REGISTER,
            )
        else:
            user = User.objects.filter(email__iexact=serializer.validated_data["email"]).first()
            challenge = (
                AccountChallenge.objects.filter(user=user, purpose=AccountChallenge.Purpose.REGISTER)
                .order_by("-created_at")
                .first()
                if user is not None else None
            )
            if challenge is None:
                raise AccountAPIError("invalid_code", "The verification code is invalid or expired.", 400)
        verify_challenge(challenge, serializer.validated_data["code"])
        profile = ensure_profile(challenge.user)
        profile.email_verified = True
        profile.save(update_fields=["email_verified"])
        challenge.delete()
        return Response({"email_verified": True})


class ResendChallengeView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = ChallengeIdSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge = AccountChallenge.objects.filter(pk=serializer.validated_data["challenge_id"]).first()
        if challenge is None or challenge.purpose == AccountChallenge.Purpose.PASSWORD_RESET:
            raise AccountAPIError("invalid_code", "The verification request is invalid or expired.", 400)
        renewed = issue_challenge(
            challenge.user,
            challenge.purpose,
            pending_email=challenge.pending_email,
            device_id=challenge.device_id,
            device_name=challenge.device_name,
        )
        return Response(
            {"challenge_id": renewed.pk, "expires_in_seconds": 600},
            status=status.HTTP_202_ACCEPTED,
        )


class EmailVerificationResendView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=serializer.validated_data["email"]).first()
        if user is not None and not ensure_profile(user).email_verified:
            try:
                issue_challenge(user, AccountChallenge.Purpose.REGISTER)
            except AccountAPIError as exc:
                if exc.api_code != "resend_cooldown":
                    raise
        return Response(
            {"message": "If the account needs verification, a code has been sent."},
            status=status.HTTP_200_OK,
        )


class PasswordResetRequestView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=serializer.validated_data["email"]).first()
        if user is not None and ensure_profile(user).email_verified:
            try:
                issue_challenge(user, AccountChallenge.Purpose.PASSWORD_RESET)
            except AccountAPIError as exc:
                if exc.api_code != "resend_cooldown":
                    raise
        return Response(
            {"message": "If an account with that email exists, a reset code has been sent."},
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.RegexField(r"^\d{6}$")
    new_password = serializers.CharField(write_only=True, validators=[password_validation.validate_password])


class PasswordResetConfirmView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=serializer.validated_data["email"]).first()
        challenge = None
        if user is not None:
            challenge = AccountChallenge.objects.filter(
                user=user, purpose=AccountChallenge.Purpose.PASSWORD_RESET
            ).order_by("-created_at").first()
        if challenge is None:
            raise AccountAPIError("invalid_code", "The verification code is invalid or expired.", 400)
        verify_challenge(challenge, serializer.validated_data["code"])
        with transaction.atomic():
            user.set_password(serializer.validated_data["new_password"])
            user.save(update_fields=["password"])
            DeviceSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=timezone.now())
            challenge.delete()
        return Response({"password_reset": True})


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, validators=[password_validation.validate_password])


class ChangePasswordView(APIView):
    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        if not request.user.check_password(serializer.validated_data["current_password"]):
            raise AccountAPIError("wrong_password", "The current password is incorrect.", 400)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        DeviceSession.objects.filter(user=request.user, revoked_at__isnull=True).update(revoked_at=timezone.now())
        return Response({"password_changed": True, "sessions_revoked": True})


class ChangeEmailStartSerializer(serializers.Serializer):
    new_email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate_new_email(self, value):
        if User.objects.filter(email__iexact=value).exclude(pk=self.context["request"].user.pk).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value.strip().lower()


class ChangeEmailStartView(APIView):
    def post(self, request):
        serializer = ChangeEmailStartSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        if not request.user.check_password(serializer.validated_data["password"]):
            raise AccountAPIError("wrong_password", "The password is incorrect.", 400)
        challenge = issue_challenge(
            request.user,
            AccountChallenge.Purpose.EMAIL_CHANGE,
            recipient=serializer.validated_data["new_email"],
            pending_email=serializer.validated_data["new_email"],
        )
        return Response(
            {"challenge_id": challenge.pk, "email": challenge.pending_email, "expires_in_seconds": 600},
            status=status.HTTP_202_ACCEPTED,
        )


class ChangeEmailConfirmView(APIView):
    def post(self, request):
        serializer = ChallengeCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge = _get_challenge(
            serializer.validated_data["challenge_id"], AccountChallenge.Purpose.EMAIL_CHANGE,
            user=request.user,
        )
        verify_challenge(challenge, serializer.validated_data["code"])
        if User.objects.filter(email__iexact=challenge.pending_email).exclude(pk=request.user.pk).exists():
            raise AccountAPIError("email_in_use", "That email address is already in use.", 400)
        request.user.email = challenge.pending_email
        request.user.save(update_fields=["email"])
        challenge.delete()
        return Response({"email": request.user.email, "email_verified": True})


class TwoFactorSetupView(APIView):
    def post(self, request):
        profile = ensure_profile(request.user)
        if not profile.email_verified:
            raise AccountAPIError("email_unverified", "Verify your email before enabling two-factor authentication.", 403)
        if profile.two_factor_enabled:
            raise AccountAPIError("two_factor_already_enabled", "Two-factor authentication is already enabled.", 400)
        challenge = issue_challenge(request.user, AccountChallenge.Purpose.TWO_FACTOR_SETUP)
        return Response(
            {"challenge_id": challenge.pk, "expires_in_seconds": 600},
            status=status.HTTP_202_ACCEPTED,
        )


class TwoFactorConfirmView(APIView):
    def post(self, request):
        serializer = ChallengeCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge = _get_challenge(
            serializer.validated_data["challenge_id"], AccountChallenge.Purpose.TWO_FACTOR_SETUP,
            user=request.user,
        )
        verify_challenge(challenge, serializer.validated_data["code"])
        profile = ensure_profile(request.user)
        profile.two_factor_enabled = True
        profile.save(update_fields=["two_factor_enabled"])
        challenge.delete()
        return Response({"two_factor_enabled": True})


class TwoFactorDisableStartView(APIView):
    def post(self, request):
        password = request.data.get("password")
        if not isinstance(password, str) or not request.user.check_password(password):
            raise AccountAPIError("wrong_password", "The password is incorrect.", 400)
        profile = ensure_profile(request.user)
        if not profile.two_factor_enabled:
            raise AccountAPIError("two_factor_not_enabled", "Two-factor authentication is not enabled.", 400)
        challenge = issue_challenge(request.user, AccountChallenge.Purpose.TWO_FACTOR_DISABLE)
        return Response(
            {"challenge_id": challenge.pk, "expires_in_seconds": 600},
            status=status.HTTP_202_ACCEPTED,
        )


class TwoFactorDisableConfirmView(APIView):
    def post(self, request):
        serializer = ChallengeCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge = _get_challenge(
            serializer.validated_data["challenge_id"], AccountChallenge.Purpose.TWO_FACTOR_DISABLE,
            user=request.user,
        )
        verify_challenge(challenge, serializer.validated_data["code"])
        profile = ensure_profile(request.user)
        profile.two_factor_enabled = False
        profile.save(update_fields=["two_factor_enabled"])
        challenge.delete()
        return Response({"two_factor_enabled": False})


class LoginVerificationView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = ChallengeCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge = AccountChallenge.objects.filter(pk=serializer.validated_data["challenge_id"]).first()
        if challenge is None or challenge.purpose not in (
            AccountChallenge.Purpose.LOGIN_2FA,
            AccountChallenge.Purpose.LOGIN_VERIFICATION,
        ):
            raise AccountAPIError("invalid_code", "The verification code is invalid or expired.", 400)
        verify_challenge(challenge, serializer.validated_data["code"])
        user = challenge.user
        session = create_device_session(
            user,
            device_id=challenge.device_id,
            device_name=challenge.device_name,
        )
        profile = ensure_profile(user)
        profile.last_activity_at = session.last_activity_at
        profile.save(update_fields=["last_activity_at"])
        challenge.delete()
        return Response(issue_tokens(user, session))


class UserProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserProfileSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_object(self):
        ensure_profile(self.request.user)
        return self.request.user


class ProfilePhotoDeleteView(APIView):
    def delete(self, request):
        profile = ensure_profile(request.user)
        if profile.profile_photo:
            profile.profile_photo.delete(save=False)
            profile.profile_photo = None
            profile.save(update_fields=["profile_photo"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserSettingsView(generics.RetrieveUpdateAPIView):
    serializer_class = AccountSettingsSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return ensure_profile(self.request.user)


class SessionListView(APIView):
    def get(self, request):
        sessions = DeviceSession.objects.filter(
            user=request.user, revoked_at__isnull=True, expires_at__gt=timezone.now()
        )
        return Response(DeviceSessionSerializer(sessions, many=True, context={"request": request}).data)


class SessionRevokeView(APIView):
    def delete(self, request, session_id):
        device_session = DeviceSession.objects.filter(user=request.user, pk=session_id).first()
        if device_session is None:
            raise AccountAPIError("session_not_found", "The session was not found.", 404)
        if device_session.revoked_at is None:
            device_session.revoked_at = timezone.now()
            device_session.save(update_fields=["revoked_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class RevokeAllSessionsView(APIView):
    def post(self, request):
        count = DeviceSession.objects.filter(user=request.user, revoked_at__isnull=True).update(
            revoked_at=timezone.now()
        )
        return Response({"revoked_sessions": count})


class AccountDeleteView(APIView):
    def delete(self, request):
        password = request.data.get("password")
        if not isinstance(password, str) or not request.user.check_password(password):
            raise AccountAPIError("wrong_password", "The password is incorrect.", 400)
        user = request.user
        stored_files = []
        profile = getattr(user, "account_profile", None)
        if profile and profile.profile_photo:
            stored_files.append(profile.profile_photo.name)
        stored_files.extend(
            user.life_items.exclude(original_file="").values_list("original_file", flat=True)
        )
        OutstandingToken.objects.filter(user=user).delete()
        user.delete()
        for name in stored_files:
            if name:
                default_storage.delete(name)
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserExportView(APIView):
    def get(self, request):
        user = request.user
        profile = ensure_profile(user)
        data = {
            "user": {
                "id": user.pk,
                "username": user.username,
                "email": user.email,
                "email_verified": profile.email_verified,
                "first_name": user.first_name,
                "last_name": user.last_name,
            },
            "profile": UserProfileSerializer(user, context={"request": request}).data,
            "settings": AccountSettingsSerializer(profile).data,
            "life_items": LifeItemSerializer(user.life_items.all(), many=True, context={"request": request}).data,
            "tasks": TaskSerializer(user.tasks.all(), many=True).data,
            "calendar_events": CalendarEventSerializer(user.calendar_events.all(), many=True).data,
            "reminders": ReminderSerializer(user.reminders.all(), many=True).data,
            "subscriptions": SubscriptionSerializer(user.subscriptions.all(), many=True).data,
        }
        response = Response({
            "format": "lifelog-json-v1",
            "exported_at": timezone.now(),
            "data": data,
        })
        response["Content-Disposition"] = 'attachment; filename="lifelog-export.json"'
        return response


class TemporaryAccountListView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        expected_token = settings.ACCOUNT_LIST_EXPORT_TOKEN
        provided_token = request.headers.get("X-Account-Export-Token", "")
        if not expected_token:
            raise AccountAPIError(
                "account_export_unavailable",
                "The temporary account export is not configured.",
                status_code=503,
            )
        if not provided_token or not hmac.compare_digest(provided_token, expected_token):
            raise AccountAPIError(
                "invalid_export_token",
                "A valid account export token is required.",
                status_code=401,
            )

        accounts = User.objects.order_by("pk").values(
            "id",
            "username",
            "email",
            "is_active",
            "is_staff",
            "date_joined",
            "account_profile__email_verified",
        )
        return Response({
            "accounts": [
                {
                    "id": account["id"],
                    "username": account["username"],
                    "email": account["email"],
                    "is_active": account["is_active"],
                    "is_staff": account["is_staff"],
                    "date_joined": account["date_joined"],
                    "email_verified": account["account_profile__email_verified"],
                }
                for account in accounts
            ]
        })


class DashboardView(APIView):
    def get(self, request):
        user = request.user
        now = timezone.now()
        profile = ensure_profile(user)
        today = timezone.localdate(timezone=ZoneInfo(profile.time_zone))
        items = user.life_items.filter(status__in=[LifeItem.Status.UPCOMING, LifeItem.Status.EXPIRING])
        open_tasks = user.tasks.filter(status=Task.Status.OPEN)
        completed_tasks = user.tasks.filter(status=Task.Status.COMPLETED)
        events = user.calendar_events.filter(start_date__gte=now).select_related("life_item")
        reminders = user.reminders.filter(
            status=Reminder.Status.SCHEDULED, notification_time__gte=now
        ).select_related("life_item")
        subscriptions = user.subscriptions.filter(
            status=Subscription.Status.ACTIVE,
            next_renewal_date__gte=today,
        ).select_related("life_item")

        def serialize(queryset, serializer_class):
            return serializer_class(queryset, many=True, context={"request": request}).data

        return Response({
            "summary": {
                "life_items": user.life_items.count(),
                "upcoming_life_items": items.count(),
                "open_tasks": open_tasks.count(),
                "completed_tasks": completed_tasks.count(),
                "upcoming_events": events.count(),
                "upcoming_reminders": reminders.count(),
                "active_subscriptions": user.subscriptions.filter(status=Subscription.Status.ACTIVE).count(),
            },
            "upcoming": {
                "life_items": serialize(items, LifeItemSerializer),
                "tasks": {
                    "open": serialize(open_tasks.select_related("life_item"), TaskSerializer),
                    "completed": serialize(completed_tasks.select_related("life_item"), TaskSerializer),
                },
                "calendar_events": serialize(events, CalendarEventSerializer),
                "reminders": serialize(reminders, ReminderSerializer),
                "subscriptions": serialize(subscriptions, SubscriptionSerializer),
            },
        })


class TokenRefreshView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        raw_refresh = request.data.get("refresh")
        if not isinstance(raw_refresh, str):
            raise AccountAPIError("invalid_token", "A refresh token is required.", 401)
        try:
            token = RefreshToken(raw_refresh)
        except TokenError:
            raise AccountAPIError("invalid_token", "The refresh token is invalid or expired.", 401)
        session_id = token.get("session_id")
        device_session = DeviceSession.objects.filter(pk=session_id, user_id=token.get("user_id")).first()
        now = timezone.now()
        if (
            device_session is None
            or device_session.revoked_at is not None
            or device_session.expires_at <= now
        ):
            raise AccountAPIError(
                "session_expired",
                "This session has expired or was revoked. Please sign in again.",
                401,
            )
        serializer = TokenRefreshSerializer(data={"refresh": raw_refresh})
        serializer.is_valid(raise_exception=True)
        device_session.last_activity_at = now
        device_session.expires_at = now + SESSION_INACTIVITY
        device_session.save(update_fields=["last_activity_at", "expires_at"])
        profile = ensure_profile(device_session.user)
        profile.last_activity_at = now
        profile.save(update_fields=["last_activity_at"])
        return Response(serializer.validated_data)


def _get_challenge(challenge_id, purpose, user=None):
    challenge = AccountChallenge.objects.filter(pk=challenge_id, purpose=purpose).first()
    if challenge is None or (user is not None and challenge.user_id != user.pk):
        raise AccountAPIError("invalid_code", "The verification code is invalid or expired.", 400)
    return challenge
