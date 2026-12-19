"""The deletion ledger: which Hesaps were deleted, kept outside the database.

A restore from a backup brings deleted Hesaps back; ``replay`` deletes them again
(tariff-infra#70). One line per deletion, ``<account number> <UTC time>``: no e-mail
or anything else about the person. Lines are only appended, until ``prune`` drops
those older than ``KEEP_FOR``.
"""

import fcntl
import logging
import os
from collections.abc import Iterable  # noqa: TC003
from collections.abc import Iterator  # noqa: TC003
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

# Longer than any backup is kept (29 days).
KEEP_FOR = timedelta(days=31)

Entry = tuple[int, datetime]


@contextmanager
def _locked() -> Iterator[Path]:
    """The ledger, with appends and pruning kept apart."""
    path = Path(settings.DELETION_LEDGER)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(f"{path.name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


def _line(entry: Entry) -> str:
    number, deleted_at = entry
    return f"{number} {deleted_at.isoformat()}\n"


def parse(lines: Iterable[str]) -> list[Entry]:
    """The entries in ``lines``. A line cut short by a crash is reported, not used."""
    entries = []
    for line in lines:
        if not line.strip():
            continue
        try:
            number, deleted_at = line.split()
            entry = (int(number), datetime.fromisoformat(deleted_at))
            if entry[1].tzinfo is None:
                raise ValueError  # noqa: TRY301
        except ValueError:
            logger.error("Unreadable line in the deletion ledger")  # noqa: TRY400
            continue
        entries.append(entry)
    return entries


def append(*entries: Entry) -> None:
    """Add to the end, and onto the disk before returning."""
    if not entries:
        return
    with _locked() as path, path.open("a+b") as file:
        text = "".join(map(_line, entries)).encode()
        # A line that was cut short must not swallow the next one.
        if file.tell():
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":
                text = b"\n" + text
        file.write(text)
        file.flush()
        os.fsync(file.fileno())


def read() -> list[Entry]:
    with _locked() as path:
        if not path.exists():
            return []
        return parse(path.read_text().splitlines())


def text() -> str:
    """What goes into the backup."""
    return "".join(map(_line, read()))


def prune(now: datetime) -> int:
    """Drop the lines older than ``KEEP_FOR``; returns how many."""
    with _locked() as path:
        if not path.exists():
            return 0
        entries = parse(path.read_text().splitlines())
        kept = [entry for entry in entries if entry[1] >= now - KEEP_FOR]
        partial = path.with_name(f"{path.name}.part")
        with partial.open("w") as file:
            file.write("".join(map(_line, kept)))
            file.flush()
            os.fsync(file.fileno())
        partial.replace(path)
    return len(entries) - len(kept)
