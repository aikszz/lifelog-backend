from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    UserProfileView, UserSettingsView, LogoutAllView, ExportDataView, LifeItemViewSet, ReminderViewSet, TaskViewSet,
    SubscriptionViewSet, CalendarEventViewSet, NotificationViewSet,
    CaptureAnalyzeView, VoiceParseView, QuickAddView, CaptureCommitView, PhotoDraftView, HealthView,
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
    path("health/", HealthView.as_view(), name="health"),
    path("auth/me/", UserProfileView.as_view(), name="user-profile"),
    path("auth/logout-all/", LogoutAllView.as_view(), name="logout-all"),
    path("auth/export/", ExportDataView.as_view(), name="export-data"),
    path("settings/", UserSettingsView.as_view(), name="user-settings"),
    path("capture/analyze/", CaptureAnalyzeView.as_view(), name="capture-analyze"),
    path("capture/quick-add/", QuickAddView.as_view(), name="capture-quick-add"),
    path("capture/photo-draft/", PhotoDraftView.as_view(), name="capture-photo-draft"),
    path("capture/commit/", CaptureCommitView.as_view(), name="capture-commit"),
    path("voice/parse/", VoiceParseView.as_view(), name="voice-parse"),
    path("", include(router.urls)),
]