import base64
import binascii
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import serializers

from .models import (
    LifeItem, ExtractedData, Reminder, Task, Subscription,
    CalendarEvent, Notification, UserSettings,
)

User = get_user_model()

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.]{3,30}$")
AVATAR_MAX_CHARS = 250_000  # ~185 KB of image data


class UserProfileSerializer(serializers.ModelSerializer):
    """GET/PATCH /api/auth/me/. Email comes from Firebase, so it is
    read-only here (the app changes it through Firebase, and the server
    picks up the new address on the next request)."""

    username = serializers.CharField(required=False, allow_blank=False, max_length=30)
    avatar = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = User
        fields = ["id", "email", "username", "first_name", "last_name", "bio", "avatar"]
        read_only_fields = ["id", "email"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Accounts start with the Firebase uid as a placeholder username;
        # show it as "not chosen yet" instead of a random string.
        if instance.firebase_uid and instance.username == instance.firebase_uid:
            data["username"] = ""
        return data

    def validate_username(self, value):
        value = value.strip()
        if not USERNAME_RE.match(value):
            raise serializers.ValidationError(
                "Use 3-30 letters, numbers, dots or underscores."
            )
        taken = User.objects.filter(username__iexact=value).exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError("That username is already taken.")
        return value

    def validate_bio(self, value):
        return value.strip()
        
    def validate_avatar(self, value):
        value = value.strip()
        if not value:
            return ""  # empty string removes the photo
        if len(value) > AVATAR_MAX_CHARS:
            raise serializers.ValidationError("That photo is too large.")
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            raise serializers.ValidationError("That photo could not be read.")
        if not (raw.startswith(b"\xff\xd8\xff") or raw.startswith(b"\x89PNG\r\n\x1a\n")):
            raise serializers.ValidationError("Photo must be a JPEG or PNG image.")
        return value


class UserSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserSettings
        fields = [
            "notify_email", "notify_in_app", "notify_task_reminders",
            "summary_frequency", "quiet_hours_enabled",
            "quiet_hours_start", "quiet_hours_end",
            "language", "timezone", "date_format", "time_format",
            "week_start", "default_screen", "updated_at",
        ]
        read_only_fields = ["updated_at"]

    def validate_timezone(self, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise serializers.ValidationError("Unknown time zone.")
        return value


class ExtractedDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExtractedData
        fields = ["id", "field_name", "field_value", "confidence", "user_verified"]


class LifeItemSerializer(serializers.ModelSerializer):
    # Writable so the "AI Found -> Confirm" step can save each field with
    # its own confidence in the same request as the item.
    extracted_fields = ExtractedDataSerializer(many=True, required=False)

    class Meta:
        model = LifeItem
        fields = [
            "id", "title", "category", "source_type", "original_file",
            "summary", "confidence", "status", "created_at", "updated_at", "extracted_fields",
        ]
        read_only_fields = ["created_at", "updated_at"]

    @transaction.atomic
    def create(self, validated_data):
        fields = validated_data.pop("extracted_fields", [])
        validated_data["user"] = self.context["request"].user
        item = super().create(validated_data)
        ExtractedData.objects.bulk_create(ExtractedData(life_item=item, **f) for f in fields)
        return item

    @transaction.atomic
    def update(self, instance, validated_data):
        fields = validated_data.pop("extracted_fields", None)
        instance = super().update(instance, validated_data)
        if fields is not None:  # replace the set only when the client sent it
            instance.extracted_fields.all().delete()
            ExtractedData.objects.bulk_create(ExtractedData(life_item=instance, **f) for f in fields)
        return instance


class OwnedLifeItemMixin:
    """Stops a user linking their record to someone else's LifeItem."""

    def validate_life_item(self, item):
        if item is not None and item.user_id != self.context["request"].user.pk:
            raise serializers.ValidationError("Invalid life item.")
        return item

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class ReminderSerializer(OwnedLifeItemMixin, serializers.ModelSerializer):
    class Meta:
        model = Reminder
        fields = [
            "id", "life_item", "title", "reminder_date",
            "repeat_rule", "notification_time", "status",
        ]


class TaskSerializer(OwnedLifeItemMixin, serializers.ModelSerializer):
    class Meta:
        model = Task
        fields = [
            "id", "life_item", "title", "description",
            "due_date", "priority", "status",
        ]


class SubscriptionSerializer(OwnedLifeItemMixin, serializers.ModelSerializer):
    class Meta:
        model = Subscription
        fields = [
            "id", "life_item", "provider", "amount",
            "billing_frequency", "next_renewal_date", "status",
        ]


class CalendarEventSerializer(OwnedLifeItemMixin, serializers.ModelSerializer):
    class Meta:
        model = CalendarEvent
        fields = [
            "id", "life_item", "title", "start_date",
            "end_date", "external_calendar_id",
        ]


class NotificationSerializer(serializers.ModelSerializer):
    # Same JSON shape the old Firestore notifications had.
    id = serializers.CharField(read_only=True)
    type = serializers.CharField(source="notification_type", read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id", "title", "message", "type", "is_read",
            "related_object_type", "related_object_id",
            "created_at", "updated_at",
        ]
        read_only_fields = fields


class CaptureAnalyzeSerializer(serializers.Serializer):
    """Input for POST /api/capture/analyze/ — an image to send to Gemini."""
    image_base64 = serializers.CharField(max_length=14_000_000)
    media_type = serializers.ChoiceField(
        choices=["image/jpeg", "image/png", "image/webp"], default="image/jpeg"
    )


class VoiceParseSerializer(serializers.Serializer):
    """Input for POST /api/voice/parse/ — transcribed speech text."""
    text = serializers.CharField(max_length=2000)
    # The phone's local date (YYYY-MM-DD) so "tomorrow" resolves in the
    # user's timezone, not the server's (UTC).
    today = serializers.DateField(required=False)
