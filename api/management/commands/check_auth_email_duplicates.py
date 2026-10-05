from collections import defaultdict

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Report case-insensitive duplicate account emails without changing any records."

    def handle(self, *args, **options):
        grouped = defaultdict(list)
        for account in get_user_model().objects.order_by("pk").values("pk", "username", "email"):
            normalized = (account["email"] or "").strip().lower()
            if normalized:
                grouped[normalized].append(account)

        duplicates = {
            email: accounts
            for email, accounts in grouped.items()
            if len(accounts) > 1
        }
        if duplicates:
            for email, accounts in sorted(duplicates.items()):
                ids = ", ".join(
                    f"{account['pk']} ({account['username']})"
                    for account in accounts
                )
                self.stderr.write(f"Duplicate normalized email {email!r}: account IDs {ids}")
            raise CommandError(
                "Duplicate emails must be reviewed; no accounts were changed and "
                "the case-insensitive unique constraint is intentionally deferred."
            )

        self.stdout.write(self.style.SUCCESS("No case-insensitive duplicate emails found."))
