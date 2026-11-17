from django.apps import AppConfig


class ApiConfig(AppConfig):
    name = "api"
    # Shown in the admin (section heading, breadcrumb, page title) instead of "Api".
    verbose_name = "LifeLog"
    default_auto_field = "django.db.models.BigAutoField"