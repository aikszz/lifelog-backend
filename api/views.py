from django.contrib.auth import get_user_model
from rest_framework import viewsets, generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import LifeItem, Reminder, Task, Subscription, CalendarEvent

from .serializers import (
    RegisterSerializer, UserProfileSerializer, LifeItemSerializer, ReminderSerializer,
    TaskSerializer, SubscriptionSerializer, CalendarEventSerializer,
    CaptureAnalyzeSerializer,
)
from .services import analyze_document_image, ExtractionError

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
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


class UserScopedModelViewSet(viewsets.ModelViewSet):
    """Base viewset: every model here belongs to a user, and a user
    should only ever see/edit their own rows."""

    def get_queryset(self):
        return self.queryset.filter(user=self.request.user)


class LifeItemViewSet(UserScopedModelViewSet):
    queryset = LifeItem.objects.all()
    serializer_class = LifeItemSerializer
    filterset_fields = ["status", "category"]


class ReminderViewSet(UserScopedModelViewSet):
    queryset = Reminder.objects.all()
    serializer_class = ReminderSerializer


class TaskViewSet(UserScopedModelViewSet):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer


class SubscriptionViewSet(UserScopedModelViewSet):
    queryset = Subscription.objects.all()
    serializer_class = SubscriptionSerializer


class CalendarEventViewSet(UserScopedModelViewSet):
    queryset = CalendarEvent.objects.all()
    serializer_class = CalendarEventSerializer


class CaptureAnalyzeView(APIView):
    """POST /api/capture/analyze/
    Body: { "image_base64": "...", "media_type": "image/jpeg" }

    Sends the image to Claude and returns structured extraction. This
    is the "AI Processing" step (spec section 3, Step 2) — it does NOT
    create a LifeItem. The Flutter app shows the result in the
    "AI Found" confirmation screen first; only on Confirm does the app
    call POST /api/life-items/ to actually save it. This keeps the
    human-in-the-loop confirmation step real, not just cosmetic.
    """

    def post(self, request):
        serializer = CaptureAnalyzeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = analyze_document_image(
                image_base64=serializer.validated_data["image_base64"],
                media_type=serializer.validated_data["media_type"],
            )
        except ExtractionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        return Response(result, status=status.HTTP_200_OK)
