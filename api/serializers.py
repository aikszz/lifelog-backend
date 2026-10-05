from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .models import (
    AccountProfile, CalendarEvent, DeviceSession, ExtractedData, LifeItem,
    Reminder, Subscription, Task,
)

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, validators=[validate_password])
    email = serializers.EmailField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "password"]

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value.strip().lower()

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
        )


class UserProfileSerializer(serializers.ModelSerializer):
    bio = serializers.CharField(source="account_profile.bio", required=False, allow_blank=True, max_length=500)
    profile_photo = serializers.ImageField(required=False, allow_null=True, write_only=True)
    profile_photo_url = serializers.SerializerMethodField()
    email_verified = serializers.SerializerMethodField()
    two_factor_enabled = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "email_verified", "first_name", "last_name",
            "bio", "profile_photo", "profile_photo_url", "two_factor_enabled",
        ]
        read_only_fields = [
            "id", "username", "email", "email_verified", "profile_photo_url", "two_factor_enabled",
        ]

    def get_profile_photo_url(self, user):
        photo = user.account_profile.profile_photo
        if not photo:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(photo.url) if request else photo.url

    def get_email_verified(self, user):
        return user.account_profile.email_verified

    def get_two_factor_enabled(self, user):
        return user.account_profile.two_factor_enabled

    def update(self, instance, validated_data):
        profile = instance.account_profile
        profile_data = validated_data.pop("account_profile", {})
        bio = profile_data.pop("bio", None)
        photo = validated_data.pop("profile_photo", serializers.empty)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if validated_data:
            instance.save()
        if bio is not None:
            profile.bio = bio
        if photo is not serializers.empty:
            if profile.profile_photo:
                profile.profile_photo.delete(save=False)
            profile.profile_photo = photo
        profile.save()
        return instance


class AccountSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AccountProfile
        fields = [
            "email_notifications", "push_notifications", "in_app_notifications", "task_reminders",
            "daily_summary", "weekly_summary", "quiet_hours_start", "quiet_hours_end",
            "language", "time_zone", "date_format", "time_format", "week_start_day",
            "default_screen", "font_size", "appearance",
        ]

    def validate_time_zone(self, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise serializers.ValidationError("Enter a valid IANA time zone.")
        return value

    def validate_week_start_day(self, value):
        if value > 6:
            raise serializers.ValidationError("Use 0 for Monday through 6 for Sunday.")
        return value

    def validate(self, attrs):
        start = attrs.get("quiet_hours_start", self.instance.quiet_hours_start)
        end = attrs.get("quiet_hours_end", self.instance.quiet_hours_end)
        if (start is None) != (end is None):
            raise serializers.ValidationError({
                "quiet_hours_start": "Set both quiet-hours times or leave both empty.",
                "quiet_hours_end": "Set both quiet-hours times or leave both empty.",
            })
        return attrs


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


class UserLinkedSerializer(serializers.ModelSerializer):
    source_life_item_id = serializers.SerializerMethodField()

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)

    def get_source_life_item_id(self, obj):
        if obj.life_item_id and obj.life_item.user_id == obj.user_id:
            return obj.life_item_id
        return None

    def validate_life_item(self, value):
        if value and value.user_id != self.context["request"].user.id:
            raise serializers.ValidationError("The selected Life Item does not belong to this account.")
        return value


class ReminderSerializer(UserLinkedSerializer):
    class Meta:
        model = Reminder
        fields = [
            "id", "life_item", "title", "reminder_date",
            "repeat_rule", "notification_time", "status", "source_life_item_id",
        ]


class TaskSerializer(UserLinkedSerializer):
    class Meta:
        model = Task
        fields = [
            "id", "life_item", "title", "description", "due_date", "priority", "status",
            "source_life_item_id",
        ]


class SubscriptionSerializer(UserLinkedSerializer):
    class Meta:
        model = Subscription
        fields = [
            "id", "life_item", "provider", "amount",
            "billing_frequency", "next_renewal_date", "status", "source_life_item_id",
        ]


class CalendarEventSerializer(UserLinkedSerializer):
    class Meta:
        model = CalendarEvent
        fields = [
            "id", "life_item", "title", "start_date", "end_date", "external_calendar_id",
            "source_life_item_id",
        ]


class DeviceSessionSerializer(serializers.ModelSerializer):
    current = serializers.SerializerMethodField()

    class Meta:
        model = DeviceSession
        fields = ["id", "device_id", "device_name", "created_at", "last_activity_at", "expires_at", "current"]

    def get_current(self, obj):
        return str(obj.pk) == str(self.context["request"].device_session.pk)


class CaptureAnalyzeSerializer(serializers.Serializer):
    image_base64 = serializers.CharField()
    media_type = serializers.ChoiceField(
        choices=["image/jpeg", "image/png", "image/webp"], default="image/jpeg"
    )


class VoiceParseSerializer(serializers.Serializer):
    text = serializers.CharField()
