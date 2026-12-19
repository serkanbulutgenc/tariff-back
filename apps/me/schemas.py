# ninja reads these annotations at runtime.
from datetime import datetime  # noqa: TC003
from typing import Annotated
from uuid import UUID  # noqa: TC003

from ninja import Field
from ninja import Schema
from pydantic import StringConstraints

from apps.tariff.schemas import CodedLevel  # noqa: TC001


class Record(Schema):
    """A saved Kod. If not ``found``, ``name`` is a snapshot and ``level`` is absent."""

    code: str
    saved_at: datetime
    # Only where the collection has notes.
    note: str | None = None
    name: str
    level: CodedLevel | None = None
    found: bool


class RecordPage(Schema):
    """One page of a collection; ``count`` and ``missing_count`` span all pages."""

    edition: int
    count: int
    page: int
    page_size: int
    missing_count: int
    results: list[Record]


# PostgreSQL cannot store a NUL character.
_NO_NUL = r"^[^\x00]*$"
ListName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=_NO_NUL,
    ),
]
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=200, pattern=_NO_NUL),
]


class SavedList(Schema):
    """A Liste without its entries."""

    id: UUID
    name: str
    created_at: datetime
    entry_count: int


class SavedListPage(Schema):
    """``missing_count`` is of the entries of all the Üye's lists."""

    edition: int
    count: int
    page: int
    page_size: int
    missing_count: int
    results: list[SavedList]


class PasswordIn(Schema):
    password: str = Field(min_length=1, max_length=128)


class ExportedList(Schema):
    name: str
    created_at: datetime
    # In the Üye's order, each with its note if it has one.
    entries: list[Record]


class AccountExport(Schema):
    exported_at: datetime
    email: str
    joined_at: datetime
    favorites: list[Record]
    lists: list[ExportedList]
    recent: list[Record]


class SavedListIn(Schema):
    name: ListName


class EntryIn(Schema):
    note: Note | None = None


class EntryChange(Schema):
    """What is left out stays. An empty or null ``note`` removes it."""

    note: Note | None = None
    # 0 is first; past the end means last.
    position: int | None = Field(None, ge=0)
