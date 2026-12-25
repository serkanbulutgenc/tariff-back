"""Keeping the BTB copy in step with GTB (tariff-infra#141).

No command machinery here: run_sync() takes the client that reads GTB, so tests
hand it a fake. A walk is complete only if the client's walk() runs out; any
exception means an incomplete walk, and nothing is hidden on an incomplete or
unbelievable one. BTB text never goes into a message, a log or Sentry.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Protocol

import sentry_sdk
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import HIDDEN_AFTER_MISSED_WALKS
from .models import Btb
from .models import Outcome
from .models import SyncRun

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .gtb import Detail
    from .gtb import ListPage
    from .gtb import Row

logger = logging.getLogger(__name__)

# No complete walk for longer than this is worth a warning.
STALE_AFTER = timedelta(days=3)
# A walk with fewer rows than this share of the last complete one is not believed.
MIN_SHARE_OF_LAST_WALK = 0.5
_CHUNK = 5000


class Client(Protocol):
    def walk(self) -> Iterator[ListPage]: ...
    def fetch_detail(self, row: Row) -> Detail: ...


@dataclass
class Result:
    outcome: str = ""
    complete: bool = False
    pages_read: int = 0
    new: int = 0
    changed: int = 0
    hidden: int = 0
    failed_details: int = 0
    rows_seen: int | None = None


def _chunks(items: list[str]):
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


def _warn_if_stale() -> None:
    """One warning at most: no complete walk lately, or none ever.

    "None ever" counts from the oldest SyncRun, so the first run does not warn
    and a sync that keeps failing is heard of after three days, not never.
    """
    now = timezone.now()
    last = (
        SyncRun.objects.filter(complete=True, finished_at__isnull=False)
        .order_by("-finished_at")
        .values_list("finished_at", flat=True)
        .first()
    )
    if last is not None:
        if now - last > STALE_AFTER:
            sentry_sdk.capture_message(
                "No complete BTB walk for more than 3 days",
                level="warning",
            )
        return
    if SyncRun.objects.filter(complete=True).exists():
        # A complete run that never recorded its end: not "never".
        return
    first = (
        SyncRun.objects.order_by("started_at")
        .values_list("started_at", flat=True)
        .first()
    )
    if first is not None and now - first > STALE_AFTER:
        sentry_sdk.capture_message(
            "No complete BTB walk yet, and the first run was over 3 days ago",
            level="warning",
        )


def _last_rows_seen() -> int | None:
    """rows_seen of the latest complete walk; None if there is none to compare."""
    return (
        SyncRun.objects.filter(complete=True, finished_at__isnull=False)
        .order_by("-finished_at")
        .values_list("rows_seen", flat=True)
        .first()
    )


def _stored() -> dict[str, tuple]:
    """no -> (validity_start, codes) of every stored BTB."""
    found = {}
    for btb in Btb.objects.prefetch_related("codes"):
        found[btb.no] = (btb.validity_start, {c.code for c in btb.codes.all()})
    return found


def _write(row: Row, detail: Detail, now) -> None:
    """A BTB with its whole detail in one transaction; seen, so not missing."""
    with transaction.atomic():
        btb, _ = Btb.objects.update_or_create(
            no=row.btb_no,
            defaults={
                "description": detail.description,
                "rationale": detail.rationale,
                "validity_start": detail.valid_from,
                "last_synced_at": now,
                "missing_walks": 0,
                "missing_since": None,
            },
        )
        wanted = set(detail.gtips)
        btb.codes.exclude(code__in=wanted).delete()
        have = set(btb.codes.values_list("code", flat=True))
        btb.codes.bulk_create([btb.codes.model(btb=btb, code=c) for c in wanted - have])


def _close_complete_walk(seen: set[str], now, *, dry_run: bool) -> int:
    """Seen BTBs are not missing; unseen ones missed a walk. Returns newly hidden."""
    unseen = list(Btb.objects.exclude(no__in=seen).values_list("no", flat=True))
    newly_hidden = Btb.objects.filter(
        no__in=unseen,
        missing_walks=HIDDEN_AFTER_MISSED_WALKS - 1,
    ).count()
    if dry_run:
        return newly_hidden
    with transaction.atomic():
        Btb.objects.filter(no__in=seen).exclude(
            missing_walks=0,
            missing_since=None,
        ).update(missing_walks=0, missing_since=None)
        Btb.objects.filter(no__in=seen).update(last_synced_at=now)
        for part in _chunks(unseen):
            Btb.objects.filter(no__in=part, missing_walks=0).update(missing_since=now)
            Btb.objects.filter(no__in=part).update(missing_walks=F("missing_walks") + 1)
    return newly_hidden


def run_sync(
    client: Client,
    *,
    dry_run: bool = False,
    max_pages: int | None = None,
) -> Result:
    """Walk the list, store what is new or changed, hide what has gone.

    A dry run reads and counts, and writes nothing, not even a SyncRun; it asks
    for no details, so it counts new and changed from the list rows alone.
    """
    if not dry_run:
        _warn_if_stale()
    result = Result()
    run = None if dry_run else SyncRun.objects.create()
    error = ""
    try:
        try:
            _walk(client, result, dry_run=dry_run, max_pages=max_pages)
        except Exception as exception:
            result.outcome = Outcome.FAILED
            result.complete = False
            # The type only: the text of the page is not ours to pass on.
            error = type(exception).__name__
            sentry_sdk.capture_exception(exception)
            raise
    finally:
        if not result.outcome:
            result.outcome = Outcome.FAILED
            result.complete = False
            error = error or "interrupted"
        if run is not None:
            run.finished_at = timezone.now()
            run.outcome = result.outcome
            run.complete = result.complete
            run.pages_read = result.pages_read
            run.new = result.new
            run.changed = result.changed
            run.hidden = result.hidden
            run.failed_details = result.failed_details
            # Only a walk that ended up complete is something to compare with.
            run.rows_seen = result.rows_seen if result.complete else None
            run.error = error
            run.save()
    return result


def _walk(
    client: Client,
    result: Result,
    *,
    dry_run: bool,
    max_pages: int | None,
) -> None:
    now = timezone.now()
    stored = _stored()
    last_rows_seen = _last_rows_seen()
    seen: set[str] = set()
    # A run limited by --max-pages is never whole, even if the list ended there.
    reached_end = max_pages is None
    pages = client.walk()
    try:
        for page in pages:
            result.pages_read += 1
            for row in page.rows:
                seen.add(row.btb_no)
                _take(client, row, stored.get(row.btb_no), result, dry_run=dry_run)
            if max_pages is not None and result.pages_read >= max_pages:
                reached_end = False
                break
    finally:
        pages.close()
    if not reached_end:
        result.outcome = Outcome.INCOMPLETE
        return
    if (
        last_rows_seen is not None
        and len(seen) < last_rows_seen * MIN_SHARE_OF_LAST_WALK
    ):
        result.outcome = Outcome.INCOMPLETE
        sentry_sdk.capture_message(
            "A BTB walk had under half the rows of the last complete one",
            level="warning",
        )
        return
    result.complete = True
    result.outcome = Outcome.OK
    result.rows_seen = len(seen)
    result.hidden = _close_complete_walk(seen, now, dry_run=dry_run)


def _take(client, row, known, result, *, dry_run: bool) -> None:
    if known is None:
        is_new = True
    elif known == (row.valid_from, set(row.gtips)):
        return
    else:
        is_new = False
    if dry_run:
        if is_new:
            result.new += 1
        else:
            result.changed += 1
        return
    try:
        detail = client.fetch_detail(row)
    except OSError:
        # The row was listed, so the walk is whole; this one is tried again.
        logger.warning("BTB detail could not be read")
        result.failed_details += 1
        return
    _write(row, detail, timezone.now())
    if is_new:
        result.new += 1
    else:
        result.changed += 1
