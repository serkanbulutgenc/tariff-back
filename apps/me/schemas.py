# ninja reads these annotations at runtime.
from datetime import datetime  # noqa: TC003

from ninja import Schema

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
