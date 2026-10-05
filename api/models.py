"""
Models mirror the spec's data model (section 18): LifeItem is the
central captured object; ExtractedData holds individual AI-extracted
fields with confidence scores; Reminder, Task, Subscription and
CalendarEvent are all optionally linked back to the LifeItem they
came from, so every reminder/task/event can trace to its source doc.
"""
import uuid

from django.conf import settings
from django.db import models


class LifeItem(models.Model):
    class Category(models.TextChoices):
        RECEIPT = "receipt", "Receipt"
        BILL = "bill", "Bill"
        SUBSCRIPTION = "subscription", "Subscription"
        WARRANTY = "warranty", "Warranty"
        CONTRACT = "contract", "Contract"
        APPOINTMENT = "appointment", "Appointment"
        INSURANCE = "insurance", "Insurance"
        VEHICLE = "vehicle", "Vehicle"
        HOUSEHOLD = "household", "Household"
        EDUCATION = "education", "Education"
        WORK = "work", "Work"
        TRAVEL = "travel", "Travel"
        PERSONAL = "personal", "Personal"
        OTHER = "other", "Other"

    class SourceType(models.TextChoices):
        PHOTO = "photo", "Photo"
        UPLOAD = "upload", "Uploaded file"
        SCAN = "scan", "Scanned document"
        VOICE = "voice", "Voice note"
        MANUAL = "manual", "Manual entry"

    class Status(models.TextChoices):
        NEEDS_REVIEW = "needs_review", "Needs review"
        UPCOMING = "upcoming", "Upcoming"
        EXPIRING = "expiring", "Expiring"
        COMPLETED = "completed", "Completed"
        ARCHIVED = "archived", "Archived"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="life_items")
    title = models.CharField(max_length=255)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER)
    source_type = models.CharField(max_length=10, choices=SourceType.choices)
    original_file = models.FileField(upload_to="life_items/%Y/%m/", blank=True, null=True)
    summary = models.TextField(blank=True)
    confidence = models.FloatField(
        null=True, blank=True,
        help_text="AI's overall confidence in this extraction, 0.0–1.0. Null for manually-entered items.",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEEDS_REVIEW)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class ExtractedData(models.Model):
    """One AI-extracted field, kept separate from LifeItem so every
    field can carry its own confidence score and verification state —
    matches the spec's per-field confidence + user-verify requirement."""

    life_item = models.ForeignKey(LifeItem, on_delete=models.CASCADE, related_name="extracted_fields")
    field_name = models.CharField(max_length=100)
    field_value = models.TextField()
    confidence = models.FloatField(help_text="0.0–1.0 AI confidence score")
    user_verified = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.field_name}={self.field_value} ({self.confidence:.0%})"


