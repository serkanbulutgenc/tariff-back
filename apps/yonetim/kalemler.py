"""Items in the panel: find them, read one, correct it (ADR 0005 and 0006).

apps.yonetim.middleware decides who reaches these. An item is named by its year
and Kod or Bölüm No: a tree import gives the rows new database ids.
"""

import re
from datetime import datetime  # noqa: TC003 -- ninja reads it at runtime
from http import HTTPStatus
from typing import Annotated
from typing import Literal
from typing import NoReturn

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.db.models import Func
from django.db.models import TextField
from django.db.models import Value
from django.db.models.functions import Lower
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from django.utils import timezone
from ninja import Field
from ninja import Path
from ninja import Query
from ninja import Router
from ninja import Schema
from pydantic import AfterValidator
from pydantic import StringConstraints

from apps.me.auth import XSessionToken
from apps.me.records import refresh_names
from apps.tariff import items
from apps.tariff.models import GENERAL_GROUP
from apps.tariff.models import Correction
from apps.tariff.models import Edition
from apps.tariff.models import Level
from apps.tariff.models import Node
from apps.tariff.models import Rate
from apps.tariff.models import RateEdit
from apps.tariff.models import Unit
from apps.tariff.queries import ancestors_of
from apps.tariff.queries import children_of
from apps.tariff.queries import decimal_text
from apps.tariff.rate_edits import rate_text
from apps.tariff.rate_edits import value_of
from apps.tariff.rates_importer import parse_percent
from apps.tariff.schemas import Ancestor
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .publish import require_code
from .tasks import queue_search_rebuild

PAGE_SIZE = 50
MAX_PAGE = 100_000
MAX_SECTION_NO = 99
HISTORY_PAGE_SIZE = 20
MAX_NAME = 5000
MAX_RAW = 2000
MAX_RATES = 100
# As in the public search: digits, with the dots people write.
CODE_QUERY = re.compile(r"[0-9\s.\-]+")
# "I", "İ", "ı" and "i" are one, and "cay" finds "çay".
FOLD_FROM = "İIıÇçĞğÖöŞşÜüÂâÎîÛû"
FOLD_TO = "iiiccggoossuuaaiiuu"

router = Router(auth=XSessionToken(), tags=["yonetim"])

ItemLevel = Literal["section", "chapter", "heading", "subheading", "gtip"]
_YEAR = Path(..., ge=2000, le=2200)
_NO = Path(..., ge=1, le=MAX_SECTION_NO)
_CODE = Path(..., pattern=r"^[0-9]{1,12}$")
_ERRORS = {
    HTTPStatus.NOT_FOUND: ErrorOut,
    HTTPStatus.CONFLICT: ErrorOut,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    HTTPStatus.TOO_MANY_REQUESTS: ErrorOut,
}


class ItemSummary(Schema):
    """A Bölüm has ``section_no``; every other item has ``code``."""

    level: ItemLevel
    code: str | None
    section_no: int | None
    name: str
    is_leaf: bool
    has_description: bool
    # Null on anything but a GTİP, and while not filled in.
    unit: Unit | None
    legal_limit: str | None
    edited_at: datetime | None


class TreeRow(Schema):
    """A Bölüm has ``section_no``, a Kodlu Düğüm ``code``; neither does a grouping.

    A ``grouping`` row nests the rows under it; the others nest nothing.
    """

    level: ItemLevel | None
    code: str | None
    section_no: int | None
    name: str
    is_leaf: bool
    children: list[TreeRow]


TreeRow.model_rebuild()


class ItemTree(Schema):
    edition: int
    # A Taslak Sürüm or the Geçerli Sürüm.
    editable: bool
    rows: list[TreeRow]


class ItemPage(Schema):
    edition: int
    # A Taslak Sürüm or the Geçerli Sürüm.
    editable: bool
    count: int
    page: int
    page_size: int
    results: list[ItemSummary]


class ByHand(Schema):
    """Which fields were edited by hand: an import does not replace them."""

    name: bool
    description: bool
    unit: bool
    legal_limit: bool


class RateRow(Schema):
    """One Menşe Grubu's rate of a GTİP. ``calculable`` is null where none is."""

    group: str
    group_name: str
    calculable: bool | None
    rate: str | None
    # The text of a rate that is not calculable.
    raw: str | None
    emy_rate: str | None
    by_hand: bool


