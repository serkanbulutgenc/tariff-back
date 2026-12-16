from django.db import transaction
from django.utils import timezone

from .models import Edition


@transaction.atomic
def publish_edition(year: int) -> Edition:
    """Make the edition of ``year`` the only current one."""
    edition = Edition.objects.select_for_update().get(year=year)
    Edition.objects.filter(is_current=True).update(is_current=False)
    edition.is_current = True
    edition.published_at = timezone.now()
    edition.save(update_fields=["is_current", "published_at"])
    return edition
