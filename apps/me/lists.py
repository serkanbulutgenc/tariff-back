"""Listeler: a Üye's named, hand-ordered collections of Kods."""

from http import HTTPStatus
from uuid import UUID

from django.db.models import Count
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from ninja import Query
from ninja import Router
from ninja import Status

from apps.tariff.api import current_edition
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .auth import XSessionToken
from .models import CodeList
from .models import ListEntry
from .records import MAX_PAGE
from .records import PAGE_SIZE
from .records import coded_node
from .records import limit_reached
from .records import lock_member
from .records import missing_count
from .records import page_of
from .records import records_of
from .schemas import EntryChange
from .schemas import EntryIn
from .schemas import Record
from .schemas import RecordPage
from .schemas import SavedList
from .schemas import SavedListIn
from .schemas import SavedListPage

LIST_LIMIT = 20
ENTRY_LIMIT = 200
# Name the collections in limit_reached.
LISTS = "lists"
ENTRIES = "list_entries"

router = Router(auth=XSessionToken(), tags=["me"])

_ERRORS = {
    HTTPStatus.UNAUTHORIZED: ErrorOut,
    HTTPStatus.NOT_FOUND: ErrorOut,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
}


def own_list(member, list_id: str) -> CodeList:
    """Another Üye's list is as absent as one that never was."""
    try:
        public_id = UUID(list_id)
    except ValueError:
        public_id = None
    found = None
    if public_id:
        found = CodeList.objects.filter(member=member, public_id=public_id).first()
    if found is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "list_not_found", "Liste bulunamadı.")
    return found


def locked_list(member, list_id: str) -> CodeList:
    """For a write: one at a time per Üye, so limits and positions hold."""
    lock_member(member)
    return own_list(member, list_id)


def shown(code_list: CodeList, entry_count: int) -> dict:
    return {
        "id": code_list.public_id,
        "name": code_list.name,
        "created_at": code_list.created_at,
        "entry_count": entry_count,
    }


def renumber(entries: list[ListEntry]) -> None:
    for position, entry in enumerate(entries):
        entry.position = position
    ListEntry.objects.bulk_update(entries, ["position"])


