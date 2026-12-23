# ninja reads these annotations at runtime.
from datetime import date  # noqa: TC003
from datetime import datetime  # noqa: TC003

from ninja import Schema


class BtbOut(Schema):
    no: str
    validity_start: date
    description: str
    rationale: str


class BtbList(Schema):
    # Of every visible BTB of the code, not only of the ones listed.
    count: int
    # When the last complete walk of the source ended; null if there was none.
    synced_at: datetime | None
    results: list[BtbOut]
