"""Ülke membership in the panel: read a Menşe Grubu, correct it (ADR 0006 and 0007).

apps.yonetim.middleware decides who reaches these. A group is named by its year
and code; the code is a query parameter, since it may hold any character.
"""

from datetime import datetime  # noqa: TC003 -- ninja reads it at runtime
from http import HTTPStatus
from typing import Annotated
from typing import NoReturn

from django.db import transaction
from django.db.models import Count
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from ninja import Field
from ninja import Path
from ninja import Query
from ninja import Router
from ninja import Schema
from pydantic import AfterValidator
from pydantic import StringConstraints

from apps.me.auth import XSessionToken
from apps.tariff import items
from apps.tariff.member_edits import member_text
from apps.tariff.models import GENERAL_GROUP
from apps.tariff.models import Correction
from apps.tariff.models import Country
from apps.tariff.models import Edition
from apps.tariff.models import Membership
from apps.tariff.models import MembershipEdit
from apps.tariff.models import OriginGroup
from apps.tariff.schemas import Country as CountryOut
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .kalemler import HISTORY_PAGE_SIZE
from .kalemler import MAX_PAGE
from .kalemler import emails_of
from .kalemler import find_edition
from .publish import require_code

MAX_NOTE = 2000
MAX_CHANGES = 500

router = Router(auth=XSessionToken(), tags=["yonetim"])

_YEAR = Path(..., ge=2000, le=2200)
_GROUP = Query(..., min_length=1, max_length=20)
_ERRORS = {
    HTTPStatus.NOT_FOUND: ErrorOut,
    HTTPStatus.CONFLICT: ErrorOut,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    HTTPStatus.TOO_MANY_REQUESTS: ErrorOut,
}


class GroupSummary(Schema):
    code: str
    name: str
    # How many Ülke it holds.
    members: int


class MembershipOverview(Schema):
    edition: int
    # A Taslak Sürüm or the Geçerli Sürüm.
    editable: bool
    # A change then needs an authenticator code.
    is_current: bool
    # Without DU, which has no member list.
    groups: list[GroupSummary]
    # Every Ülke there is, to add from.
    countries: list[CountryOut]


class MemberOut(Schema):
    country: str
    name: str
    note: str
    # Edited by hand: a load of members.csv does not replace it.
    by_hand: bool


class GroupMembers(Schema):
    edition: int
    editable: bool
    is_current: bool
    code: str
    name: str
    description: str
    members: list[MemberOut]


def _note(value: str) -> str:
    """One line, as members.csv is read."""
    return " ".join(value.replace("\x00", "").splitlines()).strip()


Note = Annotated[str, StringConstraints(max_length=MAX_NOTE), AfterValidator(_note)]


class MemberIn(Schema):
    """What one Ülke is to be: in the group with this note, or not in it."""

    country: str = Field(..., max_length=2)
    member: bool = True
    note: Note = ""


class MembersIn(Schema):
    """Send only the Ülke that change."""

    members: list[MemberIn] = Field(..., max_length=MAX_CHANGES)
    # Of the authenticator app; needed for the Geçerli Sürüm.
    totp: str = Field("", max_length=20)


class MemberCorrectionOut(Schema):
    country: str
    name: str
    # Empty where the Ülke was, or is, not in the group.
    old: str
    new: str
    at: datetime
    # The e-mail of the Yönetici; null if the Hesap is gone.
    by: str | None


class MemberCorrectionPage(Schema):
    count: int
    page: int
    page_size: int
    results: list[MemberCorrectionOut]


def _reject(code: str, message: str) -> NoReturn:
    raise ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, code, message)


def _group(edition: Edition, code: str) -> OriginGroup:
    if code == GENERAL_GROUP:
        _reject("general_group", f"'{GENERAL_GROUP}' grubunun üye listesi yoktur.")
    group = edition.origin_groups.filter(code=code).first()
    if group is None:
        raise ApiError(
            HTTPStatus.NOT_FOUND,
            "group_not_found",
            "Menşe Grubu bulunamadı.",
        )
    return group


def _names(codes) -> dict:
    rows = Country.objects.filter(code__in=codes)
    return dict(rows.values_list("code", "name"))


def _detail(edition: Edition, group: OriginGroup) -> dict:
    rows = edition.memberships.filter(group_code=group.code).order_by("country_id")
    rows = list(rows)
    edits = edition.membership_edits.filter(group_code=group.code)
    by_hand = set(edits.values_list("country_id", flat=True))
    names = _names([row.country_id for row in rows])
    return {
        "edition": edition.year,
        "editable": items.is_writable(edition),
        "is_current": edition.is_current,
        "code": group.code,
        "name": group.name,
        "description": group.description,
        "members": [
            {
                "country": row.country_id,
                "name": names[row.country_id],
                "note": row.note,
                "by_hand": row.country_id in by_hand,
            }
            for row in rows
        ],
    }


