
import logging

from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from rest_framework import viewsets, generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import LifeItem, Reminder, Task, Subscription, CalendarEvent
from .serializers import (
    RegisterSerializer,
    UserProfileSerializer,
    LifeItemSerializer,
    ReminderSerializer,
    TaskSerializer,
    SubscriptionSerializer,
    CalendarEventSerializer,
    CaptureAnalyzeSerializer,
    VoiceParseSerializer,
)
from .services import analyze_document_image, parse_voice_command, ExtractionError

from .firebase_client import db


logger = logging.getLogger(__name__)
User = get_user_model()


class RegisterView(generics.CreateAPIView):
    """POST /api/auth/register/ — public, creates a new user."""
    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]


class UserProfileView(generics.RetrieveUpdateAPIView):
    """GET/PATCH /api/auth/me/ — the logged-in user's own profile."""

    serializer_class = UserProfileSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user


class UserScopedModelViewSet(viewsets.ModelViewSet):
    """Users should only see and edit their own records."""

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
    """Analyze an uploaded document image."""

    def post(self, request):
        serializer = CaptureAnalyzeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = analyze_document_image(
                image_base64=serializer.validated_data["image_base64"],
                media_type=serializer.validated_data["media_type"],
            )
        except ExtractionError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(result, status=status.HTTP_200_OK)


class VoiceParseView(APIView):
    """Parse a voice command into a structured task suggestion."""

    def post(self, request):
        serializer = VoiceParseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = parse_voice_command(
                text=serializer.validated_data["text"]
            )
        except ExtractionError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(result, status=status.HTTP_200_OK)


@require_GET
def firebase_connection_test(request):
    """Temporary endpoint to test Firestore connectivity."""

    try:
        # Read-only check; works even if Firestore is empty.
        list(db.collections())

        return JsonResponse({
            "connected": True,
            "message": "Django connected to Firebase successfully.",
        })

    except Exception:
        logger.exception("Firebase connection test failed")

        return JsonResponse(
            {
                "connected": False,
                "message": "Firebase connection failed. Check server logs.",
            },
            status=500,
        )
