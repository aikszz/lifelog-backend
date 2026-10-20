
import json
import os

import firebase_admin
from firebase_admin import credentials, firestore


def initialize_firebase():
    try:
        return firebase_admin.get_app()
    except ValueError:
        pass

    service_account_json = os.environ.get(
        "FIREBASE_SERVICE_ACCOUNT_JSON"
    )

    if not service_account_json:
        raise RuntimeError(
            "FIREBASE_SERVICE_ACCOUNT_JSON is not configured."
        )

    service_account_info = json.loads(service_account_json)

    credential = credentials.Certificate(service_account_info)

    return firebase_admin.initialize_app(credential)


firebase_app = initialize_firebase()
db = firestore.client(app=firebase_app)