@router.get(
    "{year}/",
    response={HTTPStatus.OK: MembershipOverview, **_ERRORS},
    operation_id="get_tariff_membership",
)
def overview(request: HttpRequest, year: int = _YEAR):
    """The edition's Menşe Grubu that take members, and every Ülke."""
    edition = find_edition(year)
    counts = dict(
        edition.memberships.values_list("group_code").annotate(count=Count("pk")),
    )
    groups = edition.origin_groups.exclude(code=GENERAL_GROUP)
    return {
        "edition": edition.year,
        "editable": items.is_writable(edition),
        "is_current": edition.is_current,
        "groups": [
            {
                "code": group.code,
                "name": group.name,
                "members": counts.get(group.code, 0),
            }
            for group in groups.order_by("order", "code")
        ],
        "countries": list(Country.objects.order_by("code").values("code", "name")),
    }


@router.get(
    "{year}/grup/",
    response={HTTPStatus.OK: GroupMembers, **_ERRORS},
    operation_id="get_tariff_group_members",
)
def get_group(request: HttpRequest, year: int = _YEAR, group: str = _GROUP):
    edition = find_edition(year)
    return _detail(edition, _group(edition, group))


def _changes(edition: Edition, group: OriginGroup, entries: list[MemberIn]) -> list:
    """``(country, old, new)`` of each Ülke that differs; checks every entry."""
    sent = [entry.country for entry in entries]
    known = _names(sent)
    current = dict(
        edition.memberships.filter(group_code=group.code).values_list(
            "country_id",
            "note",
        ),
    )
    seen = set()
    changes = []
    for entry in entries:
        if entry.country not in known:
            _reject("unknown_country", f"Bilinmeyen Ülke kodu: {entry.country!r}.")
        if entry.country in seen:
            _reject("duplicate_country", f"Ülke iki kez yazılmış: {entry.country}.")
        seen.add(entry.country)
        old = current.get(entry.country)
        new = entry.note if entry.member else None
        if old != new:
            changes.append((entry.country, old, new))
    return changes


def _write(edition: Edition, group: OriginGroup, changes: list, actor_id: int) -> None:
    records = []
    for country, old, new in changes:
        key = {"edition": edition, "group_code": group.code, "country_id": country}
        note = new or ""
        MembershipEdit.objects.update_or_create(
            **key,
            defaults={"removed": new is None, "note": note},
        )
        if new is None:
            Membership.objects.filter(**key).delete()
        else:
            Membership.objects.update_or_create(**key, defaults={"note": note})
        records.append(
            Correction(
                edition=edition,
                field="member",
                group_code=group.code,
                country=country,
                old=member_text(old),
                new=member_text(new),
                actor_id=actor_id,
            ),
        )
    Correction.objects.bulk_create(records)


@router.patch(
    "{year}/grup/",
    response={HTTPStatus.OK: GroupMembers, **_ERRORS},
    operation_id="update_tariff_group_members",
)
@transaction.atomic
def update_group(
    request: HttpRequest,
    body: MembersIn,
    year: int = _YEAR,
    group: str = _GROUP,
):
    """Add and remove Ülke and set their notes, as Elle Düzeltme."""
    # Locked, as every load of the file does.
    edition = find_edition(year, lock=True)
    if not items.is_writable(edition):
        raise ApiError(
            HTTPStatus.CONFLICT,
            "edition_read_only",
            "Yayınlanmış ve Geçerli olmayan Cetvel Sürümü salt okunurdur.",
        )
    found = _group(edition, group)
    changes = _changes(edition, found, body.members)
    if changes:
        if edition.is_current:
            if not body.totp.strip():
                _reject(
                    "code_required",
                    "Geçerli Sürüm'de üyelik değiştirmek için doğrulayıcı "
                    "uygulamanın kodunu girin.",
                )
            # Last of the checks: it spends the code.
            require_code(request.auth, body.totp)
        _write(edition, found, changes, request.auth.pk)
        items.mark_changed(edition)
    return _detail(edition, found)


@router.get(
    "{year}/grup/gecmis/",
    response={HTTPStatus.OK: MemberCorrectionPage, **_ERRORS},
    operation_id="list_tariff_group_history",
)
def group_history(
    request: HttpRequest,
    year: int = _YEAR,
    group: str = _GROUP,
    page: int = Query(1, ge=1, le=MAX_PAGE),
):
    """The Düzeltme Kaydı of a group's membership, newest first."""
    edition = find_edition(year)
    found = _group(edition, group)
    rows = edition.corrections.filter(field="member", group_code=found.code)
    start = (page - 1) * HISTORY_PAGE_SIZE
    results = list(rows[start : start + HISTORY_PAGE_SIZE])
    emails = emails_of({row.actor_id for row in results})
    names = _names([row.country for row in results])
    return {
        "count": rows.count(),
        "page": page,
        "page_size": HISTORY_PAGE_SIZE,
        "results": [
            {
                "country": row.country,
                "name": names.get(row.country, row.country),
                "old": row.old,
                "new": row.new,
                "at": row.created_at,
                "by": emails.get(row.actor_id),
            }
            for row in results
        ],
    }
