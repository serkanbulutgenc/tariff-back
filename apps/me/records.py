"""What every kind of saved Kod shares: records, pages, limits, snapshots."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Subquery

from apps.tariff.models import Node
from config.errors import ApiError

from .models import SavedCode

if TYPE_CHECKING:
    from collections.abc import Iterable

    from django.db.models import QuerySet

    from apps.tariff.models import Edition

PAGE_SIZE = 20
# Far more pages than any collection has; keeps the offset in the database's range.
MAX_PAGE = 100_000


def coded_node(edition: Edition, code: str) -> Node:
    """The node that may be saved under ``code``; a Bölüm has no Kod."""
    node = edition.nodes.filter(code=code).first() if code.isdigit() else None
    if node is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Kod bulunamadı.")
    return node


def coded_nodes(nodes: QuerySet) -> QuerySet:
    """Only rows with a Kod: a blank one is every Bölüm's and Gruplama Satırı's."""
    return nodes.exclude(code="")


def records_of(edition: Edition, rows: Iterable[SavedCode]) -> list[dict]:
    """Each row as the API shows it, against the current edition. Writes nothing."""
    rows = list(rows)
    found = coded_nodes(edition.nodes).filter(code__in=[r.code for r in rows])
    nodes = {n.code: n for n in found}
    records = []
    for row in rows:
        node = nodes.get(row.code)
        record = {
            "code": row.code,
            "saved_at": row.saved_at,
            "name": node.name if node else row.name,
            "found": node is not None,
        }
        if node:
            record["level"] = node.level
        if note := getattr(row, "note", ""):
            record["note"] = note
        records.append(record)
    return records


def missing_count(edition: Edition, rows: QuerySet) -> int:
    """How many of the whole collection the current edition no longer has."""
    nodes = coded_nodes(edition.nodes).filter(code=OuterRef("code"))
    return rows.exclude(Exists(nodes)).count()


def page_of(edition: Edition, rows: QuerySet, page: int) -> dict:
    start = (page - 1) * PAGE_SIZE
    return {
        "edition": edition.year,
        "count": rows.count(),
        "page": page,
        "page_size": PAGE_SIZE,
        "results": records_of(edition, rows[start : start + PAGE_SIZE]),
    }


def lock_member(user) -> None:
    """Until the request ends, so that concurrent adds cannot pass a limit."""
    get_user_model().objects.select_for_update().get(pk=user.pk)


def limit_reached(kind: str, limit: int, message: str) -> ApiError:
    return ApiError(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "limit_reached",
        message,
        [{"kind": kind, "limit": limit}],
    )


def refresh_names(edition: Edition, code: str = "") -> None:
    """Take over the edition's names for the Kods it still has, or for ``code``."""
    nodes = coded_nodes(Node.objects.filter(edition=edition))
    if code:
        nodes = nodes.filter(code=code)
    nodes = nodes.filter(code=OuterRef("code"))
    for model in apps.get_models():
        if issubclass(model, SavedCode):
            model.objects.filter(Exists(nodes)).update(
                name=Subquery(nodes.values("name")[:1]),
            )
