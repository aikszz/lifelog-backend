
from datetime import datetime, timezone

from google.cloud.firestore_v1 import Query

from .firebase_client import db


def _user_notifications(user_id):
    """Return the notification collection for one Django user."""
    return (
        db.collection("users")
        .document(str(user_id))
        .collection("notifications")
    )


def _serialize_notification(snapshot):
    """Convert a Firestore document to JSON-friendly data."""
    data = snapshot.to_dict() or {}

    created_at = data.get("created_at")
    if created_at is not None:
        data["created_at"] = created_at.isoformat()

    updated_at = data.get("updated_at")
    if updated_at is not None:
        data["updated_at"] = updated_at.isoformat()

    data["id"] = snapshot.id
    return data


def create_notification(
    user_id,
    title,
    message,
    notification_type="general",
    related_object_type=None,
    related_object_id=None,
):
    """
    Create a notification for a specific Django user.

    Call this from trusted backend code, not directly from
    an unrestricted public endpoint.
    """
    now = datetime.now(timezone.utc)

    notification = {
        "title": str(title)[:150],
        "message": str(message)[:2000],
        "type": str(notification_type)[:50],
        "is_read": False,
        "created_at": now,
        "updated_at": now,
        "related_object_type": related_object_type,
        "related_object_id": (
            str(related_object_id)
            if related_object_id is not None
            else None
        ),
    }

    document_ref = _user_notifications(user_id).document()
    document_ref.set(notification)

    return {
        "id": document_ref.id,
        **{
            key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in notification.items()
        },
    }


def list_notifications(user_id, limit=100):
    """List only this user's most recent notifications."""
    query = (
        _user_notifications(user_id)
        .order_by("created_at", direction=Query.DESCENDING)
        .limit(limit)
    )

    return [
        _serialize_notification(snapshot)
        for snapshot in query.stream()
    ]


def mark_notification_read(user_id, notification_id):
    """Mark a notification as read only within this user's collection."""
    document_ref = _user_notifications(user_id).document(notification_id)
    snapshot = document_ref.get()

    if not snapshot.exists:
        return None

    document_ref.update({
        "is_read": True,
        "updated_at": datetime.now(timezone.utc),
    })

    return _serialize_notification(document_ref.get())


def delete_notification(user_id, notification_id):
    """Delete only a notification owned by this user."""
    document_ref = _user_notifications(user_id).document(notification_id)
    snapshot = document_ref.get()

    if not snapshot.exists:
        return False

    document_ref.delete()
    return True
