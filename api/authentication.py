"""DRF authentication backed by Firebase Auth.

Flutter signs in with Firebase, then sends the Firebase ID token on every
request:   Authorization: Bearer <firebase_id_token>

We verify the token with the Firebase Admin SDK, then find (or create) the
matching local user row keyed by the Firebase uid. All feature data in Neon
hangs off that row.
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from firebase_admin import auth
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import APIException, AuthenticationFailed

from .firebase_client import get_firebase_app

logger = logging.getLogger("api")


class AuthServiceUnavailable(APIException):
    status_code = 503
    default_detail = "Authentication service is not available."
    default_code = "auth_unavailable"


class FirebaseAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate_header(self, request):
        return self.keyword

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith(f"{self.keyword} "):
            return None  # no credentials -> let permission classes reject

        token = header[len(self.keyword) + 1:].strip()
        if not token:
            raise AuthenticationFailed("Empty token.")

        try:
            app = get_firebase_app()
        except RuntimeError:
            logger.exception("Firebase is not configured")
            raise AuthServiceUnavailable()

        try:
            decoded = auth.verify_id_token(
                token, app=app, check_revoked=settings.FIREBASE_CHECK_REVOKED
            )
        except Exception as exc:
            logger.info("Firebase token rejected: %s", exc)
            raise AuthenticationFailed("Invalid or expired Firebase token.")

        user = self._get_or_create_user(decoded)

        # "Log out of all devices": reject tokens issued before the cut-off.
        revoked_at = user.sessions_revoked_at
        if revoked_at is not None and int(decoded.get("iat", 0)) <= int(revoked_at.timestamp()):
            raise AuthenticationFailed("Session was signed out. Please log in again.")

        return user, decoded
    @staticmethod
    def _get_or_create_user(decoded):
        User = get_user_model()
        uid = decoded["uid"]
        email = decoded.get("email") or ""

        try:
            user = User.objects.get(firebase_uid=uid)
        except User.DoesNotExist:
            try:
                user = User.objects.create_user(
                    username=uid, email=email, password=None, firebase_uid=uid
                )
            except IntegrityError:  # two first requests raced
                user = User.objects.get(firebase_uid=uid)

        if not user.is_active:
            raise AuthenticationFailed("User is disabled.")

        # Firebase owns the email; keep our copy in sync.
        if email and user.email != email:
            user.email = email
            user.save(update_fields=["email"])

        return user