class ItemOut(ItemSummary):
    edition: int
    editable: bool
    # A new name or rate then needs an authenticator code.
    is_current: bool
    # Every Menşe Grubu of the edition, on a GTİP; null on the rest.
    rates: list[RateRow] | None
    ancestors: list[Ancestor]
    # Markdown.
    description: str | None
    by_hand: ByHand
    # The e-mail of the Yönetici; null if never edited or the Hesap is gone.
    edited_by: str | None


def _limit(value: str) -> str:
    if value and items.parse_limit(value) is None:
        message = "0-999.999 arasında, ondalık nokta ile bir sayı girin."
        raise ValueError(message)
    return value


Description = Annotated[
    str,
    StringConstraints(max_length=items.MAX_DESCRIPTION),
    AfterValidator(items.clean_description),
]
Limit = Annotated[str, StringConstraints(strip_whitespace=True), AfterValidator(_limit)]


class CorrectionOut(Schema):
    field: Literal["name", "description", "unit", "legal_limit", "rate"]
    # The Menşe Grubu of a rate.
    group: str | None
    # Empty where there was, or is, nothing.
    old: str
    new: str
    at: datetime
    # The e-mail of the Yönetici; null if the Hesap is gone.
    by: str | None


class CorrectionPage(Schema):
    count: int
    page: int
    page_size: int
    results: list[CorrectionOut]


def _name(value: str) -> str:
    value = value.replace("\x00", "").strip()
    if not value:
        message = "Eşya adı boş olamaz."
        raise ValueError(message)
    return value


def _percentage(value: str) -> str:
    if value and parse_percent(value) is None:
        message = "0-100 arasında, ondalık nokta ile en çok 3 ondalıklı sayı girin."
        raise ValueError(message)
    return value


Name = Annotated[str, StringConstraints(max_length=MAX_NAME), AfterValidator(_name)]
Percent = Annotated[
    str,
    StringConstraints(strip_whitespace=True),
    AfterValidator(_percentage),
]
Raw = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_RAW)]


class RateIn(Schema):
    """A percentage, or a text (not calculable), each with an optional EMY.

    Neither removes the group's rate.
    """

    group: str
    rate: Percent = ""
    raw: Raw = ""
    emy_rate: Percent = ""


class ItemIn(Schema):
    """Send only what changes. Null (or empty text) clears a field."""

    name: Name | None = None
    # Only the groups that change.
    rates: list[RateIn] = Field([], max_length=MAX_RATES)
    # Of the authenticator app; needed for a name or rate of the Geçerli Sürüm.
    totp: str = Field("", max_length=20)
    description: Description | None = None
    unit: Unit | None = None
    legal_limit: Limit | None = None


def find_edition(year: int, *, lock: bool = False) -> Edition:
    rows = Edition.objects.select_for_update() if lock else Edition.objects.all()
    edition = rows.filter(year=year).first()
    if edition is None:
        raise ApiError(
            HTTPStatus.NOT_FOUND,
            "edition_not_found",
            "Cetvel Sürümü bulunamadı.",
        )
    return edition


def _node(edition: Edition, **lookup) -> Node:
    node = edition.nodes.filter(**lookup).first()
    if node is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Kalem bulunamadı.")
    return node


def _summary(node: Node) -> dict:
    return {
        "level": node.level,
        "code": node.code or None,
        "section_no": node.section_no,
        "name": node.name,
        "is_leaf": node.leaf,
        "has_description": bool(node.description_detail),
        "unit": node.unit or None,
        "legal_limit": decimal_text(node.legal_limit),
        "edited_at": node.edited_at,
    }


def _rate_rows(edition: Edition, node: Node) -> list[dict]:
    rates = {rate.group_id: rate for rate in node.rates.all()}
    by_hand = set(
        edition.rate_edits.filter(code=node.code).values_list("group_code", flat=True),
    )
    rows = []
    for group in edition.origin_groups.order_by("order", "code"):
        rate = rates.get(group.pk)
        calculable = rate.calculable if rate else None
        rows.append(
            {
                "group": group.code,
                "group_name": group.name,
                "calculable": calculable,
                "rate": decimal_text(rate.rate) if rate else None,
                "raw": rate.raw if calculable is False else None,
                "emy_rate": decimal_text(rate.emy_rate) if rate else None,
                "by_hand": group.code in by_hand,
            },
        )
    return rows


def emails_of(ids) -> dict:
    users = get_user_model().objects.filter(pk__in=ids)
    return dict(users.values_list("pk", "email"))


