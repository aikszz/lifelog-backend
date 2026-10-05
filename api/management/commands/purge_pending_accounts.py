from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from api.models import AccountProfile


class Command(BaseCommand):
    help = "Delete only pending accounts created more than 48 hours ago."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(hours=48)
        stale = get_user_model().objects.filter(
            account_profile__status=AccountProfile.Status.PENDING,
            account_profile__deleted_at__isnull=True,
            date_joined__lt=cutoff,
        )
        with transaction.atomic():
            count = stale.count()
            stale.delete()
        self.stdout.write(self.style.SUCCESS(f"Deleted {count} stale pending account(s)."))
