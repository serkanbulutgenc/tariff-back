import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class SavedCode(models.Model):
    """A Kod a Üye keeps, tied to no Cetvel Sürümü.

    ``name`` is the snapshot shown once the current edition no longer has the Kod;
    publishing an edition refreshes it for every model based on this one.
    """

    code = models.CharField(max_length=12)
    name = models.TextField()
    saved_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True

    def __str__(self):
        return self.code


class Favorite(SavedCode):
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorites",
    )

    class Meta:
        ordering = ["-saved_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["member", "code"],
                name="me_unique_favorite_per_member",
            ),
        ]
        indexes = [
            models.Index(
                fields=["member", "-saved_at", "-id"],
                name="me_favorite_newest_first",
            ),
        ]


class RecentVisit(SavedCode):
    """A Son Ziyaret; ``saved_at`` is when the Kod was last opened."""

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recent_visits",
    )

    class Meta:
        ordering = ["-saved_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["member", "code"],
                name="me_unique_recent_per_member",
            ),
        ]
        indexes = [
            models.Index(
                fields=["member", "-saved_at", "-id"],
                name="me_recent_newest_first",
            ),
        ]


class CodeList(models.Model):
    """A Liste: named and ordered by its Üye. The API knows it by ``public_id``."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="code_lists",
    )
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.name


class ListEntry(SavedCode):
    """A Kod in a Liste. ``position`` counts from 0 without gaps."""

    code_list = models.ForeignKey(
        CodeList,
        on_delete=models.CASCADE,
        related_name="entries",
    )
    note = models.CharField(max_length=200, blank=True)
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["code_list", "code"],
                name="me_unique_entry_per_list",
            ),
        ]
