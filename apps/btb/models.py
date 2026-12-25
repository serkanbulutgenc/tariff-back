"""Bağlayıcı Tarife Bilgisi (BTB): kept apart from Edition and Node.

A BTB is identified by its number and cites one or more codes by their digits;
there is no foreign key to a Node.
"""

from django.core.validators import RegexValidator
from django.db import models

# A BTB missing from this many complete walks in a row is hidden, never deleted.
HIDDEN_AFTER_MISSED_WALKS = 2


class BtbQuerySet(models.QuerySet):
    def visible(self):
        """The one definition of visible; the sync and the API both use it."""
        return self.filter(missing_walks__lt=HIDDEN_AFTER_MISSED_WALKS)


class Btb(models.Model):
    no = models.CharField(max_length=100, unique=True)
    # Verbatim from the source.
    description = models.TextField()
    rationale = models.TextField(blank=True)
    validity_start = models.DateField()
    last_synced_at = models.DateTimeField(null=True, blank=True)
    # Complete walks in a row in which the list did not show it.
    missing_walks = models.PositiveSmallIntegerField(default=0)
    missing_since = models.DateTimeField(null=True, blank=True)

    objects = BtbQuerySet.as_manager()

    def __str__(self):
        return self.no


class BtbCode(models.Model):
    btb = models.ForeignKey(Btb, on_delete=models.CASCADE, related_name="codes")
    # Digits only, as cited: it may be shorter than 12.
    code = models.CharField(
        max_length=12,
        db_index=True,
        validators=[RegexValidator(r"\A[0-9]+\Z", "Yalnızca rakam.")],
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["btb", "code"],
                name="btb_unique_code_per_btb",
            ),
        ]

    def __str__(self):
        return f"{self.btb_id} {self.code}"


class Outcome(models.TextChoices):
    OK = "ok"
    INCOMPLETE = "incomplete"
    FAILED = "failed"


class SyncRun(models.Model):
    """One run of the sync. Nothing personal is kept."""

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=10, choices=Outcome, blank=True)
    # The whole list was walked: only such a run counts for hiding and for synced_at.
    complete = models.BooleanField(default=False)
    pages_read = models.PositiveIntegerField(default=0)
    # BTBs the list showed on a complete walk; empty on any other run.
    rows_seen = models.PositiveIntegerField(null=True, blank=True)
    new = models.PositiveIntegerField(default=0)
    changed = models.PositiveIntegerField(default=0)
    hidden = models.PositiveIntegerField(default=0)
    failed_details = models.PositiveIntegerField(default=0)
    # A short message.
    error = models.CharField(max_length=500, blank=True)

    def __str__(self):
        return f"{self.started_at:%Y-%m-%d %H:%M} {self.outcome}"
