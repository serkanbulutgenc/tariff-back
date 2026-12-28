"""The tariff operations of the panel (tariff-infra#108)."""

from pathlib import Path

from django.conf import settings
from django.db import models

from apps.jobs.models import Job

# Fixed names on disk: the client's own never reach a path or a report.
FILE_NAMES = {
    "tree": "tree.json",
    "rates": "rates.csv",
    "groups": "groups.csv",
    "items": "items.csv",
    "members": "members.csv",
}
# The files each kind of import needs; a rates import also reads members.csv
# when it was uploaded with them.
NEEDED_FILES = {
    "tree": ["tree"],
    "rates": ["rates", "groups"],
    "items": ["items"],
    "members": ["members"],
}


class TariffUpload(models.Model):
    """The files uploaded together, kept so that a dry run and its import use the
    very same ones. They are in a directory of their own, outside any public path.
    """

    created_at = models.DateTimeField(auto_now_add=True)
    tree_size = models.PositiveIntegerField(null=True, blank=True)
    rates_size = models.PositiveIntegerField(null=True, blank=True)
    groups_size = models.PositiveIntegerField(null=True, blank=True)
    items_size = models.PositiveIntegerField(null=True, blank=True)
    members_size = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return f"Yükleme #{self.pk}"

    @property
    def directory(self) -> Path:
        return Path(settings.TARIFF_SOURCES) / "uploads" / str(self.pk)

    def sizes(self) -> dict[str, int | None]:
        return {kind: getattr(self, f"{kind}_size") for kind in FILE_NAMES}

    def path(self, kind: str) -> Path:
        return self.directory / FILE_NAMES[kind]


class TariffJob(models.Model):
    """What a tariff ``Job`` was asked to do, and what it found."""

    class Kind(models.TextChoices):
        TREE = "tree", "Tarife ağacı"
        RATES = "rates", "Oranlar"
        # May also write to the Geçerli Sürüm (ADR 0005).
        ITEMS = "items", "Kalem bilgileri"
        # The membership alone; may also write to the Geçerli Sürüm (ADR 0007).
        MEMBERS = "members", "Ülke üyelikleri"
        # tariff-infra#109: no files, no dump; a Taslak Sürüm made Geçerli, or a
        # published one made Geçerli again.
        PUBLISH = "publish", "Yayınlama"
        ROLLBACK = "rollback", "Geri dönüş"

    job = models.OneToOneField(Job, on_delete=models.CASCADE, related_name="tariff")
    # Gone once the upload is deleted; the history stays.
    upload = models.ForeignKey(
        TariffUpload,
        null=True,
        on_delete=models.SET_NULL,
        related_name="jobs",
    )
    kind = models.CharField(max_length=10, choices=Kind)
    year = models.PositiveSmallIntegerField()
    dry_run = models.BooleanField()
    # What it is doing now, for the panel. Written outside the import's own
    # transaction, or it would show only once it was over.
    step = models.CharField(max_length=100, blank=True)
    report = models.TextField(blank=True)
    # The dump taken before it wrote anything.
    dump = models.CharField(max_length=200, blank=True)
    # Who asked: the Hesap's id and nothing else, so that logs and history carry
    # no personal data. Not a foreign key: the record outlives the Hesap.
    actor_id = models.PositiveBigIntegerField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.kind} {self.year} ({self.job})"