def _detail(edition: Edition, node: Node) -> dict:
    editor = None
    if node.edited_by_id:
        editor = emails_of([node.edited_by_id]).get(node.edited_by_id)
    return {
        **_summary(node),
        "edition": edition.year,
        "editable": items.is_writable(edition),
        "is_current": edition.is_current,
        "rates": _rate_rows(edition, node) if node.level == Level.GTIP else None,
        "ancestors": ancestors_of(node),
        "description": node.description_detail or None,
        "by_hand": {
            "name": node.name_by_hand,
            **{name: getattr(node, m) for name, m in items.MARKERS.items()},
        },
        "edited_by": editor,
    }


def _fold(text: str) -> str:
    return text.translate(str.maketrans(FOLD_FROM, FOLD_TO)).lower()


def _matching(rows, q: str):
    """By Kod prefix, or by every word being in the name."""
    if CODE_QUERY.fullmatch(q):
        digits = re.sub(r"[^0-9]", "", q)
        return rows.filter(code__startswith=digits) if digits else rows.none()
    folded = Func(
        F("name"),
        Value(FOLD_FROM),
        Value(FOLD_TO),
        function="translate",
        output_field=TextField(),
    )
    rows = rows.annotate(folded=Lower(folded))
    for word in _fold(q).split():
        rows = rows.filter(folded__contains=word)
    return rows


def _codes_under(parent: Node) -> list[str]:
    """The coded nodes directly under ``parent``, through grouping rows."""
    codes: list[str] = []
    waiting = children_of(parent)
    while waiting:
        row = waiting.pop()
        if row["kind"] == "grouping":
            waiting += row["children"]
        else:
            codes.append(row["code"])
    return codes


@router.get(
    "",
    response={HTTPStatus.OK: ItemPage, **_ERRORS},
    operation_id="list_tariff_items",
)
def list_items(  # noqa: PLR0913, PLR0917
    request: HttpRequest,
    edition: int = Query(..., ge=2000, le=2200),
    q: str = Query("", max_length=200),
    empty: Literal["description", "unit", "legal_limit"] | None = Query(None),
    level: ItemLevel | None = Query(None),  # noqa: B008
    parent_section: int | None = Query(None, ge=1, le=MAX_SECTION_NO),
    parent_code: str | None = Query(None, pattern=r"^[0-9]{1,12}$"),
    page: int = Query(1, ge=1, le=MAX_PAGE),
):
    """Bölümler and coded nodes in tree order; the filters combine.

    ``parent_section`` or ``parent_code`` gives what is directly under it, and
    ``level=section`` the top. ``empty`` lists the items the field applies to that
    have no value: unit and limit, GTİPs only.
    """
    found = find_edition(edition)
    rows = found.nodes.exclude(level=Level.GROUPING)
    if parent_section is not None:
        rows = rows.filter(
            code__in=_codes_under(_node(found, section_no=parent_section)),
        )
    if parent_code is not None:
        rows = rows.filter(code__in=_codes_under(_node(found, code=parent_code)))
    if level:
        rows = rows.filter(level=level)
    if empty == "description":
        rows = rows.filter(description_detail="")
    elif empty == "unit":
        rows = rows.filter(level=Level.GTIP, unit="")
    elif empty == "legal_limit":
        rows = rows.filter(level=Level.GTIP, legal_limit__isnull=True)
    if q.strip():
        rows = _matching(rows, q.strip())
    start = (page - 1) * PAGE_SIZE
    return {
        "edition": found.year,
        "editable": items.is_writable(found),
        "count": rows.count(),
        "page": page,
        "page_size": PAGE_SIZE,
        "results": [
            _summary(node) for node in rows.order_by("path")[start : start + PAGE_SIZE]
        ],
    }


def _tree_row(row: dict) -> dict:
    return {
        **row,
        "section_no": None,
        "children": [_tree_row(child) for child in row["children"]],
    }


def _section_row(node: Node) -> dict:
    return {
        "level": node.level,
        "code": None,
        "section_no": node.section_no,
        "name": node.name,
        "is_leaf": node.leaf,
        "children": [],
    }


@router.get(
    "{year}/agac/",
    response={HTTPStatus.OK: ItemTree, **_ERRORS},
    operation_id="get_tariff_item_tree",
)
def get_item_tree(
    request: HttpRequest,
    year: int = _YEAR,
    parent_section: int | None = Query(None, ge=1, le=MAX_SECTION_NO),
    parent_code: str | None = Query(None, pattern=r"^[0-9]{1,12}$"),
):
    """One branch of the Tarife Ağacı: what is directly under the parent.

    Without a parent, the Bölümler. Grouping rows stay, with their rows nested,
    and nothing is paged. ``parent_code`` wins over ``parent_section``.
    """
    edition = find_edition(year)
    if parent_code is not None:
        parent = _node(edition, code=parent_code)
    elif parent_section is not None:
        parent = _node(edition, section_no=parent_section)
    else:
        parent = None
    if parent is None:
        sections = edition.nodes.filter(level=Level.SECTION).order_by("path")
        rows = [_section_row(node) for node in sections]
    else:
        rows = [_tree_row(row) for row in children_of(parent)]
    return {
        "edition": edition.year,
        "editable": items.is_writable(edition),
        "rows": rows,
    }


