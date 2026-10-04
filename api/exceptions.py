from rest_framework.views import exception_handler as drf_exception_handler

from .account_security import AccountAPIError


def api_exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if response is not None and isinstance(exc, AccountAPIError):
        error = {
            "code": exc.api_code,
            "message": exc.api_message,
        }
        if exc.api_details is not None:
            error["details"] = exc.api_details
        response.data = {"error": error}
    return response
