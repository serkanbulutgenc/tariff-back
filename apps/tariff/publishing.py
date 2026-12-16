from django.db import transaction
from django.utils import timezone

from .models import GENERAL_GROUP
from .models import Edition
from .models import Level


class PublishError(Exception):
    """The edition is not fit to be shown to visitors."""


@transaction.atomic
def publish_edition(year: int) -> Edition:
    """Make the edition of ``year`` the only current one."""
    edition = Edition.objects.select_for_update().get(year=year)
    _require_rates(edition)
    Edition.objects.filter(is_current=True).update(is_current=False)
    edition.is_current = True
    edition.published_at = timezone.now()
    edition.save(update_fields=["is_current", "published_at"])
    return edition


def _require_rates(edition: Edition) -> None:
    """Refuse a tree without rates. Importing the tree again removes them."""
    gtips = edition.nodes.filter(level=Level.GTIP)
    if (
        not edition.origin_groups.filter(code=GENERAL_GROUP).exists()
        or gtips.exclude(rates__group__code=GENERAL_GROUP).exists()
    ):
        msg = (
            f"{edition.year} Cetvel Sürümü'nün oranları yüklenmemiş; "
            "önce import_rates çalıştırın."
        )
        raise PublishError(msg)
