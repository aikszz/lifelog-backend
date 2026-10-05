from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone


class Command(BaseCommand):
    help = "Permanently remove accounts after their 30-day restore window."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=30)
        expired = get_user_model().objects.filter(account_profile__deleted_at__lte=cutoff)
        with transaction.atomic():
            count = expired.count()
            expired.delete()
        self.stdout.write(self.style.SUCCESS(f"Permanently deleted {count} expired account(s)."))
