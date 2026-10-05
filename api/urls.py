from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .account_views import (
    AccountDeleteView, ChangeEmailConfirmView, ChangeEmailStartView,
    AccountRestoreView, ChangePasswordView, DashboardView, EmailVerificationResendView,
    LoginVerificationView, LoginView, LogoutView,
    PasswordResetConfirmView, PasswordResetRequestView, ProfilePhotoDeleteView,
    RegisterView, ResendChallengeView, RevokeAllSessionsView, SessionListView,
    SessionRevokeView, TokenRefreshView, TwoFactorConfirmView,
    TwoFactorDisableConfirmView, TwoFactorDisableStartView, TwoFactorSetupView,
    TemporaryAccountListView, UserExportView, UserProfileView, UserSettingsView,
    VerifyRegistrationView,
)
from .views import (
    CalendarEventViewSet, CaptureAnalyzeView, LifeItemViewSet, ReminderViewSet,
    SubscriptionViewSet, TaskViewSet, VoiceParseView,
)

router = DefaultRouter()
router.register("life-items", LifeItemViewSet, basename="life-item")
router.register("reminders", ReminderViewSet, basename="reminder")
router.register("tasks", TaskViewSet, basename="task")
router.register("subscriptions", SubscriptionViewSet, basename="subscription")
router.register("calendar-events", CalendarEventViewSet, basename="calendar-event")

urlpatterns = [
    path("auth/register/", RegisterView.as_view(), name="register"),
    path("auth/login/", LoginView.as_view(), name="token_obtain_pair"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("auth/email/verify/", VerifyRegistrationView.as_view(), name="email-verify"),
    path("auth/email/verification/resend/", EmailVerificationResendView.as_view(), name="email-verification-resend"),
    path("auth/code/resend/", ResendChallengeView.as_view(), name="code-resend"),
    path("auth/password-reset/", PasswordResetRequestView.as_view(), name="password-reset"),
    path("auth/password-reset/confirm/", PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("auth/password/change/", ChangePasswordView.as_view(), name="password-change"),
    path("auth/email/change/", ChangeEmailStartView.as_view(), name="email-change"),
    path("auth/email/change/confirm/", ChangeEmailConfirmView.as_view(), name="email-change-confirm"),
    path("auth/login/verify/", LoginVerificationView.as_view(), name="login-verify"),
    path("auth/logout/", LogoutView.as_view(), name="logout"),
    path("auth/logout-all/", RevokeAllSessionsView.as_view(), name="logout-all"),
    path("auth/2fa/setup/", TwoFactorSetupView.as_view(), name="two-factor-setup"),
    path("auth/2fa/confirm/", TwoFactorConfirmView.as_view(), name="two-factor-confirm"),
    path("auth/2fa/disable/", TwoFactorDisableStartView.as_view(), name="two-factor-disable"),
    path("auth/2fa/disable/confirm/", TwoFactorDisableConfirmView.as_view(), name="two-factor-disable-confirm"),
    path("auth/me/", UserProfileView.as_view(), name="user-profile"),
    path("auth/profile-photo/", ProfilePhotoDeleteView.as_view(), name="profile-photo-delete"),
    path("auth/settings/", UserSettingsView.as_view(), name="user-settings"),
    path("auth/sessions/", SessionListView.as_view(), name="session-list"),
    path("auth/sessions/revoke-all/", RevokeAllSessionsView.as_view(), name="session-revoke-all"),
    path("auth/sessions/<uuid:session_id>/", SessionRevokeView.as_view(), name="session-revoke"),
    path("auth/account/", AccountDeleteView.as_view(), name="account-delete"),
    path("auth/account/restore/", AccountRestoreView.as_view(), name="account-restore"),
    path("auth/export/", UserExportView.as_view(), name="user-export"),
    path("ops/accounts/", TemporaryAccountListView.as_view(), name="temporary-account-list"),
    path("dashboard/", DashboardView.as_view(), name="dashboard"),
    path("capture/analyze/", CaptureAnalyzeView.as_view(), name="capture-analyze"),
    path("voice/parse/", VoiceParseView.as_view(), name="voice-parse"),
    path("", include(router.urls)),
]
