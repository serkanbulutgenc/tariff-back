from django.apps import AppConfig
from django.conf import settings
from django.db.models.signals import post_delete


class MembersConfig(AppConfig):
    name = "apps.members"

    def ready(self):
        from apps.members.deletion import record_deletion  # noqa: PLC0415

        post_delete.connect(record_deletion, sender=settings.AUTH_USER_MODEL)
