"""Firebase Admin SDK setup — used for AUTHENTICATION only.

Initialisation is lazy: importing this module never raises, so Django can
boot (and run tests / `migrate`) without Firebase credentials. The error
only appears when a request actually needs to verify a token.
"""
import json
import os

import firebase_admin
from firebase_admin import credentials


def get_firebase_app():
    try:
        return firebase_admin.get_app()
    except ValueError:
        pass

    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
    if not raw:
        raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON is not configured.")

    return firebase_admin.initialize_app(credentials.Certificate(json.loads(raw)))
