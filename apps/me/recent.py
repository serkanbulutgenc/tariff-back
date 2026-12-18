"""Son Ziyaretler of a Üye, under /api/v1/me/recent/."""

from datetime import timedelta
from http import HTTPStatus
from typing import Annotated

from django.http import HttpRequest  # noqa: TC002  # ninja reads annotations
from django.utils import timezone
from ninja import Field
from ninja import Query
from ninja import Router
from ninja import Schema
from ninja import Status
from pydantic import field_validator

from apps.tariff.api import current_edition
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .models import RecentVisit
from .records import MAX_PAGE
from .records import lock_member
from .records import missing_count
from .records import page_of
from .schemas import RecordPage

# Only the newest are kept, so there is no limit_reached here.
RECENT_LIMIT = 50

# Authentication and the tag come from the router this one is mounted on.
router = Router()


class RecentIn(Schema):
    """Kods just opened, newest first."""

    codes: list[Annotated[str, Field(pattern=r"^[0-9]{1,12}$")]] = Field(
        ...,
        min_length=1,
        max_length=RECENT_LIMIT,
        json_schema_extra={"uniqueItems": True},
    )

    @field_validator("codes")
    @classmethod
    def no_repeats(cls, codes: list[str]) -> list[str]:
        if len(set(codes)) != len(codes):
            message = "codes must not repeat"
            raise ValueError(message)
        return codes


@router.get(
    "",
    response={
        HTTPStatus.OK: RecordPage,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="list_recent",
    exclude_unset=True,
)
def list_recent(request: HttpRequest, page: int = Query(1, ge=1, le=MAX_PAGE)):
    """Newest visit first. A page past the end is empty."""
    edition = current_edition()
    visits = RecentVisit.objects.filter(member=request.auth)
    body = page_of(edition, visits, page)
    body["missing_count"] = missing_count(edition, visits)
    return body


@router.post(
    "",
    response={
        HTTPStatus.NO_CONTENT: None,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.NOT_FOUND: ErrorOut,
        HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="record_recent",
)
def record_recent(request: HttpRequest, payload: RecentIn):
    """Move the Kods to the front, keeping the newest 50.

    One visit and the merge of a browser's list at login are the same request, so
    a Kod the current edition does not have is passed over; only a request with
    none that it has is ``node_not_found``.
    """
    edition = current_edition()
    nodes = {n.code: n for n in edition.nodes.filter(code__in=payload.codes)}
    known = [code for code in payload.codes if code in nodes]
    if not known:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Kod bulunamadı.")
    lock_member(request.auth)
    now = timezone.now()
    RecentVisit.objects.bulk_create(
        [
            RecentVisit(
                member=request.auth,
                code=code,
                name=nodes[code].name,
                # Keeps the order they came in.
                saved_at=now - timedelta(microseconds=age),
            )
            for age, code in enumerate(known)
        ],
        update_conflicts=True,
        unique_fields=["member", "code"],
        update_fields=["name", "saved_at"],
    )
    visits = RecentVisit.objects.filter(member=request.auth)
    visits.exclude(pk__in=visits[:RECENT_LIMIT].values("pk")).delete()
    return Status(HTTPStatus.NO_CONTENT, None)


@router.delete(
    "",
    response={HTTPStatus.NO_CONTENT: None, HTTPStatus.UNAUTHORIZED: ErrorOut},
    operation_id="clear_recent",
)
def clear_recent(request: HttpRequest):
    """Forget every Son Ziyaret. Clearing twice is fine."""
    RecentVisit.objects.filter(member=request.auth).delete()
    return Status(HTTPStatus.NO_CONTENT, None)