@router.get(
    "lists/",
    response={
        HTTPStatus.OK: SavedListPage,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="list_lists",
)
def list_lists(request: HttpRequest, page: int = Query(1, ge=1, le=MAX_PAGE)):
    """Newest first."""
    edition = current_edition()
    lists = CodeList.objects.filter(member=request.auth)
    start = (page - 1) * PAGE_SIZE
    # Meta.ordering does not survive the grouping.
    counted = lists.annotate(entry_count=Count("entries")).order_by(
        "-created_at",
        "-id",
    )
    entries = ListEntry.objects.filter(code_list__member=request.auth)
    return {
        "edition": edition.year,
        "count": lists.count(),
        "page": page,
        "page_size": PAGE_SIZE,
        "missing_count": missing_count(edition, entries),
        "results": [
            shown(row, row.entry_count) for row in counted[start : start + PAGE_SIZE]
        ],
    }


@router.post(
    "lists/",
    response={
        HTTPStatus.CREATED: SavedList,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    },
    operation_id="create_list",
)
def create_list(request: HttpRequest, payload: SavedListIn):
    lock_member(request.auth)
    if CodeList.objects.filter(member=request.auth).count() >= LIST_LIMIT:
        message = f"En çok {LIST_LIMIT} Liste oluşturabilirsiniz."
        raise limit_reached(LISTS, LIST_LIMIT, message)
    code_list = CodeList.objects.create(member=request.auth, name=payload.name)
    return Status(HTTPStatus.CREATED, shown(code_list, 0))


@router.patch(
    "lists/{list_id}/",
    response={HTTPStatus.OK: SavedList, **_ERRORS},
    operation_id="rename_list",
)
def rename_list(request: HttpRequest, list_id: str, payload: SavedListIn):
    code_list = locked_list(request.auth, list_id)
    code_list.name = payload.name
    code_list.save(update_fields=["name"])
    return shown(code_list, code_list.entries.count())


@router.delete(
    "lists/{list_id}/",
    response={
        HTTPStatus.NO_CONTENT: None,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.NOT_FOUND: ErrorOut,
    },
    operation_id="delete_list",
)
def delete_list(request: HttpRequest, list_id: str):
    locked_list(request.auth, list_id).delete()
    return Status(HTTPStatus.NO_CONTENT, None)


@router.get(
    "lists/{list_id}/entries/",
    response={
        HTTPStatus.OK: RecordPage,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
        **_ERRORS,
    },
    operation_id="list_list_entries",
    exclude_unset=True,
)
def list_entries(
    request: HttpRequest,
    list_id: str,
    page: int = Query(1, ge=1, le=MAX_PAGE),
):
    """In the list's order: the first of page 2 is at position 20."""
    code_list = own_list(request.auth, list_id)
    edition = current_edition()
    entries = code_list.entries.all()
    body = page_of(edition, entries, page)
    body["missing_count"] = missing_count(edition, entries)
    return body


@router.put(
    "lists/{list_id}/entries/{code}/",
    response={
        HTTPStatus.OK: Record,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
        **_ERRORS,
    },
    operation_id="add_list_entry",
    exclude_unset=True,
)
def add_entry(
    request: HttpRequest,
    list_id: str,
    code: str,
    payload: EntryIn | None = None,
):
    """At the end. A Kod already there keeps its place; a ``note`` replaces its."""
    code_list = locked_list(request.auth, list_id)
    edition = current_edition()
    entry = code_list.entries.filter(code=code).first()
    if entry is None:
        node = coded_node(edition, code)
        count = code_list.entries.count()
        if count >= ENTRY_LIMIT:
            message = f"Bir Listeye en çok {ENTRY_LIMIT} kalem ekleyebilirsiniz."
            raise limit_reached(ENTRIES, ENTRY_LIMIT, message)
        entry = ListEntry(
            code_list=code_list,
            code=node.code,
            name=node.name,
            position=count,
        )
    if payload and payload.note is not None:
        entry.note = payload.note
    entry.save()
    (record,) = records_of(edition, [entry])
    return record


@router.patch(
    "lists/{list_id}/entries/{code}/",
    response={
        HTTPStatus.OK: Record,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
        **_ERRORS,
    },
    operation_id="change_list_entry",
    exclude_unset=True,
)
def change_entry(
    request: HttpRequest,
    list_id: str,
    code: str,
    payload: EntryChange,
):
    code_list = locked_list(request.auth, list_id)
    edition = current_edition()
    entries = list(code_list.entries.all())
    entry = next((e for e in entries if e.code == code), None)
    if entry is None:
        message = "Bu kod Listede yok."
        raise ApiError(HTTPStatus.NOT_FOUND, "not_found", message)
    if "note" in payload.model_fields_set:
        entry.note = payload.note or ""
        entry.save(update_fields=["note"])
    if payload.position is not None:
        entries.remove(entry)
        # insert() takes no number past the platform's largest.
        entries.insert(min(payload.position, len(entries)), entry)
        renumber(entries)
    (record,) = records_of(edition, [entry])
    return record


@router.delete(
    "lists/{list_id}/entries/{code}/",
    response={
        HTTPStatus.NO_CONTENT: None,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.NOT_FOUND: ErrorOut,
    },
    operation_id="remove_list_entry",
)
def remove_entry(request: HttpRequest, list_id: str, code: str):
    """Also for a Kod no edition has any more. Removing twice is fine."""
    code_list = locked_list(request.auth, list_id)
    deleted, _ = code_list.entries.filter(code=code).delete()
    if deleted:
        renumber(list(code_list.entries.all()))
    return Status(HTTPStatus.NO_CONTENT, None)
