from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient


User = get_user_model()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationEmailTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def register(self, username, email):
        return self.client.post(
            reverse("register"),
            {
                "username": username,
                "email": email,
                "password": "ValidPassword123!",
            },
            format="json",
        )

    def test_different_usernames_can_register_with_the_same_email(self):
        email = "shared@example.com"
        first = self.register("first-user", email)
        second = self.register("second-user", email)

        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(
            User.objects.filter(email=email).count(),
            2,
        )
        self.assertTrue(
            User.objects.get(username="first-user").check_password("ValidPassword123!")
        )
        self.assertTrue(
            User.objects.get(username="second-user").check_password("ValidPassword123!")
        )
        self.assertEqual(mail.outbox, [])

    def test_duplicate_username_is_rejected(self):
        self.assertEqual(self.register("same-user", "first@example.com").status_code, 201)

        duplicate = self.register("same-user", "second@example.com")

        self.assertEqual(duplicate.status_code, 400)
        self.assertIn("username", duplicate.data)

    def test_malformed_email_is_rejected(self):
        response = self.register("valid-user", "not-an-email")

        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.data)
        self.assertFalse(User.objects.filter(username="valid-user").exists())

    def test_email_remains_optional_as_before(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "no-email-user",
                "password": "ValidPassword123!",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)

    def test_email_only_recovery_and_verification_routes_cannot_select_an_account(self):
        first = User.objects.create_user(
            username="first-user",
            email="shared@example.com",
            password="FirstPassword123!",
        )
        second = User.objects.create_user(
            username="second-user",
            email="shared@example.com",
            password="SecondPassword123!",
        )

        recovery = self.client.post(
            "/api/auth/password-reset/",
            {"email": "shared@example.com"},
            format="json",
        )
        verification = self.client.post(
            "/api/auth/email/verify/",
            {"email": "shared@example.com", "code": "123456"},
            format="json",
        )

        self.assertEqual(recovery.status_code, 404)
        self.assertEqual(verification.status_code, 404)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(first.check_password("FirstPassword123!"))
        self.assertTrue(second.check_password("SecondPassword123!"))
        self.assertEqual(mail.outbox, [])
