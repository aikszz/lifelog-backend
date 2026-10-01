"""
Models mirror the spec's data model (section 18): LifeItem is the
central captured object; ExtractedData holds individual AI-extracted
fields with confidence scores; Reminder, Task, Subscription and
CalendarEvent are all optionally linked back to the LifeItem they
came from, so every reminder/task/event can trace to its source doc.
"""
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
