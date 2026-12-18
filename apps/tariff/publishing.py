from django.db import transaction
from django.utils import timezone

from apps.me.records import refresh_names
from apps.search.index import build_index
from apps.search.index import switch_alias

from .models import GENERAL_GROUP
from .models import Edition
from .models import Level


class PublishError(Exception):
    """The edition is not fit to be shown to visitors."""


@transaction.atomic
def publish_edition(year: int) -> Edition:
    """Make the edition of ``year`` the only current one, in the database and search.

    Publishing an earlier edition again is the rollback.
    """
    edition = Edition.objects.select_for_update().get(year=year)
    _require_rates(edition)
    index = build_index(edition)
    Edition.objects.filter(is_current=True).update(is_current=False)
    edition.is_current = True
    edition.published_at = timezone.now()
    edition.save(update_fields=["is_current", "published_at"])
    refresh_names(edition)
    # Last, so that a failure rolls the database back.
    switch_alias(index)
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
