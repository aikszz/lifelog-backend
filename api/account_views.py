import hmac
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.middleware.csrf import CsrfViewMiddleware, get_token
from django.utils import timezone
from rest_framework import generics, permissions, serializers, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .account_security import (
    AccountAPIError, create_device_session, ensure_profile, issue_challenge,
    issue_tokens, verify_challenge,
)
from . import auth_service
from .models import (
    AccountChallenge, AccountProfile, CalendarEvent, DeviceSession, EmailCode,
    LifeItem, Reminder, Subscription, Task,
)
from .serializers import (
    AccountSettingsSerializer, CalendarEventSerializer, DeviceSessionSerializer,
    LifeItemSerializer, ReminderSerializer,
    SubscriptionSerializer, TaskSerializer, UserProfileSerializer,
)

User = get_user_model()


class RegisterView(generics.CreateAPIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = RegistrationInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        result = auth_service.register_account(
            name=validated["name"],
            email=validated["email"],
            password=validated["password"],
            request=request,
            device_id=validated.get("device_id", ""),
            device_name=validated.get("device_name", ""),
        )
        result["client_type"] = validated["client_type"]
        return Response(result, status=status.HTTP_201_CREATED)


class RegistrationInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    confirm_password = serializers.CharField(write_only=True)
    device_id = serializers.CharField(required=False, allow_blank=True, max_length=255)
    device_name = serializers.CharField(required=False, allow_blank=True, max_length=100)
    client_type = serializers.ChoiceField(choices=["web", "mobile"], default="mobile")

    def validate(self, attrs):
        if attrs["password"] != attrs["confirm_password"]:
            raise serializers.ValidationError({"confirm_password": ["Passwords do not match."]})
        return attrs


class LoginInputSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False)
    username = serializers.CharField(required=False)
    password = serializers.CharField(write_only=True)
    device_id = serializers.CharField(required=False, allow_blank=True, max_length=255)
    device_name = serializers.CharField(required=False, allow_blank=True, max_length=100)
    client_type = serializers.ChoiceField(choices=["web", "mobile"], default="mobile")

    def validate(self, attrs):
        if not attrs.get("email") and not attrs.get("username"):
            raise serializers.ValidationError({"email": ["Enter your email address."]})
        if attrs.get("email") and attrs.get("username"):
            raise serializers.ValidationError("Provide email or username, not both.")
        return attrs


class ChallengeCodeSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    code = serializers.RegexField(r"^\d{6}$")
    client_type = serializers.ChoiceField(choices=["web", "mobile"], default="mobile")
    device_id = serializers.CharField(required=False, allow_blank=True, max_length=255)
    device_name = serializers.CharField(required=False, allow_blank=True, max_length=100)


class ChallengeIdSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField()


class EmailVerificationSerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField(required=False)
    email = serializers.EmailField(required=False)
    code = serializers.RegexField(r"^\d{6}$")
    client_type = serializers.ChoiceField(choices=["web", "mobile"], default="mobile")
    device_id = serializers.CharField(required=False, allow_blank=True, max_length=255)
    device_name = serializers.CharField(required=False, allow_blank=True, max_length=100)

    def validate(self, attrs):
        if ("challenge_id" in attrs) == ("email" in attrs):
            raise serializers.ValidationError("Provide exactly one of challenge_id or email.")
        return attrs


class EmailInputSerializer(serializers.Serializer):
    email = serializers.EmailField()


def _auth_token_response(tokens, request, *, client_type="mobile", status_code=status.HTTP_200_OK):
    response_data = {"access": tokens["access"]}
    response = Response(response_data, status=status_code)
    if client_type == "web":
        response.set_cookie(
            "refresh_token",
            tokens["refresh"],
            max_age=30 * 24 * 60 * 60,
            httponly=True,
            secure=not settings.DEBUG,
            samesite="Lax",
            path="/api/auth/",
        )
        csrf_token = get_token(request._request)
        response.set_cookie(
            settings.CSRF_COOKIE_NAME,
            csrf_token,
            max_age=30 * 24 * 60 * 60,
            httponly=False,
            secure=not settings.DEBUG,
            samesite="Lax",
            path="/",
        )
    else:
        response.data["refresh"] = tokens["refresh"]
    return response


