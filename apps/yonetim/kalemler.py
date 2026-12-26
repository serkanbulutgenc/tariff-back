"""The item fields in the panel: find items, read one, correct it (ADR 0005).

apps.yonetim.middleware decides who reaches these. An item is named by its year
and Kod or Bölüm No: a tree import gives the rows new database ids.
"""

import re
from datetime import datetime  # noqa: TC003 -- ninja reads it at runtime
from http import HTTPStatus
from typing import Annotated
from typing import Literal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.db.models import Func
from django.db.models import TextField
from django.db.models import Value
from django.db.models.functions import Lower
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from ninja import Path
from ninja import Query
from ninja import Router
from ninja import Schema
from pydantic import AfterValidator
from pydantic import StringConstraints

from apps.me.auth import XSessionToken
from apps.tariff import items
from apps.tariff.models import Edition
from apps.tariff.models import Level
from apps.tariff.models import Node
from apps.tariff.models import Unit
from apps.tariff.queries import ancestors_of
from apps.tariff.queries import children_of
from apps.tariff.queries import decimal_text
from apps.tariff.schemas import Ancestor
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

PAGE_SIZE = 50
MAX_PAGE = 100_000
MAX_SECTION_NO = 99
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

    description: bool
    unit: bool
    legal_limit: bool


class ItemOut(ItemSummary):
    edition: int
    editable: bool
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


class ItemIn(Schema):
    """Send only what changes. Null (or empty text) clears a field."""

    description: Description | None = None
    unit: Unit | None = None
    legal_limit: Limit | None = None


def _edition(year: int, *, lock: bool = False) -> Edition:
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


def _detail(edition: Edition, node: Node) -> dict:
    editor = None
    if node.edited_by_id:
        users = get_user_model().objects.filter(pk=node.edited_by_id)
        editor = users.values_list("email", flat=True).first()
    return {
        **_summary(node),
        "edition": edition.year,
        "editable": items.is_writable(edition),
        "ancestors": ancestors_of(node),
        "description": node.description_detail or None,
        "by_hand": {
            name: getattr(node, marker) for name, marker in items.MARKERS.items()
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
    found = _edition(edition)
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
    edition = _edition(year)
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
    edition = _edition(year)
    return _detail(edition, _node(edition, **lookup))


@transaction.atomic
def _update(request: HttpRequest, year: int, body: ItemIn, **lookup) -> dict:
    # Locked, as every writer of these fields does.
    edition = _edition(year, lock=True)
    if not items.is_writable(edition):
        raise ApiError(
            HTTPStatus.CONFLICT,
            "edition_read_only",
            "Yayınlanmış ve Geçerli olmayan Cetvel Sürümü salt okunurdur.",
        )
    node = _node(edition, **lookup)
    sent = body.dict(exclude_unset=True)
    if node.level != Level.GTIP and any(name in sent for name in items.GTIP_ONLY):
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "field_not_for_level",
            "Ölçü Birimi ve Kanuni Vergi Haddi yalnızca GTİP'te olur.",
        )
    values = {}
    if "description" in sent:
        values["description"] = sent["description"] or ""
    if "unit" in sent:
        values["unit"] = str(sent["unit"] or "")
    if "legal_limit" in sent:
        values["legal_limit"] = items.parse_limit(sent["legal_limit"] or "")
    if items.edit(node, values, request.auth.pk):
        items.mark_changed(edition)
    return _detail(edition, node)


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
