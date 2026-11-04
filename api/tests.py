import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .models import LifeItem, Notification, Reminder, UserSettings

User = get_user_model()

VERIFY = "api.authentication.auth.verify_id_token"
APP = "api.authentication.get_firebase_app"


def as_firebase_user(client, uid, email="", **claims):
    """Make `client` send a token that the mocked Firebase accepts as `uid`.
    Extra keyword arguments override claims such as `auth_time` or `iat`."""
    client.credentials(HTTP_AUTHORIZATION=f"Bearer token-for-{uid}")
    now = int(time.time())

    def fake_verify(token, app=None, check_revoked=False):
        if token == f"token-for-{uid}":
            return {"uid": uid, "email": email, "auth_time": now, "iat": now, **claims}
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

    def _as(self, uid, **claims):
        return mock.patch(VERIFY, as_firebase_user(self.client, uid, **claims))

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


class AccountAndSettingsTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice-uid", firebase_uid="alice-uid", email="a@x.com")
        self.bob = User.objects.create_user("bob-uid", firebase_uid="bob-uid")
        self.client = APIClient()

    def _as(self, uid, **claims):
        return mock.patch(VERIFY, as_firebase_user(self.client, uid, **claims))

    # --- profile -----------------------------------------------------

    @mock.patch(APP)
    def test_placeholder_username_is_hidden_until_chosen(self, _app):
        with self._as("alice-uid"):
            self.assertEqual(self.client.get("/api/auth/me/").data["username"], "")

    @mock.patch(APP)
    def test_update_profile_fields(self, _app):
        body = {"username": "alice.l", "first_name": "Alice", "bio": "  hi there  "}
        with self._as("alice-uid"):
            r = self.client.patch("/api/auth/me/", body, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            self.assertEqual(r.data["username"], "alice.l")
            self.assertEqual(r.data["bio"], "hi there")
            # email stays owned by Firebase
            r = self.client.patch("/api/auth/me/", {"email": "evil@x.com"}, format="json")
            self.assertEqual(r.data["email"], "a@x.com")

    @mock.patch(APP)
    def test_username_rules(self, _app):
        User.objects.filter(pk=self.bob.pk).update(username="taken_name")
        with self._as("alice-uid"):
            for bad in ["ab", "has space", "x" * 31, "bad!char", "Taken_Name"]:
                r = self.client.patch("/api/auth/me/", {"username": bad}, format="json")
                self.assertEqual(r.status_code, 400, bad)
                self.assertIn("username", r.data)
                
    @mock.patch(APP)
    def test_avatar_validation(self, _app):
        import base64

        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 50).decode()
        gif = base64.b64encode(b"GIF89a" + b"0" * 50).decode()
        with self._as("alice-uid"):
            ok = self.client.patch("/api/auth/me/", {"avatar": jpeg}, format="json")
            self.assertEqual(ok.status_code, 200, ok.data)
            self.assertEqual(self.client.get("/api/auth/me/").data["avatar"], jpeg)

            for bad in ["not base64!!", gif, "A" * 250_001]:
                r = self.client.patch("/api/auth/me/", {"avatar": bad}, format="json")
                self.assertEqual(r.status_code, 400, bad[:20])
                self.assertIn("avatar", r.data)

            cleared = self.client.patch("/api/auth/me/", {"avatar": ""}, format="json")
            self.assertEqual(cleared.status_code, 200)
            self.assertEqual(cleared.data["avatar"], "")

    # --- settings ----------------------------------------------------

    @mock.patch(APP)
    def test_settings_defaults_update_and_validation(self, _app):
        with self._as("alice-uid"):
            r = self.client.get("/api/settings/")
            self.assertEqual(r.status_code, 200, r.data)
            self.assertTrue(r.data["notify_in_app"])
            self.assertEqual(r.data["date_format"], "mdy")

            r = self.client.patch(
                "/api/settings/",
                {"timezone": "Asia/Manila", "week_start": "monday",
                 "quiet_hours_enabled": True, "quiet_hours_start": "21:30:00"},
                format="json",
            )
            self.assertEqual(r.status_code, 200, r.data)
            self.assertEqual(r.data["timezone"], "Asia/Manila")

            bad = self.client.patch("/api/settings/", {"timezone": "Mars/Base"}, format="json")
            self.assertEqual(bad.status_code, 400)
            bad = self.client.patch("/api/settings/", {"date_format": "nope"}, format="json")
            self.assertEqual(bad.status_code, 400)

        with self._as("bob-uid"):  # settings are per user
            self.assertEqual(self.client.get("/api/settings/").data["timezone"], "UTC")

    @mock.patch(APP)
    def test_in_app_notifications_toggle_is_respected(self, _app):
        with self._as("alice-uid"):
            self.client.patch("/api/settings/", {"notify_in_app": False}, format="json")
            r = self.client.post(
                "/api/life-items/", {"title": "x", "source_type": "manual"}, format="json"
            )
            self.assertEqual(r.status_code, 201)
            self.assertEqual(Notification.objects.filter(user=self.alice).count(), 0)

            self.client.patch("/api/settings/", {"notify_in_app": True}, format="json")
            self.client.post("/api/life-items/", {"title": "y", "source_type": "manual"}, format="json")
            self.assertEqual(Notification.objects.filter(user=self.alice).count(), 1)

    # --- export ------------------------------------------------------

    @mock.patch(APP)
    def test_export_contains_only_own_data(self, _app):
        LifeItem.objects.create(user=self.alice, title="mine", source_type="manual")
        LifeItem.objects.create(user=self.bob, title="theirs", source_type="manual")
        with self._as("alice-uid"):
            r = self.client.get("/api/auth/export/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual([i["title"] for i in r.data["life_items"]], ["mine"])
        self.assertEqual(r.data["profile"]["email"], "a@x.com")
        for key in ["tasks", "reminders", "subscriptions", "calendar_events", "notifications", "settings"]:
            self.assertIn(key, r.data)

    # --- sessions ----------------------------------------------------

    @mock.patch("api.views.firebase_auth.revoke_refresh_tokens")
    @mock.patch("api.views.get_firebase_app")
    @mock.patch(APP)
    def test_logout_all_rejects_older_tokens_but_not_new_ones(self, _app, _app2, revoke):
        now = int(time.time())
        with self._as("alice-uid", iat=now - 100):
            self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
            self.assertEqual(self.client.post("/api/auth/logout-all/").status_code, 200)
            revoke.assert_called_once()
            # the token the app was using is now dead
            self.assertEqual(self.client.get("/api/auth/me/").status_code, 401)
        # a token from a fresh login (issued after the cut-off) works
        with self._as("alice-uid", iat=now + 60):
            self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)

    @mock.patch("api.views.firebase_auth.revoke_refresh_tokens", side_effect=RuntimeError("down"))
    @mock.patch("api.views.get_firebase_app")
    @mock.patch(APP)
    def test_logout_all_failure_changes_nothing(self, _app, _app2, _revoke):
        with self._as("alice-uid"):
            r = self.client.post("/api/auth/logout-all/")
            self.assertEqual(r.status_code, 503)
            self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
        self.alice.refresh_from_db()
        self.assertIsNone(self.alice.sessions_revoked_at)

    # --- delete account needs a recent sign-in -----------------------

    @mock.patch("api.views.firebase_auth.delete_user")
    @mock.patch("api.views.get_firebase_app")
    @mock.patch(APP)
    def test_delete_account_requires_recent_login(self, _app, _app2, delete_user):
        old = int(time.time()) - 3600
        with self._as("alice-uid", auth_time=old):
            r = self.client.delete("/api/auth/me/")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.data["code"], "recent_login_required")
        delete_user.assert_not_called()
        self.assertTrue(User.objects.filter(pk=self.alice.pk).exists())

        with self._as("alice-uid"):  # fresh sign-in
            r = self.client.delete("/api/auth/me/")
        self.assertEqual(r.status_code, 204)
        self.assertFalse(User.objects.filter(pk=self.alice.pk).exists())
        self.assertEqual(UserSettings.objects.count(), 0)