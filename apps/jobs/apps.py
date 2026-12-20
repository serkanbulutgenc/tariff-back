from django.apps import AppConfig


class JobsConfig(AppConfig):
    """Long jobs, run by the Celery worker (docs ADR 0004)."""

    name = "apps.jobs"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from . import tasks  # noqa: F401, PLC0415