def _enforce_cookie_csrf(request):
    if not request.COOKIES.get("refresh_token"):
        return
    middleware = CsrfViewMiddleware(lambda _request: None)
    middleware.process_request(request)
    rejected = middleware.process_view(request, lambda _request: None, (), {})
    if rejected is not None:
        raise AccountAPIError("csrf_failed", "CSRF validation failed.", status_code=403)


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = LoginInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        result = auth_service.login_account(
            email=validated.get("email", ""),
            username=validated.get("username", ""),
            password=validated["password"],
            request=request,
            device_id=validated.get("device_id", ""),
            device_name=validated.get("device_name", ""),
        )
        if result.get("verification_required"):
            result["client_type"] = validated["client_type"]
            return Response(result, status=status.HTTP_202_ACCEPTED)
        return _auth_token_response(
            result,
            request,
            client_type=validated["client_type"],
        )


class VerifyRegistrationView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailVerificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if "challenge_id" in serializer.validated_data:
            email_code = EmailCode.objects.filter(
                pk=serializer.validated_data["challenge_id"],
                purpose=EmailCode.Purpose.SIGNUP,
            ).first()
            if email_code:
                tokens = auth_service.confirm_signup(
                    email_code.pk,
                    serializer.validated_data["code"],
                    request,
                    device_id=(
                        serializer.validated_data.get("device_id", "")
                        or email_code.device_id
                    ),
                    device_name=(
                        serializer.validated_data.get("device_name", "")
                        or email_code.device_name
                    ),
                )
                return _auth_token_response(
                    tokens,
                    request,
                    client_type=serializer.validated_data["client_type"],
                )
            challenge = _get_challenge(
                serializer.validated_data["challenge_id"],
                AccountChallenge.Purpose.REGISTER,
            )
        else:
            tokens = auth_service.confirm_signup_by_email(
                serializer.validated_data["email"],
                serializer.validated_data["code"],
                request,
            )
            return _auth_token_response(
                tokens,
                request,
                client_type=serializer.validated_data["client_type"],
            )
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
        email_code = EmailCode.objects.filter(pk=serializer.validated_data["challenge_id"]).first()
        if email_code:
            if email_code.purpose not in (EmailCode.Purpose.SIGNUP, EmailCode.Purpose.LOGIN):
                raise AccountAPIError("invalid_code", "The verification request is invalid or expired.", 400)
            renewed = auth_service.issue_email_code(
                email_code.user,
                email_code.purpose,
                request,
                pending_email=email_code.pending_email,
                device_id=email_code.device_id,
                device_name=email_code.device_name,
            )
            return Response(
                {"challenge_id": str(renewed.pk), "expires_in_seconds": 600},
                status=status.HTTP_202_ACCEPTED,
            )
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
        auth_service.resend_signup_code(serializer.validated_data["email"], request)
        return Response(
            {"message": "If the account needs verification, a code has been sent."},
            status=status.HTTP_200_OK,
        )


class PasswordResetRequestView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = auth_service.request_password_reset(serializer.validated_data["email"], request)
        return Response(result, status=status.HTTP_200_OK)


class PasswordResetConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField()
    challenge_id = serializers.UUIDField(required=False)
    code = serializers.RegexField(r"^\d{6}$")
    new_password = serializers.CharField(write_only=True)
    confirm_password = serializers.CharField(write_only=True, required=False)

    def validate(self, attrs):
        if attrs.get("confirm_password") and attrs["new_password"] != attrs["confirm_password"]:
            raise serializers.ValidationError({"confirm_password": ["Passwords do not match."]})
        return attrs


class PasswordResetConfirmView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        auth_service.confirm_password_reset(
            serializer.validated_data["email"],
            serializer.validated_data.get("challenge_id"),
            serializer.validated_data["code"],
            serializer.validated_data["new_password"],
        )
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
        auth_service.logout_all_sessions(request.user)
        return Response({"password_changed": True, "sessions_revoked": True})


class ChangeEmailStartSerializer(serializers.Serializer):
    new_email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate_new_email(self, value):
        return auth_service.normalize_email(value)


class ChangeEmailStartView(APIView):
    def post(self, request):
        serializer = ChangeEmailStartSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        if not request.user.check_password(serializer.validated_data["password"]):
            raise AccountAPIError("wrong_password", "The password is incorrect.", 400)
        challenge = auth_service.begin_email_change(
            request.user,
            serializer.validated_data["new_email"],
            request,
        )
        return Response(
            {"challenge_id": challenge.pk, "email": challenge.pending_email, "expires_in_seconds": 600},
            status=status.HTTP_202_ACCEPTED,
        )


