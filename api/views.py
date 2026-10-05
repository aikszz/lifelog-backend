from django.contrib.auth import get_user_model
from rest_framework import viewsets, generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import LifeItem, Reminder, Task, Subscription, CalendarEvent
from .serializers import (
    RegisterSerializer, UserProfileSerializer, LifeItemSerializer, ReminderSerializer,
    TaskSerializer, SubscriptionSerializer, CalendarEventSerializer,
    CaptureAnalyzeSerializer, VoiceParseSerializer,
)
from .services import analyze_document_image, parse_voice_command, ExtractionError


User = get_user_model()


class RegisterView(generics.CreateAPIView):
    """POST /api/auth/register/ — public, creates a new user.
    Login itself is handled by SimpleJWT's built-in token endpoints
    (see urls.py: /api/auth/login/ and /api/auth/refresh/)."""
    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]


class UserProfileView(generics.RetrieveUpdateAPIView):
    """GET/PATCH /api/auth/me/ — the logged-in user's own profile.
    Used by the app's Settings screen."""
    serializer_class = UserProfileSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user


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

class VoiceParseView(APIView):
    """POST /api/voice/parse/
    Body: { "text": "Remind me to renew my driver's license next month" }

    Sends transcribed voice text to Gemini and returns a structured
    task suggestion (title, category, suggested date). Spec section 8.
    """

    def post(self, request):
        serializer = VoiceParseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = parse_voice_command(text=serializer.validated_data["text"])
        except ExtractionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        return Response(result, status=status.HTTP_200_OK)