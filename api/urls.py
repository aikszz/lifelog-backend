from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .views import (
    RegisterView, UserProfileView, LifeItemViewSet, ReminderViewSet,
    TaskViewSet, SubscriptionViewSet, CalendarEventViewSet,
    CaptureAnalyzeView, VoiceParseView,firebase_connection_test, NotificationListView,
    NotificationMarkReadView,
    NotificationDeleteView,
)

router = DefaultRouter()
router.register("life-items", LifeItemViewSet, basename="life-item")
router.register("reminders", ReminderViewSet, basename="reminder")
router.register("tasks", TaskViewSet, basename="task")
router.register("subscriptions", SubscriptionViewSet, basename="subscription")
router.register("calendar-events", CalendarEventViewSet, basename="calendar-event")

urlpatterns = [
    path("auth/register/", RegisterView.as_view(), name="register"),
    path("auth/login/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("capture/analyze/", CaptureAnalyzeView.as_view(), name="capture-analyze"),
    path("auth/me/", UserProfileView.as_view(), name="user-profile"),
    path("voice/parse/", VoiceParseView.as_view(), name="voice-parse"),
    path("firebase-test/",firebase_connection_test,name="firebase_test"), 
    path( "notifications/",NotificationListView.as_view(),name="notification-list"),
    path("notifications/<str:notification_id>/read/",NotificationMarkReadView.as_view(),name="notification-mark-read"),
    path( "notifications/<str:notification_id>/", NotificationDeleteView.as_view(), name="notification-delete"),


    
    path("", include(router.urls)),

]
