"""
Models mirror the spec's data model (section 18): LifeItem is the
central captured object; ExtractedData holds individual AI-extracted
fields with confidence scores; Reminder, Task, Subscription and
CalendarEvent are all optionally linked back to the LifeItem they
came from, so every reminder/task/event can trace to its source doc.
"""
import datetime

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from pgvector.django import HnswIndex, VectorField

# Size of the Gemini embedding we store (gemini-embedding-001 cut down to 768).
EMBEDDING_DIMENSIONS = 768


class User(AbstractUser):
    """Local shadow of a Firebase user.

    Firebase owns authentication (passwords, providers, tokens). This row
    exists so every feature table in Neon can point at a user. It is created
    automatically the first time a valid Firebase ID token is seen.
    `firebase_uid` is nullable only so `createsuperuser` (Django admin
    access) still works; every Firebase-created user has one.
    """

    firebase_uid = models.CharField(max_length=128, unique=True, null=True, blank=True)
    bio = models.CharField(max_length=300, blank=True)
    # "Log out of all devices": any Firebase ID token issued at or before
    # this moment is rejected, so the logout is immediate (not up to 1 hour).
    avatar = models.TextField(blank=True)
    sessions_revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.email or self.username


class UserSettings(models.Model):
    """Per-user preferences, kept in Neon so they follow the user to any
    device. Look and feel (theme, font size) stays on the device instead."""

    class SummaryFrequency(models.TextChoices):
        NONE = "none", "Off"
        DAILY = "daily", "Daily"
        WEEKLY = "weekly", "Weekly"

    class DateFormat(models.TextChoices):
        MDY = "mdy", "Month/Day/Year"
        DMY = "dmy", "Day/Month/Year"
        YMD = "ymd", "Year-Month-Day"

    class TimeFormat(models.TextChoices):
        H12 = "12h", "12-hour"
        H24 = "24h", "24-hour"

    class WeekStart(models.TextChoices):
        SUNDAY = "sunday", "Sunday"
        MONDAY = "monday", "Monday"
        SATURDAY = "saturday", "Saturday"

    class DefaultScreen(models.TextChoices):
        HOME = "home", "Home"
        INBOX = "inbox", "Inbox"
        TASKS = "tasks", "Tasks"
        CALENDAR = "calendar", "Calendar"

    class Language(models.TextChoices):
        EN = "en", "English"  # add more here as translations are written

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="settings")

    # Notifications
    notify_email = models.BooleanField(default=True)
    notify_in_app = models.BooleanField(default=True, help_text="Push and in-app notifications")
    notify_task_reminders = models.BooleanField(default=True)
    summary_frequency = models.CharField(max_length=10, choices=SummaryFrequency.choices, default=SummaryFrequency.NONE)
    quiet_hours_enabled = models.BooleanField(default=False)
    quiet_hours_start = models.TimeField(default=datetime.time(22, 0))
    quiet_hours_end = models.TimeField(default=datetime.time(7, 0))

    # Preferences
    language = models.CharField(max_length=10, choices=Language.choices, default=Language.EN)
    timezone = models.CharField(max_length=64, default="UTC")
    date_format = models.CharField(max_length=3, choices=DateFormat.choices, default=DateFormat.MDY)
    time_format = models.CharField(max_length=3, choices=TimeFormat.choices, default=TimeFormat.H12)
    week_start = models.CharField(max_length=10, choices=WeekStart.choices, default=WeekStart.SUNDAY)
    default_screen = models.CharField(max_length=10, choices=DefaultScreen.choices, default=DefaultScreen.HOME)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "user settings"

    def __str__(self):
        return f"Settings for {self.user_id}"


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
        # Meaning-vector of title + category + summary (see api/embeddings.py).
    # Null until generated. Never sent to the app; queries use .defer("embedding").
    embedding = VectorField(dimensions=EMBEDDING_DIMENSIONS, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "status"]),
            models.Index(fields=["user", "category"]),
            HnswIndex(
                name="lifeitem_embedding_hnsw",
                fields=["embedding"],
                m=16,
                ef_construction=64,
                opclasses=["vector_cosine_ops"],
            ),
        ]
        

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
        indexes = [models.Index(fields=["status", "notification_time"])]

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


class Notification(models.Model):
    """In-app notification. Lives in the same database as the thing that
    triggered it, so it is created in the same transaction (no more
    "item saved but notification lost")."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=150)
    message = models.TextField(max_length=2000)
    notification_type = models.CharField(max_length=50, default="general")
    related_object_type = models.CharField(max_length=50, blank=True)
    related_object_id = models.CharField(max_length=64, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"])]

    def __str__(self):
        return self.title