from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    User, LifeItem, ExtractedData, Reminder, Task,
    Subscription, CalendarEvent, Notification, UserSettings,
)


@admin.register(User)
class FirebaseUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Firebase", {"fields": ("firebase_uid", "bio", "sessions_revoked_at")}),)
    list_display = ("username", "email", "firebase_uid", "is_staff")
    search_fields = ("username", "email", "firebase_uid")


admin.site.register(LifeItem)
admin.site.register(ExtractedData)
admin.site.register(Reminder)
admin.site.register(Task)
admin.site.register(Subscription)
admin.site.register(CalendarEvent)
admin.site.register(Notification)
admin.site.register(UserSettings)