from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .models import LifeItem, Notification

User = get_user_model()

VERIFY = "api.authentication.auth.verify_id_token"
APP = "api.authentication.get_firebase_app"


def as_firebase_user(client, uid, email=""):
    """Make `client` send a token that the mocked Firebase accepts as `uid`."""
    client.credentials(HTTP_AUTHORIZATION=f"Bearer token-for-{uid}")

    def fake_verify(token, app=None, check_revoked=False):
        if token == f"token-for-{uid}":
            return {"uid": uid, "email": email}
        raise ValueError("bad token")

    return fake_verify


class FirebaseAuthTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_no_token_is_401(self):
        self.assertEqual(self.client.get("/api/life-items/").status_code, 401)

    @mock.patch(APP)
    @mock.patch(VERIFY, side_effect=ValueError("bad"))
    def test_invalid_token_is_401(self, *_):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer nope")
        self.assertEqual(self.client.get("/api/life-items/").status_code, 401)

    @mock.patch(APP)
    def test_valid_token_creates_local_user_once(self, _app):
        with mock.patch(VERIFY, as_firebase_user(self.client, "uid-1", "a@x.com")):
            r1 = self.client.get("/api/auth/me/")
            r2 = self.client.get("/api/auth/me/")
        self.assertEqual(r1.status_code, 200, r1.data)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(User.objects.filter(firebase_uid="uid-1").count(), 1)
        self.assertEqual(r1.data["email"], "a@x.com")
        self.assertFalse(User.objects.get(firebase_uid="uid-1").has_usable_password())

    @mock.patch(APP, side_effect=RuntimeError("not configured"))
    def test_missing_firebase_config_is_503(self, _app):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer anything")
        self.assertEqual(self.client.get("/api/life-items/").status_code, 503)


class DataIsolationTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", firebase_uid="alice")
        self.bob = User.objects.create_user("bob", firebase_uid="bob")
        self.client = APIClient()

    def _as(self, uid):
        return mock.patch(VERIFY, as_firebase_user(self.client, uid))

    @mock.patch(APP)
    def test_user_cannot_see_other_users_items(self, _app):
        item = LifeItem.objects.create(user=self.alice, title="Alice's", source_type="manual")
        with self._as("bob"):
            self.assertEqual(self.client.get("/api/life-items/").data["count"], 0)
            self.assertEqual(self.client.get(f"/api/life-items/{item.pk}/").status_code, 404)

    @mock.patch(APP)
    def test_cannot_link_reminder_to_another_users_item(self, _app):
        item = LifeItem.objects.create(user=self.alice, title="Alice's", source_type="manual")
        body = {
            "life_item": item.pk, "title": "x",
            "reminder_date": "2030-01-01T00:00:00Z",
            "notification_time": "2030-01-01T00:00:00Z",
        }
        with self._as("bob"):
            r = self.client.post("/api/reminders/", body, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("life_item", r.data)

    @mock.patch(APP)
    def test_create_item_with_extracted_fields_and_notification(self, _app):
        body = {
            "title": "Laptop receipt", "source_type": "photo", "category": "receipt",
            "extracted_fields": [
                {"field_name": "amount", "field_value": "3999.00", "confidence": 0.9},
            ],
        }
        with self._as("alice"):
            r = self.client.post("/api/life-items/", body, format="json")
            self.assertEqual(r.status_code, 201, r.data)
            self.assertEqual(len(r.data["extracted_fields"]), 1)

            notes = self.client.get("/api/notifications/").data
            self.assertEqual(notes["count"], 1)
            nid = notes["results"][0]["id"]
            self.assertEqual(notes["results"][0]["type"], "life_item")

            read = self.client.patch(f"/api/notifications/{nid}/read/")
            self.assertTrue(read.data["is_read"])

        with self._as("bob"):
            self.assertEqual(self.client.get("/api/notifications/").data["count"], 0)
            self.assertEqual(self.client.patch(f"/api/notifications/{nid}/read/").status_code, 404)

    @mock.patch(APP)
    def test_filter_by_status_and_category(self, _app):
        LifeItem.objects.create(user=self.alice, title="a", source_type="manual", category="bill")
        LifeItem.objects.create(user=self.alice, title="b", source_type="manual", category="receipt")
        with self._as("alice"):
            r = self.client.get("/api/life-items/?category=bill")
        self.assertEqual(r.data["count"], 1)

    @mock.patch("api.views.firebase_auth.delete_user")
    @mock.patch("api.views.get_firebase_app")
    @mock.patch(APP)
    def test_delete_account_removes_firebase_login_and_data(self, _app, _app2, delete_user):
        LifeItem.objects.create(user=self.alice, title="a", source_type="manual")
        with self._as("alice"):
            r = self.client.delete("/api/auth/me/")
        self.assertEqual(r.status_code, 204)
        delete_user.assert_called_once()
        self.assertFalse(User.objects.filter(username="alice").exists())
        self.assertEqual(LifeItem.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 0)
