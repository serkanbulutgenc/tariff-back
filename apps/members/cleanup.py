"""Which Hesaps are deleted or warned, run once a day (#54, #57)."""

import logging
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta

from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import QuerySet
from django.db.models.functions import Coalesce

from apps.members.deletion import delete_account
from apps.members.models import InactivityWarning

logger = logging.getLogger(__name__)

# A Hesap never verified is deleted when it is older than this.
UNVERIFIED_FOR = timedelta(days=7)
# One not logged into for this long is warned, and deleted NOTICE later.
INACTIVE_YEARS = 2
NOTICE = timedelta(days=30)


@dataclass
class Result:
    deleted_unverified: int = 0
    deleted_inactive: int = 0
    warned: int = 0
    failed_warnings: int = 0


def _years_before(moment: datetime, years: int) -> datetime:
    try:
        return moment.replace(year=moment.year - years)
    except ValueError:  # 29 February
        return moment.replace(year=moment.year - years, day=28)


def _hesaps() -> QuerySet:
    """Users that signed up. Staff and superusers are never among them."""
    return get_user_model().objects.filter(
        Exists(EmailAddress.objects.filter(user=OuterRef("pk"))),
        is_staff=False,
        is_superuser=False,
    )


def _verified_addresses() -> QuerySet:
    return EmailAddress.objects.filter(user=OuterRef("pk"), verified=True)


def _delete(accounts: QuerySet) -> int:
    deleted = 0
    for pk in list(accounts.values_list("pk", flat=True)):
        with transaction.atomic():
            # Checked again under a lock: a login may have just happened.
            user = accounts.select_for_update(of=("self",)).filter(pk=pk).first()
            if user:
                delete_account(user)
                deleted += 1
    return deleted


def _warn(user) -> bool:
    address = (
        EmailAddress.objects.filter(user=user, verified=True)
        .order_by("-primary")
        .first()
    )
    try:
        get_adapter().send_mail("account/email/inactivity_warning", address.email, {})
    except Exception as error:  # noqa: BLE001 - whatever the mail backend raises
        # Only the kind: the message may hold the address.
        logger.error("Inactivity warning not sent: %s", type(error).__name__)  # noqa: TRY400
        return False
    return True


def clean_up_accounts(now: datetime) -> Result:
    result = Result()
    if not settings.MEMBERSHIP_ENABLED:
        # Nobody can log in, so no warning given earlier gave anyone 30 days.
        InactivityWarning.objects.all().delete()
        return result

    result.deleted_unverified = _delete(
        _hesaps().filter(
            ~Exists(_verified_addresses()),
            date_joined__lt=now - UNVERIFIED_FOR,
        ),
    )

    unused = (
        _hesaps()
        .annotate(used_at=Coalesce("last_login", "date_joined"))
        .filter(
            Exists(_verified_addresses()),
            used_at__lte=_years_before(now, INACTIVE_YEARS),
        )
    )
    # A warning older than the last login is from an earlier time of disuse.
    warnings = InactivityWarning.objects.filter(
        user=OuterRef("pk"),
        sent_at__gt=OuterRef("used_at"),
    )
    result.deleted_inactive = _delete(
        unused.filter(Exists(warnings.filter(sent_at__lte=now - NOTICE))),
    )
    for user in unused.filter(~Exists(warnings)):
        # Recorded only once sent: an unsent warning never leads to deletion.
        if _warn(user):
            InactivityWarning.objects.update_or_create(
                user=user,
                defaults={"sent_at": now},
            )
            result.warned += 1
        else:
            result.failed_warnings += 1
    return result
