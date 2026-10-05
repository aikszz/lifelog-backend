from django.utils import timezone
from rest_framework_simplejwt.authentication import JWTAuthentication

from .account_security import AccountAPIError, SESSION_INACTIVITY, ensure_profile
from .models import DeviceSession


class DeviceSessionJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, token = result
        session_id = token.get("session_id")
        if not session_id:
            raise AccountAPIError(
                "session_expired",
                "This session is no longer valid. Please sign in again.",
                status_code=401,
            )
        now = timezone.now()
        device_session = DeviceSession.objects.filter(pk=session_id, user=user).first()
        if (
            device_session is None
            or device_session.revoked_at is not None
            or device_session.expires_at <= now
        ):
            raise AccountAPIError(
                "session_expired",
                "This session has expired or was revoked. Please sign in again.",
                status_code=401,
            )

        device_session.last_activity_at = now
        device_session.expires_at = now + SESSION_INACTIVITY
        device_session.save(update_fields=["last_activity_at", "expires_at"])
        profile = ensure_profile(user)
        profile.last_activity_at = now
        profile.last_active_at = now
        profile.save(update_fields=["last_activity_at", "last_active_at"])
        request.device_session = device_session
        return user, token