class Reminder(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        SENT = "sent", "Sent"
        DISMISSED = "dismissed", "Dismissed"

    life_item = models.ForeignKey(LifeItem, on_delete=models.CASCADE, related_name="reminders", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reminders")
    title = models.CharField(max_length=255)
    reminder_date = models.DateTimeField()
    repeat_rule = models.CharField(max_length=100, blank=True, help_text="e.g. 'every_6_months', blank = one-time")
    notification_time = models.DateTimeField(help_text="When the notification should actually fire")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)

    class Meta:
        ordering = ["reminder_date"]

    def __str__(self):
        return self.title


class Task(models.Model):
    class Priority(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        COMPLETED = "completed", "Completed"

    life_item = models.ForeignKey(LifeItem, on_delete=models.CASCADE, related_name="tasks", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    due_date = models.DateTimeField(null=True, blank=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)

    class Meta:
        ordering = ["due_date"]

    def __str__(self):
        return self.title


class Subscription(models.Model):
    class Frequency(models.TextChoices):
        WEEKLY = "weekly", "Weekly"
        MONTHLY = "monthly", "Monthly"
        YEARLY = "yearly", "Yearly"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"
        IGNORED = "ignored", "Ignored"

    life_item = models.ForeignKey(LifeItem, on_delete=models.CASCADE, related_name="subscriptions", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscriptions")
    provider = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    billing_frequency = models.CharField(max_length=10, choices=Frequency.choices, default=Frequency.MONTHLY)
    next_renewal_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        ordering = ["next_renewal_date"]

    def __str__(self):
        return f"{self.provider} ({self.billing_frequency})"


class CalendarEvent(models.Model):
    life_item = models.ForeignKey(LifeItem, on_delete=models.CASCADE, related_name="calendar_events", null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="calendar_events")
    title = models.CharField(max_length=255)
    start_date = models.DateTimeField()
    end_date = models.DateTimeField(null=True, blank=True)
    external_calendar_id = models.CharField(
        max_length=255, blank=True, help_text="ID in iOS EventKit / Android Calendar, if synced"
    )

    class Meta:
        ordering = ["start_date"]

    def __str__(self):
        return self.title


class AccountProfile(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"

    class DateFormat(models.TextChoices):
        ISO = "yyyy-mm-dd", "YYYY-MM-DD"
        US = "mm/dd/yyyy", "MM/DD/YYYY"
        EU = "dd/mm/yyyy", "DD/MM/YYYY"

    class TimeFormat(models.TextChoices):
        HOUR_12 = "12h", "12-hour"
        HOUR_24 = "24h", "24-hour"

    class DefaultScreen(models.TextChoices):
        DASHBOARD = "dashboard", "Dashboard"
        LIFE_ITEMS = "life_items", "Life Items"
        TASKS = "tasks", "Tasks"
        CALENDAR = "calendar", "Calendar"

    class FontSize(models.TextChoices):
        SMALL = "small", "Small"
        MEDIUM = "medium", "Medium"
        LARGE = "large", "Large"

    class Appearance(models.TextChoices):
        LIGHT = "light", "Light"
        DARK = "dark", "Dark"
        SYSTEM = "system", "System"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="account_profile")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    last_active_at = models.DateTimeField(null=True, blank=True)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    two_factor_enabled = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)

    bio = models.TextField(blank=True, max_length=500)
    profile_photo = models.ImageField(upload_to="profile_photos/%Y/%m/", blank=True, null=True)

    email_notifications = models.BooleanField(default=True)
    push_notifications = models.BooleanField(default=True)
    in_app_notifications = models.BooleanField(default=True)
    task_reminders = models.BooleanField(default=True)
    daily_summary = models.BooleanField(default=False)
    weekly_summary = models.BooleanField(default=False)
    quiet_hours_start = models.TimeField(null=True, blank=True)
    quiet_hours_end = models.TimeField(null=True, blank=True)

    language = models.CharField(max_length=35, default="en")
    time_zone = models.CharField(max_length=64, default="UTC")
    date_format = models.CharField(max_length=12, choices=DateFormat.choices, default=DateFormat.ISO)
    time_format = models.CharField(max_length=3, choices=TimeFormat.choices, default=TimeFormat.HOUR_12)
    week_start_day = models.PositiveSmallIntegerField(default=0)
    default_screen = models.CharField(max_length=20, choices=DefaultScreen.choices, default=DefaultScreen.DASHBOARD)
    font_size = models.CharField(max_length=10, choices=FontSize.choices, default=FontSize.MEDIUM)
    appearance = models.CharField(max_length=10, choices=Appearance.choices, default=Appearance.SYSTEM)

    def __str__(self):
        return f"Profile for {self.user}"


class DeviceSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="device_sessions")
    device_id = models.CharField(max_length=255, blank=True)
    device_name = models.CharField(max_length=100, blank=True)
    device_info = models.JSONField(default=dict, blank=True)
    token_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-last_activity_at"]
        indexes = [models.Index(fields=["user", "expires_at"])]


class AccountChallenge(models.Model):
    class Purpose(models.TextChoices):
        REGISTER = "register", "Registration verification"
        PASSWORD_RESET = "password_reset", "Password reset"
        LOGIN_VERIFICATION = "login_verification", "Login verification"
        LOGIN_2FA = "login_2fa", "Two-factor login"
        EMAIL_CHANGE = "email_change", "Email change"
        TWO_FACTOR_SETUP = "two_factor_setup", "Two-factor setup"
        TWO_FACTOR_DISABLE = "two_factor_disable", "Two-factor disable"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="account_challenges")
    purpose = models.CharField(max_length=32, choices=Purpose.choices)
    code_hash = models.CharField(max_length=256)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    last_sent_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    pending_email = models.EmailField(blank=True)
    device_id = models.CharField(max_length=255, blank=True)
    device_name = models.CharField(max_length=100, blank=True)


class EmailCode(models.Model):
    class Purpose(models.TextChoices):
        SIGNUP = "signup", "Signup"
        LOGIN = "login", "Login"
        RESET = "reset", "Password reset"
        CHANGE_EMAIL = "change_email", "Change email"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_codes")
    purpose = models.CharField(max_length=16, choices=Purpose.choices)
    code_hash = models.CharField(max_length=256)
    recipient_hash = models.CharField(max_length=64, db_index=True)
    request_ip_hash = models.CharField(max_length=64, db_index=True)
    pending_email = models.EmailField(blank=True)
    device_id = models.CharField(max_length=255, blank=True)
    device_name = models.CharField(max_length=100, blank=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "purpose", "created_at"]),
            models.Index(fields=["request_ip_hash", "created_at"]),
        ]
        ordering = ["-created_at"]


class AuthLoginAttempt(models.Model):
    email_hash = models.CharField(max_length=64, db_index=True)
    ip_hash = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["created_at"])]
        ordering = ["-created_at"]
