from django.apps import AppConfig


class MeConfig(AppConfig):
    """What a Üye keeps: everything under /api/v1/me/."""

    name = "apps.me"
    default_auto_field = "django.db.models.BigAutoField"
