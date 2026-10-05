from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .models import LifeItem, ExtractedData, Reminder, Task, Subscription, CalendarEvent

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(required=False, allow_blank=True, max_length=254)
    password = serializers.CharField(write_only=True, validators=[validate_password])

    class Meta:
        model = User
        fields = ["id", "username", "email", "password"]

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data.get("email", ""),
            password=validated_data["password"],
        )


class UserProfileSerializer(serializers.ModelSerializer):
    """Used by GET/PATCH /api/auth/me/ — lets a user view and edit
    their own basic info. Username is intentionally read-only (it's
    the login identifier); email/first_name/last_name are editable."""

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name"]
        read_only_fields = ["id", "username"]


class ExtractedDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExtractedData
        fields = ["id", "field_name", "field_value", "confidence", "user_verified"]


class LifeItemSerializer(serializers.ModelSerializer):
    extracted_fields = ExtractedDataSerializer(many=True, read_only=True)

    class Meta:
        model = LifeItem
        fields = [
            "id", "title", "category", "source_type", "original_file",
            "summary", "confidence", "status", "created_at", "updated_at", "extracted_fields",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class ReminderSerializer(serializers.ModelSerializer):
    class Meta:
        model = Reminder
        fields = [
            "id", "life_item", "title", "reminder_date",
            "repeat_rule", "notification_time", "status",
        ]

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class TaskSerializer(serializers.ModelSerializer):
    class Meta:
        model = Task
        fields = [
            "id", "life_item", "title", "description",
            "due_date", "priority", "status",
        ]

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class SubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subscription
        fields = [
            "id", "life_item", "provider", "amount",
            "billing_frequency", "next_renewal_date", "status",
        ]

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class CalendarEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarEvent
        fields = [
            "id", "life_item", "title", "start_date",
            "end_date", "external_calendar_id",
        ]

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class CaptureAnalyzeSerializer(serializers.Serializer):
    """Input for POST /api/capture/analyze/ — an image to send to Claude."""
    image_base64 = serializers.CharField()
    media_type = serializers.ChoiceField(
        choices=["image/jpeg", "image/png", "image/webp"], default="image/jpeg"
    )

class VoiceParseSerializer(serializers.Serializer):
    """Input for POST /api/voice/parse/ — transcribed speech text."""
    text = serializers.CharField()