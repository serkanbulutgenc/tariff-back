from django.conf import settings
from django.db import models


class InactivityWarning(models.Model):
    """When an unused Hesap was last told that it will be deleted."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="inactivity_warning",
    )
    # Counts only while it is later than the last login.
    sent_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"{self.user_id}: {self.sent_at:%Y-%m-%d}"