def _read(year: int, **lookup) -> dict:
    edition = find_edition(year)
    return _detail(edition, _node(edition, **lookup))


def _reject(code: str, message: str) -> NoReturn:
    raise ApiError(HTTPStatus.UNPROCESSABLE_ENTITY, code, message)


def _new_value(entry: RateIn):
    """What ``entry`` asks for, as ``value_of`` gives it; None to remove."""
    if entry.rate and entry.raw:
        message = "Oran ve metinden yalnızca biri yazılabilir."
        _reject("rate_and_text", f"{entry.group}: {message}")
    if not entry.rate and not entry.raw:
        if entry.emy_rate:
            message = "EMY tek başına yazılamaz; oran ya da metin girin."
            _reject("emy_without_rate", f"{entry.group}: {message}")
        if entry.group == GENERAL_GROUP:
            message = f"{GENERAL_GROUP} oranı değiştirilebilir ama kaldırılamaz."
            _reject("general_rate_required", message)
        return None
    return (
        bool(entry.rate),
        parse_percent(entry.rate),
        entry.raw,
        parse_percent(entry.emy_rate),
    )


def _rate_changes(edition: Edition, node: Node, entries: list[RateIn]) -> list:
    """``(group, old, new)`` of each rate that differs; checks every entry."""
    if not entries:
        return []
    if node.level != Level.GTIP:
        message = "Oran yalnızca GTİP'te olur."
        _reject("field_not_for_level", message)
    groups = {group.code: group for group in edition.origin_groups.all()}
    current = {rate.group_id: rate for rate in node.rates.all()}
    seen = set()
    changes = []
    for entry in entries:
        if entry.group not in groups:
            message = f"Bilinmeyen Menşe Grubu: {entry.group[:20]!r}."
            _reject("unknown_group", message)
        if entry.group in seen:
            message = f"Menşe Grubu iki kez yazılmış: {entry.group}."
            _reject("duplicate_group", message)
        seen.add(entry.group)
        group = groups[entry.group]
        found = current.get(group.pk)
        old = value_of(found) if found else None
        new = _new_value(entry)
        if old != new:
            changes.append((group, old, new))
    return changes


def _write_rates(edition: Edition, node: Node, changes: list, actor_id: int) -> None:
    records = []
    for group, old, new in changes:
        calculable, rate, raw, emy_rate = new or (False, None, "", None)
        values = {
            "calculable": calculable,
            "rate": rate,
            "raw": raw,
            "emy_rate": emy_rate,
        }
        RateEdit.objects.update_or_create(
            edition=edition,
            code=node.code,
            group_code=group.code,
            defaults={**values, "removed": new is None},
        )
        if new is None:
            Rate.objects.filter(node=node, group=group).delete()
        else:
            Rate.objects.update_or_create(node=node, group=group, defaults=values)
        records.append(
            items.record(
                edition,
                node,
                "rate",
                rate_text(old),
                rate_text(new),
                actor_id,
                group.code,
            ),
        )
    Correction.objects.bulk_create(records)


def _values(node: Node, sent: dict) -> dict:
    """The item fields and the name sent, as the database holds them."""
    if node.level != Level.GTIP and any(name in sent for name in items.GTIP_ONLY):
        _reject(
            "field_not_for_level",
            "Ölçü Birimi ve Kanuni Vergi Haddi yalnızca GTİP'te olur.",
        )
    values = {}
    if "name" in sent:
        if sent["name"] is None:
            _reject("name_required", "Eşya adı boş olamaz.")
        # Stray space around a stored name is not a change.
        if sent["name"] != node.name.strip():
            if node.level == Level.GROUPING:
                _reject("field_not_for_level", "Bu satır düzeltilemez.")
            values["name"] = sent["name"]
    if "description" in sent:
        values["description"] = sent["description"] or ""
    if "unit" in sent:
        values["unit"] = str(sent["unit"] or "")
    if "legal_limit" in sent:
        values["legal_limit"] = items.parse_limit(sent["legal_limit"] or "")
    return values


