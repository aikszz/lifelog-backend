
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
from .notification_service import (
    create_notification,
    list_notifications,
    mark_notification_read,
    delete_notification,
)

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

    def perform_create(self, serializer):
        # Save the reminder to the existing Django database.
        reminder = serializer.save()

        # Add a separate notification to Firestore.
        # If Firestore is unavailable, keep the saved reminder.
        try:
            create_notification(
                user_id=self.request.user.pk,
                title="Reminder created",
                message="A new reminder was added to your LifeLog.",
                notification_type="reminder",
                related_object_type="reminder",
                related_object_id=reminder.pk,
            )
        except Exception:
            logger.exception(
                "Reminder saved, but its notification could not be created."
            )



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



class NotificationListView(APIView):
    """GET /api/notifications/ — list the logged-in user's notifications."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        try:
            notifications = list_notifications(
                user_id=request.user.pk,
            )

            return Response(
                {
                    "count": len(notifications),
                    "results": notifications,
                },
                status=status.HTTP_200_OK,
            )

        except Exception:
            logger.exception("Could not retrieve notifications")

            return Response(
                {"error": "Could not retrieve notifications."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )


class NotificationMarkReadView(APIView):
    """PATCH /api/notifications/<id>/read/ — mark one as read."""

    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, notification_id):
        try:
            notification = mark_notification_read(
                user_id=request.user.pk,
                notification_id=notification_id,
            )

            if notification is None:
                return Response(
                    {"error": "Notification not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            return Response(notification, status=status.HTTP_200_OK)

        except Exception:
            logger.exception("Could not mark notification as read")

            return Response(
                {"error": "Could not update notification."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )


class NotificationDeleteView(APIView):
    """DELETE /api/notifications/<id>/ — delete one notification."""

    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, notification_id):
        try:
            deleted = delete_notification(
                user_id=request.user.pk,
                notification_id=notification_id,
            )

            if not deleted:
                return Response(
                    {"error": "Notification not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            return Response(status=status.HTTP_204_NO_CONTENT)

        except Exception:
            logger.exception("Could not delete notification")

            return Response(
                {"error": "Could not delete notification."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
