from django.apps import AppConfig
from django.contrib.admin import apps as admin_apps


class YonetimConfig(AppConfig):
    name = "apps.yonetim"
    default_auto_field = "django.db.models.BigAutoField"
    default = True

    def ready(self) -> None:
        from . import signals  # noqa: F401, PLC0415


class AdminConfig(admin_apps.AdminConfig):
    """Django admin, with the site that asks for the code."""

    default = False
    default_site = "apps.yonetim.admin_site.AdminSite"
