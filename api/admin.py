from django.contrib import admin
from .models import LifeItem, ExtractedData, Reminder, Task, Subscription, CalendarEvent

admin.site.register(LifeItem)
admin.site.register(ExtractedData)
admin.site.register(Reminder)
admin.site.register(Task)
admin.site.register(Subscription)
admin.site.register(CalendarEvent)
