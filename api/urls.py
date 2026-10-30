from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    UserProfileView, LifeItemViewSet, ReminderViewSet, TaskViewSet,
    SubscriptionViewSet, CalendarEventViewSet, NotificationViewSet,
    CaptureAnalyzeView, VoiceParseView,
)

router = DefaultRouter()
router.register("life-items", LifeItemViewSet, basename="life-item")
router.register("reminders", ReminderViewSet, basename="reminder")
router.register("tasks", TaskViewSet, basename="task")
router.register("subscriptions", SubscriptionViewSet, basename="subscription")
router.register("calendar-events", CalendarEventViewSet, basename="calendar-event")
router.register("notifications", NotificationViewSet, basename="notification")

# Login / register / refresh are gone: Firebase Auth handles those in the
# Flutter app. The API only receives the Firebase ID token.
urlpatterns = [
    path("auth/me/", UserProfileView.as_view(), name="user-profile"),
    path("capture/analyze/", CaptureAnalyzeView.as_view(), name="capture-analyze"),
    path("voice/parse/", VoiceParseView.as_view(), name="voice-parse"),
    path("", include(router.urls)),
]
