import re
import tempfile
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher, make_password
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from .account_security import AccountAPIError, create_device_session, issue_challenge, issue_tokens
from .models import (
    AccountChallenge, AccountProfile, AuthLoginAttempt, CalendarEvent,
    DeviceSession, EmailCode, LifeItem, Reminder, Subscription, Task,
)

User = get_user_model()


class AccountAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="alex", email="alex@example.com", password="StrongPassword!42"
        )
        self.profile = AccountProfile.objects.create(user=self.user, email_verified=True)

    def login_headers(self, user=None, device_id="device-1", device_name="Phone"):
        user = user or self.user
        session = create_device_session(user, device_id=device_id, device_name=device_name)
        tokens = issue_tokens(user, session)
        return session, {"HTTP_AUTHORIZATION": f"Bearer {tokens['access']}"}, tokens

    def mailed_code(self):
        match = re.search(r"\b(\d{6})\b", mail.outbox[-1].body)
        self.assertIsNotNone(match)
        return match.group(1)

    def test_registration_uses_password_hash_and_requires_email_verification(self):
        response = self.client.post("/api/auth/register/", {
            "name": "New User",
            "email": "NEW@example.com",
            "password": "ValidPassword!987",
            "confirm_password": "ValidPassword!987",
        })
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["verification_required"])
        self.assertFalse(response.data["email_verified"])
        self.assertIn("challenge_id", response.data)
        user = User.objects.get(email="new@example.com")
        profile = user.account_profile
        challenge = EmailCode.objects.get(pk=response.data["challenge_id"])
        code = self.mailed_code()
        self.assertEqual(profile.user_id, user.pk)
        self.assertEqual(challenge.user_id, user.pk)
        self.assertEqual(mail.outbox[-1].to, ["new@example.com"])
        self.assertNotEqual(user.password, "ValidPassword!987")
        self.assertTrue(user.check_password("ValidPassword!987"))
        self.assertFalse(profile.email_verified)
        self.assertEqual(profile.status, AccountProfile.Status.PENDING)
        self.assertNotEqual(challenge.code_hash, code)
        self.assertNotIn(code, str(challenge.__dict__))

        verified = self.client.post("/api/auth/email/verify/", {
            "challenge_id": str(challenge.pk),
            "code": code,
        })
        self.assertEqual(verified.status_code, 200)
        self.assertIn("access", verified.data)
        self.assertIn("refresh", verified.data)
        profile.refresh_from_db()
        self.assertTrue(profile.email_verified)
        self.assertEqual(profile.status, AccountProfile.Status.ACTIVE)
        self.assertTrue(DeviceSession.objects.filter(user=user).exists())

    def test_registration_email_failure_rolls_back_user_profile_and_challenge(self):
        with patch("api.auth_service._deliver_code", side_effect=OSError("mail unavailable")):
            response = self.client.post("/api/auth/register/", {
                "name": "Retry User",
                "email": "retry@example.com",
                "password": "ValidPassword!987",
                "confirm_password": "ValidPassword!987",
            })
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data, {
            "error": {
                "code": "email_delivery_failed",
                "message": "The verification email could not be sent. Please try again later.",
            }
        })
        self.assertFalse(User.objects.filter(email="retry@example.com").exists())
        self.assertFalse(AccountProfile.objects.filter(user__email="retry@example.com").exists())
        self.assertFalse(EmailCode.objects.filter(user__email="retry@example.com").exists())

    def test_registration_retry_succeeds_after_delivery_failure(self):
        payload = {
            "name": "Retry User",
            "email": "retry@example.com",
            "password": "ValidPassword!987",
            "confirm_password": "ValidPassword!987",
        }
        with patch("api.auth_service._deliver_code", side_effect=OSError("mail unavailable")):
            failed = self.client.post("/api/auth/register/", payload)
        self.assertEqual(failed.status_code, 503)

        retried = self.client.post("/api/auth/register/", payload)
        self.assertEqual(retried.status_code, 201)
        self.assertTrue(retried.data["verification_required"])
        user = User.objects.get(email="retry@example.com")
        self.assertTrue(AccountProfile.objects.filter(user=user).exists())
        self.assertTrue(EmailCode.objects.filter(
            user=user, purpose=EmailCode.Purpose.SIGNUP
        ).exists())

    def test_verified_account_registration_returns_duplicate_validation_error(self):
        response = self.client.post("/api/auth/register/", {
            "name": "Alex",
            "email": self.user.email,
            "password": "ValidPassword!987",
            "confirm_password": "ValidPassword!987",
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["error"]["code"], "account_exists")
        self.assertEqual(response.data["error"]["details"]["actions"], ["login", "forgot_password"])
        self.assertEqual(User.objects.filter(username=self.user.username).count(), 1)

    def test_registration_reuses_pending_account_and_replaces_its_password(self):
        self.profile.status = AccountProfile.Status.PENDING
        self.profile.email_verified = False
        self.profile.save(update_fields=["status", "email_verified"])

        response = self.client.post("/api/auth/register/", {
            "name": "Alex New",
            "email": "  ALEX@example.com ",
            "password": "ReplacementPassword!123",
            "confirm_password": "ReplacementPassword!123",
        })

        self.assertEqual(response.status_code, 201)
        self.assertEqual(User.objects.filter(email__iexact=self.user.email).count(), 1)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "alex@example.com")
        self.assertTrue(self.user.check_password("ReplacementPassword!123"))
        self.assertEqual(EmailCode.objects.filter(
            user=self.user, purpose=EmailCode.Purpose.SIGNUP
        ).count(), 1)

    def test_verification_resend_is_non_enumerating_and_respects_cooldown(self):
        self.profile.email_verified = False
        self.profile.status = AccountProfile.Status.PENDING
        self.profile.save(update_fields=["email_verified", "status"])

        existing = self.client.post(
            "/api/auth/email/verification/resend/",
            {"email": self.user.email},
        )
        self.assertEqual(existing.status_code, 200)
        self.assertEqual(existing.data, {
            "message": "If the account needs verification, a code has been sent."
        })
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(EmailCode.objects.filter(
            user=self.user, purpose=EmailCode.Purpose.SIGNUP
        ).exists())

        cooldown = self.client.post(
            "/api/auth/email/verification/resend/",
            {"email": self.user.email},
        )
        self.assertEqual(cooldown.status_code, 200)
        self.assertEqual(cooldown.data, existing.data)
        self.assertEqual(len(mail.outbox), 1)

        unknown = self.client.post(
            "/api/auth/email/verification/resend/",
            {"email": "unknown@example.com"},
        )
        self.assertEqual(unknown.status_code, existing.status_code)
        self.assertEqual(unknown.data, existing.data)
        self.assertEqual(len(mail.outbox), 1)

    def test_unverified_user_cannot_sign_in_and_invalid_password_has_stable_error(self):
        self.profile.email_verified = False
        self.profile.status = AccountProfile.Status.PENDING
        self.profile.save(update_fields=["email_verified", "status"])
        response = self.client.post("/api/auth/login/", {
            "email": self.user.email,
            "password": "StrongPassword!42",
        })
        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.data["verification_required"])
        self.assertEqual(response.data["purpose"], EmailCode.Purpose.SIGNUP)
        invalid = self.client.post("/api/auth/login/", {
            "email": self.user.email,
            "password": "wrong",
        })
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(invalid.data["error"]["message"], "Email or password is incorrect.")

    def test_five_failed_logins_lock_account_and_ip_for_fifteen_minutes(self):
        for _ in range(4):
            response = self.client.post("/api/auth/login/", {
                "email": self.user.email,
                "password": "wrong-password",
            })
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.data["error"]["code"], "invalid_credentials")

        locked = self.client.post("/api/auth/login/", {
            "email": self.user.email,
            "password": "wrong-password",
        })
        self.assertEqual(locked.status_code, 429)
        self.assertEqual(locked.data["error"]["code"], "login_locked")
        self.assertEqual(locked.data["error"]["details"]["retry_after_minutes"], 15)
        correct_during_lock = self.client.post("/api/auth/login/", {
            "email": self.user.email,
            "password": "StrongPassword!42",
        })
        self.assertEqual(correct_during_lock.data["error"]["code"], "login_locked")

    def test_successful_legacy_password_login_rehashes_to_preferred_hasher(self):
        self.user.password = make_password(
            "StrongPassword!42",
            hasher="pbkdf2_sha256",
        )
        self.user.save(update_fields=["password"])

        response = self.client.post("/api/auth/login/", {
            "email": self.user.email,
            "password": "StrongPassword!42",
        })

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(identify_hasher(self.user.password).algorithm, "argon2")

    def test_legacy_user_can_resend_and_confirm_email_verification_by_email(self):
        self.profile.email_verified = False
        self.profile.status = AccountProfile.Status.PENDING
        self.profile.save(update_fields=["email_verified", "status"])
        resent = self.client.post(
            "/api/auth/email/verification/resend/",
            {"email": self.user.email},
        )
        self.assertEqual(resent.status_code, 200)
        confirmed = self.client.post("/api/auth/email/verify/", {
            "email": self.user.email,
            "code": self.mailed_code(),
        })
        self.assertEqual(confirmed.status_code, 200)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.email_verified)

    def test_challenge_attempt_limit_and_expiry(self):
        challenge = issue_challenge(self.user, AccountChallenge.Purpose.REGISTER)
        actual_code = self.mailed_code()
        wrong_code = "000000" if actual_code != "000000" else "000001"
        for attempt in range(5):
            response = self.client.post("/api/auth/email/verify/", {
                "challenge_id": str(challenge.pk),
                "code": wrong_code,
            })
            self.assertIn(response.status_code, (400, 429))
        challenge.refresh_from_db()
        self.assertEqual(challenge.attempts, 5)
        self.assertEqual(response.data["error"]["code"], "attempts_exceeded")
        blocked = self.client.post("/api/auth/email/verify/", {
            "challenge_id": str(challenge.pk),
            "code": "123456",
        })
        self.assertEqual(blocked.data["error"]["code"], "attempts_exceeded")

        challenge.attempts = 0
        challenge.expires_at = timezone.now() - timedelta(seconds=1)
        challenge.save(update_fields=["attempts", "expires_at"])
        expired = self.client.post("/api/auth/email/verify/", {
            "challenge_id": str(challenge.pk),
            "code": "123456",
        })
        self.assertEqual(expired.data["error"]["code"], "code_expired")

    def test_email_code_attempt_limit_and_expiry(self):
        issued = self.client.post("/api/auth/register/", {
            "name": "New User",
            "email": "email-code@example.com",
            "password": "ValidPassword!987",
            "confirm_password": "ValidPassword!987",
        })
        challenge_id = issued.data["challenge_id"]
        actual_code = self.mailed_code()
        wrong_code = "000000" if actual_code != "000000" else "000001"
        for _ in range(4):
            response = self.client.post("/api/auth/email/verify/", {
                "challenge_id": challenge_id,
                "code": wrong_code,
            })
            self.assertEqual(response.data["error"]["code"], "invalid_code")
        locked = self.client.post("/api/auth/email/verify/", {
            "challenge_id": challenge_id,
            "code": wrong_code,
        })
        self.assertEqual(locked.status_code, 429)
        self.assertEqual(locked.data["error"]["code"], "attempts_exceeded")

        expired_issue = self.client.post("/api/auth/register/", {
            "name": "Another User",
            "email": "expired-code@example.com",
            "password": "ValidPassword!987",
            "confirm_password": "ValidPassword!987",
        })
        expired = EmailCode.objects.get(pk=expired_issue.data["challenge_id"])
        expired.expires_at = timezone.now() - timedelta(seconds=1)
        expired.save(update_fields=["expires_at"])
        response = self.client.post("/api/auth/email/verify/", {
            "challenge_id": str(expired.pk),
            "code": self.mailed_code(),
        })
        self.assertEqual(response.data["error"]["code"], "code_expired")

    def test_challenge_resend_cooldown(self):
        issue_challenge(self.user, AccountChallenge.Purpose.REGISTER)
        with self.assertRaises(AccountAPIError) as raised:
            issue_challenge(self.user, AccountChallenge.Purpose.REGISTER)
        self.assertEqual(raised.exception.api_code, "resend_cooldown")
        self.assertGreater(raised.exception.api_details["retry_after_seconds"], 0)

    def test_email_delivery_failure_is_explicit_and_does_not_create_code(self):
        with patch("api.account_security._deliver_code", side_effect=OSError("mail unavailable")):
            with self.assertRaises(AccountAPIError) as raised:
                issue_challenge(self.user, AccountChallenge.Purpose.REGISTER)
        self.assertEqual(raised.exception.api_code, "email_delivery_failed")
        self.assertFalse(AccountChallenge.objects.filter(
            user=self.user, purpose=AccountChallenge.Purpose.REGISTER
        ).exists())

    def test_password_reset_does_not_disclose_account_existence(self):
        known = self.client.post("/api/auth/password-reset/", {"email": self.user.email})
        unknown = self.client.post("/api/auth/password-reset/", {"email": "nobody@example.com"})
        self.assertEqual(known.status_code, 200)
        self.assertEqual(known.data, unknown.data)
        self.assertEqual(len(mail.outbox), 1)
        challenge = EmailCode.objects.get(purpose=EmailCode.Purpose.RESET)
        response = self.client.post("/api/auth/password-reset/confirm/", {
            "email": self.user.email,
            "code": self.mailed_code(),
            "new_password": "NewStrongPassword!43",
        })
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewStrongPassword!43"))
        challenge.refresh_from_db()
        self.assertIsNotNone(challenge.used_at)

    def test_login_requires_step_up_after_thirty_days_and_creates_device_session(self):
        self.profile.last_active_at = timezone.now() - timedelta(days=31)
        self.profile.last_activity_at = self.profile.last_active_at
        self.profile.save(update_fields=["last_activity_at", "last_active_at"])
        response = self.client.post("/api/auth/login/", {
            "email": "alex@example.com", "password": "StrongPassword!42",
            "device_id": "pixel-8", "device_name": "Pixel 8",
        })
        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.data["verification_required"])
        self.assertEqual(mail.outbox[-1].to[0], self.user.email)
        verification = self.client.post("/api/auth/login/verify/", {
            "challenge_id": response.data["challenge_id"],
            "code": self.mailed_code(),
        })
        self.assertEqual(verification.status_code, 200)
        device_session = DeviceSession.objects.get(user=self.user, device_id="pixel-8")
        self.assertEqual(device_session.device_name, "Pixel 8")
        self.assertIn("access", verification.data)
        self.assertIn("refresh", verification.data)

    def test_rolling_session_activity_and_revocation(self):
        device_session, headers, tokens = self.login_headers()
        previous = timezone.now() - timedelta(days=3)
        device_session.expires_at = timezone.now() + timedelta(days=5)
        device_session.last_activity_at = previous
        device_session.save(update_fields=["expires_at", "last_activity_at"])
        response = self.client.get("/api/auth/sessions/", **headers)
        self.assertEqual(response.status_code, 200)
        device_session.refresh_from_db()
        self.assertGreater(device_session.expires_at, timezone.now() + timedelta(days=29))
        self.assertTrue(response.data[0]["current"])

        revoke = self.client.delete(f"/api/auth/sessions/{device_session.pk}/", **headers)
        self.assertEqual(revoke.status_code, 204)
        denied = self.client.get("/api/auth/sessions/", **headers)
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(denied.data["error"]["code"], "session_expired")

        refresh = self.client.post("/api/auth/refresh/", {"refresh": tokens["refresh"]})
        self.assertEqual(refresh.status_code, 401)
        self.assertEqual(refresh.data["error"]["code"], "session_expired")

    def test_refresh_rotates_token_and_extends_inactivity_expiry(self):
        device_session, _, tokens = self.login_headers()
        rotated = self.client.post("/api/auth/refresh/", {"refresh": tokens["refresh"]})
        self.assertEqual(rotated.status_code, 200)
        self.assertNotEqual(rotated.data["refresh"], tokens["refresh"])
        device_session.refresh_from_db()
        self.assertGreater(device_session.expires_at, timezone.now() + timedelta(days=29))
        reused = self.client.post("/api/auth/refresh/", {"refresh": tokens["refresh"]})
        self.assertEqual(reused.status_code, 401)
        self.assertEqual(reused.data["error"]["code"], "invalid_token")

    def test_resend_invalidates_old_code_and_cooldown_is_enforced(self):
        with patch("api.auth_service.secrets.randbelow", return_value=12345):
            issued = self.client.post("/api/auth/register/", {
                "name": "New User",
                "email": "new@example.com",
                "password": "ValidPassword!987",
                "confirm_password": "ValidPassword!987",
            })
        old_code = self.mailed_code()
        challenge_id = issued.data["challenge_id"]
        cooldown = self.client.post("/api/auth/code/resend/", {"challenge_id": challenge_id})
        self.assertEqual(cooldown.status_code, 429)
        self.assertEqual(cooldown.data["error"]["code"], "resend_cooldown")
        challenge = EmailCode.objects.get(pk=challenge_id)
        challenge.created_at = timezone.now() - timedelta(seconds=61)
        challenge.save(update_fields=["created_at"])
        with patch("api.auth_service.secrets.randbelow", return_value=67890):
            resent = self.client.post("/api/auth/code/resend/", {"challenge_id": challenge_id})
        self.assertEqual(resent.status_code, 202)
        new_code = self.mailed_code()
        self.assertNotEqual(new_code, old_code)
        invalid_old = self.client.post("/api/auth/email/verify/", {
            "challenge_id": challenge_id, "code": old_code,
        })
        self.assertEqual(invalid_old.data["error"]["code"], "invalid_code")

    def test_expired_session_cannot_authorize_or_refresh(self):
        device_session, headers, tokens = self.login_headers()
        device_session.expires_at = timezone.now() - timedelta(seconds=1)
        device_session.save(update_fields=["expires_at"])
        response = self.client.get("/api/dashboard/", **headers)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "session_expired")
        refreshed = self.client.post("/api/auth/refresh/", {"refresh": tokens["refresh"]})
        self.assertEqual(refreshed.data["error"]["code"], "session_expired")

    def test_revoke_all_sessions_includes_current_session_but_not_other_accounts(self):
        current, headers, tokens = self.login_headers()
        second = create_device_session(self.user, device_id="tablet")
        other = User.objects.create_user(username="other", email="other@example.com", password="Password!123")
        other_session = create_device_session(other, device_id="other-device")
        listed = self.client.get("/api/auth/sessions/", **headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.data), 2)
        revoked = self.client.post("/api/auth/sessions/revoke-all/", {}, format="json", **headers)
        self.assertEqual(revoked.data["revoked_sessions"], 2)
        current.refresh_from_db()
        second.refresh_from_db()
        other_session.refresh_from_db()
        self.assertIsNotNone(current.revoked_at)
        self.assertIsNotNone(second.revoked_at)
        self.assertIsNone(other_session.revoked_at)
        denied = self.client.post("/api/auth/refresh/", {"refresh": tokens["refresh"]})
        self.assertEqual(denied.data["error"]["code"], "session_expired")

    def test_account_settings_validation_and_user_scoped_profile(self):
        other = User.objects.create_user(username="other", email="other@example.com", password="Password!123")
        AccountProfile.objects.create(user=other, bio="Private")
        _, headers, _ = self.login_headers()
        profile_response = self.client.get("/api/auth/me/", **headers)
        self.assertEqual(profile_response.status_code, 200, profile_response.data)
        self.assertIn("bio", profile_response.data, profile_response.data)
        self.assertEqual(profile_response.data["bio"], "")
        self.assertNotIn("Private", str(profile_response.data))

        saved = self.client.patch("/api/auth/settings/", {
            "language": "fr",
            "time_zone": "Europe/Paris",
            "week_start_day": 1,
            "in_app_notifications": False,
            "quiet_hours_start": "22:00:00",
            "quiet_hours_end": "07:00:00",
            "appearance": "dark",
        }, format="json", **headers)
        self.assertEqual(saved.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.time_zone, "Europe/Paris")
        self.assertFalse(self.profile.in_app_notifications)
        invalid = self.client.patch("/api/auth/settings/", {
            "time_zone": "Not/AZone",
            "week_start_day": 7,
        }, format="json", **headers)
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("time_zone", invalid.data)
        half_quiet_hours = self.client.patch("/api/auth/settings/", {
            "quiet_hours_start": "23:00:00",
            "quiet_hours_end": None,
        }, format="json", **headers)
        self.assertEqual(half_quiet_hours.status_code, 400)

    def test_profile_photo_upload_and_removal(self):
        buffer = BytesIO()
        Image.new("RGB", (2, 2), color="red").save(buffer, format="PNG")
        photo = SimpleUploadedFile("avatar.png", buffer.getvalue(), content_type="image/png")
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            _, headers, _ = self.login_headers()
            response = self.client.patch(
                "/api/auth/me/",
                {"bio": "Hello", "profile_photo": photo},
                format="multipart",
                **headers,
            )
            self.assertEqual(response.status_code, 200, response.data)
            self.assertIn("bio", response.data, response.data)
            self.assertEqual(response.data["bio"], "Hello")
            self.assertTrue(response.data["profile_photo_url"])
            deleted = self.client.delete("/api/auth/profile-photo/", **headers)
            self.assertEqual(deleted.status_code, 204)
            self.profile.refresh_from_db()
            self.assertFalse(self.profile.profile_photo)

    def test_email_change_only_applies_after_code_confirmation(self):
        _, headers, _ = self.login_headers()
        initiated = self.client.post("/api/auth/email/change/", {
            "new_email": "new@example.com",
            "password": "StrongPassword!42",
        }, format="json", **headers)
        self.assertEqual(initiated.status_code, 202)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "alex@example.com")
        changed = self.client.post("/api/auth/email/change/confirm/", {
            "challenge_id": initiated.data["challenge_id"],
            "code": self.mailed_code(),
        }, format="json", **headers)
        self.assertEqual(changed.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")

    def test_two_factor_is_not_enabled_until_code_is_confirmed(self):
        _, headers, _ = self.login_headers()
        setup = self.client.post("/api/auth/2fa/setup/", {}, format="json", **headers)
        self.assertEqual(setup.status_code, 202)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.two_factor_enabled)
        confirmed = self.client.post("/api/auth/2fa/confirm/", {
            "challenge_id": setup.data["challenge_id"],
            "code": self.mailed_code(),
        }, format="json", **headers)
        self.assertEqual(confirmed.status_code, 200)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.two_factor_enabled)

        login = self.client.post("/api/auth/login/", {
            "username": "alex", "password": "StrongPassword!42", "device_name": "Laptop",
        })
        self.assertEqual(login.status_code, 202)
        self.assertEqual(login.data["purpose"], EmailCode.Purpose.LOGIN)

    def test_change_password_requires_current_password_and_revokes_sessions(self):
        device_session, headers, tokens = self.login_headers()
        bad = self.client.post("/api/auth/password/change/", {
            "current_password": "wrong",
            "new_password": "NewPassword!123",
        }, format="json", **headers)
        self.assertEqual(bad.data["error"]["code"], "wrong_password")
        changed = self.client.post("/api/auth/password/change/", {
            "current_password": "StrongPassword!42",
            "new_password": "NewPassword!123",
        }, format="json", **headers)
        self.assertEqual(changed.status_code, 200)
        device_session.refresh_from_db()
        self.assertIsNotNone(device_session.revoked_at)
        self.assertEqual(
            self.client.post("/api/auth/refresh/", {"refresh": tokens["refresh"]}).status_code,
            401,
        )

    def test_dashboard_aggregates_existing_user_records_and_sources(self):
        other = User.objects.create_user(username="other", email="other@example.com", password="Password!123")
        AccountProfile.objects.create(user=other, email_verified=True)
        item = LifeItem.objects.create(user=self.user, title="Passport", source_type="manual", status="upcoming")
        foreign_item = LifeItem.objects.create(user=other, title="Private", source_type="manual")
        Task.objects.create(user=self.user, life_item=item, title="Renew", status="open")
        Task.objects.create(user=self.user, title="Done", status="completed")
        CalendarEvent.objects.create(
            user=self.user, life_item=item, title="Appointment",
            start_date=timezone.now() + timedelta(days=1),
        )
        Reminder.objects.create(
            user=self.user, life_item=item, title="Reminder",
            reminder_date=timezone.now() + timedelta(days=1),
            notification_time=timezone.now() + timedelta(hours=1),
        )
        Subscription.objects.create(
            user=self.user, life_item=item, provider="Music",
            next_renewal_date=timezone.localdate() + timedelta(days=10),
        )
        Task.objects.create(user=other, life_item=foreign_item, title="Other user task")

        _, headers, _ = self.login_headers()
        response = self.client.get("/api/dashboard/", **headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["life_items"], 1)
        self.assertEqual(response.data["summary"]["open_tasks"], 1)
        self.assertEqual(response.data["summary"]["completed_tasks"], 1)
        self.assertEqual(response.data["upcoming"]["tasks"]["open"][0]["source_life_item_id"], item.pk)
        self.assertEqual(response.data["upcoming"]["calendar_events"][0]["source_life_item_id"], item.pk)
        self.assertEqual(response.data["upcoming"]["reminders"][0]["source_life_item_id"], item.pk)
        self.assertEqual(response.data["upcoming"]["subscriptions"][0]["source_life_item_id"], item.pk)
        self.assertNotIn("Other user task", str(response.data))

    def test_resource_relations_cannot_link_to_another_users_life_item(self):
        other = User.objects.create_user(username="other", email="other@example.com", password="Password!123")
        foreign_item = LifeItem.objects.create(user=other, title="Private", source_type="manual")
        _, headers, _ = self.login_headers()
        response = self.client.post("/api/tasks/", {
            "title": "Cross-account", "life_item": foreign_item.pk,
        }, format="json", **headers)
        self.assertEqual(response.status_code, 400)
        self.assertIn("life_item", response.data)

    def test_account_export_and_deletion_are_user_scoped_and_reversible(self):
        LifeItem.objects.create(user=self.user, title="My file", source_type="manual")
        other = User.objects.create_user(username="other", email="other@example.com", password="Password!123")
        AccountProfile.objects.create(user=other)
        LifeItem.objects.create(user=other, title="Other record", source_type="manual")
        _, headers, _ = self.login_headers()
        exported = self.client.get("/api/auth/export/", **headers)
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported.data["format"], "lifelog-json-v1")
        self.assertEqual(len(exported.data["data"]["life_items"]), 1)
        self.assertNotIn("Other record", str(exported.data))

        denied = self.client.delete("/api/auth/account/", {"password": "wrong"}, format="json", **headers)
        self.assertEqual(denied.data["error"]["code"], "wrong_password")
        deleted = self.client.delete(
            "/api/auth/account/", {"password": "StrongPassword!42"}, format="json", **headers
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertTrue(User.objects.filter(pk=self.user.pk, is_active=False).exists())
        self.profile.refresh_from_db()
        self.assertIsNotNone(self.profile.deleted_at)
        self.assertTrue(LifeItem.objects.filter(user_id=self.user.pk).exists())
        self.assertTrue(DeviceSession.objects.filter(
            user=self.user, revoked_at__isnull=False
        ).exists())
        self.assertIn(
            self.client.get("/api/auth/me/", **headers).status_code,
            (401, 403),
        )
        self.assertTrue(User.objects.filter(pk=other.pk).exists())

    def test_account_can_be_restored_with_password_during_restore_window(self):
        _, headers, _ = self.login_headers()
        deleted = self.client.delete(
            "/api/auth/account/",
            {"password": "StrongPassword!42"},
            format="json",
            **headers,
        )
        self.assertEqual(deleted.status_code, 204)

        restored = self.client.post("/api/auth/account/restore/", {
            "email": self.user.email,
            "password": "StrongPassword!42",
            "device_id": "new-phone",
            "device_name": "New Phone",
        })

        self.assertEqual(restored.status_code, 200)
        self.assertIn("access", restored.data)
        self.assertIn("refresh", restored.data)
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertIsNone(self.profile.deleted_at)
        self.assertTrue(DeviceSession.objects.filter(
            user=self.user, device_id="new-phone", revoked_at__isnull=True
        ).exists())


class TemporaryAccountListTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="inventory-user",
            email="inventory@example.com",
            password="StrongPassword!42",
        )
        AccountProfile.objects.create(user=self.user, email_verified=True)

    @override_settings(ACCOUNT_LIST_EXPORT_TOKEN="")
    def test_account_export_is_disabled_without_configured_secret(self):
        response = self.client.get("/api/ops/accounts/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["error"]["code"], "account_export_unavailable")

    @override_settings(ACCOUNT_LIST_EXPORT_TOKEN="a-long-temporary-secret")
    def test_account_export_rejects_missing_or_invalid_secret(self):
        missing = self.client.get("/api/ops/accounts/")
        invalid = self.client.get(
            "/api/ops/accounts/",
            HTTP_X_ACCOUNT_EXPORT_TOKEN="incorrect",
        )
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(missing.data["error"]["code"], "invalid_export_token")
        self.assertEqual(invalid.data["error"]["code"], "invalid_export_token")

    @override_settings(ACCOUNT_LIST_EXPORT_TOKEN="a-long-temporary-secret")
    def test_account_export_returns_only_account_inventory_fields(self):
        response = self.client.get(
            "/api/ops/accounts/",
            HTTP_X_ACCOUNT_EXPORT_TOKEN="a-long-temporary-secret",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["accounts"]), 1)
        account = response.data["accounts"][0]
        self.assertEqual(account["id"], self.user.pk)
        self.assertEqual(account["username"], "inventory-user")
        self.assertEqual(account["email"], "inventory@example.com")
        self.assertTrue(account["email_verified"])
        self.assertEqual(set(account), {
            "id", "username", "email", "is_active", "is_staff",
            "date_joined", "email_verified",
        })
        self.assertNotIn("password", account)
        self.assertNotIn("token", account)
