import time

from rest_framework.exceptions import APIException
from rest_framework.permissions import BasePermission

RECENT_LOGIN_SECONDS = 5 * 60


class RecentLoginRequired403(APIException):
    status_code = 403
    default_code = "recent_login_required"

    def __init__(self):
        # A dict so the app can read `code` and show the password prompt.
        super().__init__(
            {
                "error": "Please confirm your password again to continue.",
                "code": "recent_login_required",
            }
        )


class RecentLoginRequired(BasePermission):
    """For risky actions (deleting the account). The Firebase ID token must
    come from a sign-in within the last few minutes, which the app gets by
    asking for the password again (re-authentication) and refreshing the token.
    """

    def has_permission(self, request, view):
        decoded = request.auth if isinstance(request.auth, dict) else {}
        auth_time = decoded.get("auth_time")
        if auth_time is None or time.time() - float(auth_time) > RECENT_LOGIN_SECONDS:
            raise RecentLoginRequired403()
        return True