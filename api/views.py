import logging

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from firebase_admin import auth as firebase_auth
from rest_framework import generics, mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from . import embeddings

from .firebase_client import get_firebase_app
from .models import (
    LifeItem, Reminder, Task, Subscription, CalendarEvent, Notification, UserSettings,
)
from .permissions import RecentLoginRequired
from .serializers import (
    UserProfileSerializer,
    UserSettingsSerializer,
    LifeItemSerializer,
    ReminderSerializer,
    TaskSerializer,
    SubscriptionSerializer,
    CalendarEventSerializer,
    NotificationSerializer,
    CaptureAnalyzeSerializer,
    VoiceParseSerializer,
)
from .quickadd import (
    CommitSerializer, PhotoDraftRequestSerializer, QuickAddRequestSerializer,
    build_draft, build_photo_draft, commit_draft,
)
from .services import analyze_document_image, parse_voice_command, ExtractionError

logger = logging.getLogger(__name__)
User = get_user_model()


class UserProfileView(generics.RetrieveUpdateDestroyAPIView):
    """GET/PATCH /api/auth/me/ — the logged-in user's profile.
    DELETE /api/auth/me/ — delete the account (Firebase login + all data)."""

    serializer_class = UserProfileSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_permissions(self):
        perms = super().get_permissions()
        if self.request.method == "DELETE":
            # The app asks for the password again and sends a fresh token.
            perms.append(RecentLoginRequired())
        return perms

    def get_object(self):
        return self.request.user

    def perform_destroy(self, instance):
        # Remove the Firebase login first: if that fails we keep the data
        # and the user can retry, instead of orphaning a login.
        if instance.firebase_uid:
            try:
                firebase_auth.delete_user(instance.firebase_uid, app=get_firebase_app())
            except firebase_auth.UserNotFoundError:
                pass
        instance.delete()  # cascades to every feature table + notifications

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except Exception:
            logger.exception("Account deletion failed")
            return Response(
                {"error": "Could not delete account. Please try again."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )


class UserSettingsView(generics.RetrieveUpdateAPIView):
    """GET/PATCH /api/settings/ — notification and preference settings.
    The row is created with defaults the first time it is read."""

    serializer_class = UserSettingsSerializer

    def get_object(self):
        obj, _ = UserSettings.objects.get_or_create(user=self.request.user)
        return obj


class LogoutAllView(APIView):
    """POST /api/auth/logout-all/ — sign this account out everywhere.

    Revokes the Firebase refresh tokens (so no device can get a new token)
    and records a cut-off so tokens already issued stop working right away.
    The app signs out locally after calling this."""

    def post(self, request):
        user = request.user
        if user.firebase_uid:
            try:
                firebase_auth.revoke_refresh_tokens(user.firebase_uid, app=get_firebase_app())
            except Exception:
                logger.exception("Could not revoke Firebase sessions")
                return Response(
                    {"error": "Could not log out of all devices. Please try again."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
        user.sessions_revoked_at = timezone.now()
        user.save(update_fields=["sessions_revoked_at"])
        return Response({"ok": True})


class ExportDataView(APIView):
    """GET /api/auth/export/ — everything we store about the user, as JSON."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "export"

    def get(self, request):
        user = request.user
        ctx = {"request": request}
        settings_obj, _ = UserSettings.objects.get_or_create(user=user)

        def rows(queryset, serializer):
            return serializer(queryset.filter(user=user), many=True, context=ctx).data

        data = {
            "exported_at": timezone.now().isoformat(),
            "profile": UserProfileSerializer(user, context=ctx).data,
            "settings": UserSettingsSerializer(settings_obj, context=ctx).data,
            "life_items": rows(LifeItem.objects.defer("embedding").prefetch_related("extracted_fields"), LifeItemSerializer),
            "tasks": rows(Task.objects.all(), TaskSerializer),
            "reminders": rows(Reminder.objects.all(), ReminderSerializer),
            "subscriptions": rows(Subscription.objects.all(), SubscriptionSerializer),
            "calendar_events": rows(CalendarEvent.objects.all(), CalendarEventSerializer),
            "notifications": rows(Notification.objects.all(), NotificationSerializer),
        }
        response = Response(data)
        response["Content-Disposition"] = 'attachment; filename="lifelog-export.json"'
        return response


class UserScopedModelViewSet(viewsets.ModelViewSet):
    """Users only see and edit their own records."""

    def get_queryset(self):
        return self.queryset.filter(user=self.request.user)


class NotifyOnCreateMixin:
    """Create a Notification in the SAME transaction as the record, so the
    two can never disagree."""

    notify_title = ""
    notify_message = ""
    notify_type = ""

    def save_kwargs(self):
        """Extra fields to save with the new record (none by default)."""
        return {}

    def perform_create(self, serializer):
        with transaction.atomic():
            obj = serializer.save(**self.save_kwargs())
            prefs = UserSettings.objects.filter(user=self.request.user).first()
            if prefs is None or prefs.notify_in_app:  # respect the Settings toggle
                Notification.objects.create(
                    user=self.request.user,
                    title=self.notify_title,
                    message=self.notify_message,
                    notification_type=self.notify_type,
                    related_object_type=self.notify_type,
                    related_object_id=str(obj.pk),
                )


class LifeItemViewSet(NotifyOnCreateMixin, UserScopedModelViewSet):
    """Items. `GET ?q=...` searches by meaning (see api/embeddings.py)."""

    # The embedding (768 numbers per item) is never loaded or sent to the app.
    queryset = LifeItem.objects.defer("embedding").prefetch_related("extracted_fields")
    serializer_class = LifeItemSerializer
    filterset_fields = ["status", "category"]
    notify_title = "Item saved"
    notify_message = "A new item has been saved to your LifeLog."
    notify_type = "life_item"
    MAX_QUERY_CHARS = 300

    def get_throttles(self):
        throttles = super().get_throttles()
        if getattr(self, "action", None) == "list" and self.request.query_params.get("q", "").strip():
            self.throttle_scope = "search"  # each ?q= search costs one embedding call
            throttles.append(ScopedRateThrottle())
        return throttles

    def save_kwargs(self):
        return {"embedding": self._new_embedding}

    def perform_create(self, serializer):
        data = serializer.validated_data
        self._new_embedding = embeddings.embed_item_fields(
            data.get("title", ""), data.get("category", LifeItem.Category.OTHER), data.get("summary", ""),
        )
        super().perform_create(serializer)

    def perform_update(self, serializer):
        changed = serializer.validated_data
        if {"title", "category", "summary"} & set(changed):
            item = serializer.instance
            vector = embeddings.embed_item_fields(
                changed.get("title", item.title),
                changed.get("category", item.category),
                changed.get("summary", item.summary),
            )
            serializer.save(embedding=vector)
        else:
            serializer.save()

    def list(self, request, *args, **kwargs):
        query = request.query_params.get("q", "").strip()[: self.MAX_QUERY_CHARS]
        if not query:
            return super().list(request, *args, **kwargs)

        mine = self.filter_queryset(self.get_queryset())  # this user's items + filters
        vector = embeddings.generate_embedding(query)
        if vector is not None:
            results = embeddings.rank_by_similarity(mine, vector, max_distance=embeddings.SEARCH_DISTANCE)
        else:
            results = mine.filter(Q(title__icontains=query) | Q(summary__icontains=query))

        page = self.paginate_queryset(results)
        serializer = self.get_serializer(page if page is not None else results, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)


class ReminderViewSet(NotifyOnCreateMixin, UserScopedModelViewSet):
    queryset = Reminder.objects.all()
    serializer_class = ReminderSerializer
    filterset_fields = ["status", "life_item"]
    notify_title = "Reminder created"
    notify_message = "A new reminder was added to your LifeLog."
    notify_type = "reminder"


class TaskViewSet(UserScopedModelViewSet):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    filterset_fields = ["status", "priority", "life_item"]


class SubscriptionViewSet(NotifyOnCreateMixin, UserScopedModelViewSet):
    queryset = Subscription.objects.all()
    serializer_class = SubscriptionSerializer
    filterset_fields = ["status", "billing_frequency"]
    notify_title = "Subscription added"
    notify_message = "A new subscription has been added to your LifeLog."
    notify_type = "subscription"


class CalendarEventViewSet(UserScopedModelViewSet):
    queryset = CalendarEvent.objects.all()
    serializer_class = CalendarEventSerializer
    filterset_fields = ["life_item"]


class NotificationViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """
    GET    /api/notifications/             list (newest first, paginated)
    DELETE /api/notifications/<id>/        delete one
    PATCH  /api/notifications/<id>/read/   mark one as read
    POST   /api/notifications/read-all/    mark all as read
    """

    serializer_class = NotificationSerializer
    filterset_fields = ["is_read", "notification_type"]

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)

    @action(detail=True, methods=["patch"], url_path="read")
    def read(self, request, pk=None):
        notification = self.get_object()
        notification.is_read = True
        notification.save(update_fields=["is_read", "updated_at"])
        return Response(self.get_serializer(notification).data)

    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        updated = self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response({"updated": updated})


class CaptureAnalyzeView(APIView):
    """Analyze an uploaded document image (does NOT save anything)."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ai"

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
    """Parse a voice command into a structured task suggestion."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ai"

    def post(self, request):
        serializer = VoiceParseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = parse_voice_command(
                text=serializer.validated_data["text"],
                today=serializer.validated_data.get("today"),
            )
        except ExtractionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        return Response(result, status=status.HTTP_200_OK)


class QuickAddView(APIView):
    """POST /api/capture/quick-add/ — turn a typed note into a DRAFT.
    The AI only suggests; nothing is saved here."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ai"

    def post(self, request):
        serializer = QuickAddRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            draft = build_draft(
                request.user, serializer.validated_data["text"], serializer.validated_data["now"],
            )
        except ExtractionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(draft, status=status.HTTP_200_OK)


class CaptureCommitView(APIView):
    """POST /api/capture/commit/ — save what the person approved on the
    review card, all in one transaction."""

    def post(self, request):
        serializer = CommitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = commit_draft(request.user, serializer.validated_data)
        return Response(result, status=status.HTTP_201_CREATED)


class PhotoDraftView(APIView):
    """POST /api/capture/photo-draft/ — read a document photo and return a
    DRAFT for the review card. Nothing is saved, and the photo is not kept."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "ai"

    def post(self, request):
        serializer = PhotoDraftRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        v = serializer.validated_data
        try:
            draft = build_photo_draft(request.user, v["image_base64"], v["media_type"], v["now"])
        except ExtractionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(draft, status=status.HTTP_200_OK)


class HealthView(APIView):
    """GET /api/health/ — no login, no database. Used by an uptime pinger so
    the free Render server does not go to sleep."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = []

    def get(self, request):
        return Response({"ok": True})