class ChangeEmailConfirmView(APIView):
    def post(self, request):
        serializer = ChallengeCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        auth_service.confirm_email_change(
            request.user,
            serializer.validated_data["challenge_id"],
            serializer.validated_data["code"],
        )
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
        email_code = EmailCode.objects.filter(
            pk=serializer.validated_data["challenge_id"],
            purpose__in=[EmailCode.Purpose.SIGNUP, EmailCode.Purpose.LOGIN],
        ).first()
        if email_code:
            if email_code.purpose == EmailCode.Purpose.SIGNUP:
                tokens = auth_service.confirm_signup(
                    email_code.pk,
                    serializer.validated_data["code"],
                    request,
                    device_id=(
                        serializer.validated_data.get("device_id", "")
                        or email_code.device_id
                    ),
                    device_name=(
                        serializer.validated_data.get("device_name", "")
                        or email_code.device_name
                    ),
                )
            else:
                auth_service.verify_email_code(
                    email_code.pk,
                    EmailCode.Purpose.LOGIN,
                    serializer.validated_data["code"],
                    user=email_code.user,
                )
                tokens = auth_service.create_session_tokens(
                    email_code.user,
                    request,
                    device_id=(
                        serializer.validated_data.get("device_id", "")
                        or email_code.device_id
                    ),
                    device_name=(
                        serializer.validated_data.get("device_name", "")
                        or email_code.device_name
                    ),
                )
            return _auth_token_response(
                tokens,
                request,
                client_type=serializer.validated_data["client_type"],
            )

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
        tokens = issue_tokens(user, session)
        return _auth_token_response(
            tokens,
            request,
            client_type=serializer.validated_data["client_type"],
        )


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
            device_session.token_hash = None
            device_session.save(update_fields=["revoked_at", "token_hash"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class RevokeAllSessionsView(APIView):
    def post(self, request):
        count = auth_service.logout_all_sessions(request.user)
        response = Response({"revoked_sessions": count})
        response.delete_cookie("refresh_token", path="/api/auth/")
        return response


class LogoutView(APIView):
    def post(self, request):
        auth_service.logout_session(request.device_session)
        response = Response({"logged_out": True})
        response.delete_cookie("refresh_token", path="/api/auth/")
        return response


class AccountRestoreSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    device_id = serializers.CharField(required=False, allow_blank=True, max_length=255)
    device_name = serializers.CharField(required=False, allow_blank=True, max_length=100)
    client_type = serializers.ChoiceField(choices=["web", "mobile"], default="mobile")


class AccountRestoreView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = AccountRestoreSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tokens = auth_service.restore_account(
            serializer.validated_data["email"],
            serializer.validated_data["password"],
            request,
            device_id=serializer.validated_data.get("device_id", ""),
            device_name=serializer.validated_data.get("device_name", ""),
        )
        return _auth_token_response(
            tokens,
            request,
            client_type=serializer.validated_data["client_type"],
        )


class AccountDeleteView(APIView):
    def delete(self, request):
        password = request.data.get("password")
        if not isinstance(password, str) or not request.user.check_password(password):
            raise AccountAPIError("wrong_password", "The password is incorrect.", 400)
        user = request.user
        profile = ensure_profile(user)
        now = timezone.now()
        profile.deleted_at = now
        profile.save(update_fields=["deleted_at"])
        user.is_active = False
        user.save(update_fields=["is_active"])
        auth_service.logout_all_sessions(user)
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
        http_request = request._request
        raw_refresh = request.data.get("refresh") or request.COOKIES.get("refresh_token")
        if not isinstance(raw_refresh, str):
            raise AccountAPIError("invalid_token", "A refresh token is required.", 401)
        from_cookie = bool(request.COOKIES.get("refresh_token"))
        if from_cookie:
            _enforce_cookie_csrf(http_request)
        if raw_refresh.count(".") == 2:
            result = auth_service.refresh_legacy_jwt(raw_refresh)
        else:
            result = auth_service.refresh_session(raw_refresh)
        client_type = "web" if from_cookie or request.data.get("client_type") == "web" else "mobile"
        response = _auth_token_response(result, request, client_type=client_type)
        if client_type == "web":
            response["Cache-Control"] = "no-store"
        return response


def _get_challenge(challenge_id, purpose, user=None):
    challenge = AccountChallenge.objects.filter(pk=challenge_id, purpose=purpose).first()
    if challenge is None or (user is not None and challenge.user_id != user.pk):
        raise AccountAPIError("invalid_code", "The verification code is invalid or expired.", 400)
    return challenge
