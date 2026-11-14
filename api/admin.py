"""Owner admin panel (/admin/).

Privacy rule: the admin shows ACCOUNT information only (who signed up, are they
active, how much they use the app). It never shows what people stored: items,
notes, tasks, reminders, subscriptions, calendar events, avatars and bios are
not registered here at all. Accounts are created by Firebase sign-in, so they
cannot be added or deleted here. Disable an account instead.
"""
import logging

from django.contrib import admin, messages
from django.db.models import Count
from django.utils import timezone
from firebase_admin import auth as firebase_auth
from unfold.admin import ModelAdmin
from unfold.decorators import display

from .firebase_client import get_firebase_app
from .models import User, UserSettings

logger = logging.getLogger("api")

admin.site.site_header = "LifeLog admin"
admin.site.site_title = "LifeLog admin"
admin.site.index_title = "Accounts"


@admin.register(User)
class AccountAdmin(ModelAdmin):
    list_display = (
        "email", "username", "status", "date_joined", "last_login",
        "items", "tasks", "reminders", "events", "subs",
    )
    list_filter = ("is_active", "is_staff", "date_joined")
    search_fields = ("email", "username", "firebase_uid")
    ordering = ("-date_joined",)
    list_per_page = 50
    actions = ["disable_accounts", "enable_accounts", "sign_out_everywhere"]

    # Only the on/off switch can be changed. Everything else is display only.
    fields = (
        "email", "username", "firebase_uid", "date_joined", "last_login",
        "sessions_revoked_at", "is_active", "is_staff", "is_superuser",
    )
    readonly_fields = (
        "email", "username", "firebase_uid", "date_joined", "last_login",
        "sessions_revoked_at", "is_staff", "is_superuser",
    )

    def has_add_permission(self, request):
        return False  # accounts come from Firebase sign-in

    def has_delete_permission(self, request, obj=None):
        return False  # would orphan the Firebase login; disable instead

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _items=Count("life_items", distinct=True),
            _tasks=Count("tasks", distinct=True),
            _reminders=Count("reminders", distinct=True),
            _events=Count("calendar_events", distinct=True),
            _subs=Count("subscriptions", distinct=True),
        )

    @display(
        description="Status", ordering="is_active",
        label={"Active": "success", "Disabled": "danger"},
    )
    def status(self, obj):
        return "Active" if obj.is_active else "Disabled"

    @admin.display(description="Items", ordering="_items")
    def items(self, obj):
        return obj._items

    @admin.display(description="Tasks", ordering="_tasks")
    def tasks(self, obj):
        return obj._tasks

    @admin.display(description="Reminders", ordering="_reminders")
    def reminders(self, obj):
        return obj._reminders

    @admin.display(description="Events", ordering="_events")
    def events(self, obj):
        return obj._events

    @admin.display(description="Subs", ordering="_subs")
    def subs(self, obj):
        return obj._subs

    # ---- actions --------------------------------------------------------

    @admin.action(description="Disable selected accounts (they are rejected at once)")
    def disable_accounts(self, request, queryset):
        # Never lock out an admin, and never lock yourself out.
        targets = queryset.filter(is_superuser=False, is_staff=False).exclude(pk=request.user.pk)
        skipped = queryset.count() - targets.count()
        changed = targets.filter(is_active=True).update(is_active=False)
        self.message_user(request, f"Disabled {changed} account(s).", messages.SUCCESS)
        if skipped:
            self.message_user(request, f"Skipped {skipped} admin account(s).", messages.WARNING)

    @admin.action(description="Enable selected accounts")
    def enable_accounts(self, request, queryset):
        changed = queryset.filter(is_active=False).update(is_active=True)
        self.message_user(request, f"Enabled {changed} account(s).", messages.SUCCESS)

    @admin.action(description="Sign selected accounts out of every device")
    def sign_out_everywhere(self, request, queryset):
        done = failed = 0
        for user in queryset:
            try:
                if user.firebase_uid:
                    firebase_auth.revoke_refresh_tokens(user.firebase_uid, app=get_firebase_app())
                user.sessions_revoked_at = timezone.now()
                user.save(update_fields=["sessions_revoked_at"])
                done += 1
            except Exception:
                logger.exception("Admin sign-out failed for user %s", user.pk)
                failed += 1
        if done:
            self.message_user(request, f"Signed out {done} account(s).", messages.SUCCESS)
        if failed:
            self.message_user(
                request, f"{failed} account(s) could not be signed out. Nothing was changed for them.",
                messages.ERROR,
            )


@admin.register(UserSettings)
class UserSettingsAdmin(ModelAdmin):
    """Preferences only (language, time zone, formats). Read only."""

    list_display = ("user", "language", "timezone", "date_format", "time_format", "week_start")
    search_fields = ("user__email", "user__username")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False