@transaction.atomic
def _update(request: HttpRequest, year: int, body: ItemIn, **lookup) -> dict:
    # Locked, as every writer of these fields does.
    edition = find_edition(year, lock=True)
    if not items.is_writable(edition):
        raise ApiError(
            HTTPStatus.CONFLICT,
            "edition_read_only",
            "Yayınlanmış ve Geçerli olmayan Cetvel Sürümü salt okunurdur.",
        )
    node = _node(edition, **lookup)
    sent = body.dict(exclude_unset=True)
    values = _values(node, sent)
    rates = _rate_changes(edition, node, body.rates)
    renamed = "name" in values
    if edition.is_current and (renamed or rates):
        if not body.totp.strip():
            _reject(
                "code_required",
                "Geçerli Sürüm'de ad ya da oran değiştirmek için doğrulayıcı "
                "uygulamanın kodunu girin.",
            )
        # Last of the checks: it spends the code.
        require_code(request.auth, body.totp)
    edited = items.edit(edition, node, values, request.auth.pk)
    if rates:
        _write_rates(edition, node, rates, request.auth.pk)
        node.edited_at = timezone.now()
        node.edited_by_id = request.auth.pk
        node.save(update_fields=["edited_at", "edited_by_id"])
    if edited or rates:
        items.mark_changed(edition)
    if renamed and edition.is_current:
        if node.code:
            refresh_names(edition, node.code)
        queue_search_rebuild()
    return _detail(edition, node)


def _history(year: int, page: int, **lookup) -> dict:
    edition = find_edition(year)
    node = _node(edition, **lookup)
    rows = edition.corrections.filter(code=node.code, section_no=node.section_no)
    start = (page - 1) * HISTORY_PAGE_SIZE
    found = list(rows[start : start + HISTORY_PAGE_SIZE])
    emails = emails_of({row.actor_id for row in found})
    return {
        "count": rows.count(),
        "page": page,
        "page_size": HISTORY_PAGE_SIZE,
        "results": [
            {
                "field": row.field,
                "group": row.group_code or None,
                "old": row.old,
                "new": row.new,
                "at": row.created_at,
                "by": emails.get(row.actor_id),
            }
            for row in found
        ],
    }


@router.get(
    "{year}/bolum/{no}/gecmis/",
    response={HTTPStatus.OK: CorrectionPage, **_ERRORS},
    operation_id="list_tariff_section_history",
)
def section_history(
    request: HttpRequest,
    year: int = _YEAR,
    no: int = _NO,
    page: int = Query(1, ge=1, le=MAX_PAGE),
):
    """The Düzeltme Kaydı of a Bölüm, newest first."""
    return _history(year, page, section_no=no)


@router.get(
    "{year}/kod/{code}/gecmis/",
    response={HTTPStatus.OK: CorrectionPage, **_ERRORS},
    operation_id="list_tariff_code_history",
)
def code_history(
    request: HttpRequest,
    year: int = _YEAR,
    code: str = _CODE,
    page: int = Query(1, ge=1, le=MAX_PAGE),
):
    """The Düzeltme Kaydı of a Kodlu Düğüm, newest first."""
    return _history(year, page, code=code)


@router.get(
    "{year}/bolum/{no}/",
    response={HTTPStatus.OK: ItemOut, **_ERRORS},
    operation_id="get_tariff_section_item",
)
def get_section_item(request: HttpRequest, year: int = _YEAR, no: int = _NO):
    return _read(year, section_no=no)


@router.patch(
    "{year}/bolum/{no}/",
    response={HTTPStatus.OK: ItemOut, **_ERRORS},
    operation_id="update_tariff_section_item",
)
def update_section_item(
    request: HttpRequest,
    body: ItemIn,
    year: int = _YEAR,
    no: int = _NO,
):
    return _update(request, year, body, section_no=no)


@router.get(
    "{year}/kod/{code}/",
    response={HTTPStatus.OK: ItemOut, **_ERRORS},
    operation_id="get_tariff_code_item",
)
def get_code_item(request: HttpRequest, year: int = _YEAR, code: str = _CODE):
    return _read(year, code=code)


@router.patch(
    "{year}/kod/{code}/",
    response={HTTPStatus.OK: ItemOut, **_ERRORS},
    operation_id="update_tariff_code_item",
)
def update_code_item(
    request: HttpRequest,
    body: ItemIn,
    year: int = _YEAR,
    code: str = _CODE,
):
    return _update(request, year, body, code=code)
