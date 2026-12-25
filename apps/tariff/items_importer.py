"""Load the items file (Açıklama, Ölçü Birimi, Kanuni Vergi Haddi) into an edition.

One row per item, named by ``code`` or ``section_no``; an empty cell says nothing
and "Birim yok" is written ``-``. It may replace any value never edited by hand,
and it never replaces a hand edit.
"""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING

from django.db import transaction

from .importer import TariffImportError
from .items import ATTRS
from .items import GTIP_ONLY
from .items import LABELS
from .items import MARKERS
from .items import MAX_DESCRIPTION
from .items import clean_description
from .items import is_writable
from .items import items_of
from .items import key_of
from .items import label_of
from .items import mark_changed
from .items import parse_limit
from .models import Edition
from .models import Level
from .models import Node
from .models import Unit
from .queries import decimal_text
from .rates_importer import read_csv
from .validation import CODE_LENGTHS
from .validation import SECTION_NO_DIGITS
from .validation import Report
from .validation import Rule

if TYPE_CHECKING:
    from pathlib import Path

COLUMNS = ("code", "section_no", "unit", "limit", "description")
NO_UNIT = "-"
PREVIEW = 60
# Python's own limit on a cell (128 KB) is below the longest Açıklama allowed.
csv.field_size_limit(max(csv.field_size_limit(), MAX_DESCRIPTION * 2))


@dataclass
class Summary:
    """What the file would change, and what it could not."""

    rows: int = 0
    changes: list[str] = field(default_factory=list)
    changed: Counter = field(default_factory=Counter)
    # Edited by hand, and the file says something else.
    kept: list[str] = field(default_factory=list)
    # In the file and not in the tree, and the other way round.
    unknown: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def text(self, budget: int | None = None) -> str:
        """The report. With a ``budget``, each list is cut to that many characters
        and says how many are left out, so that none pushes another out.
        """
        per_field = ", ".join(
            f"{label} {self.changed[name]}" for name, label in LABELS.items()
        )
        counts = (
            f"Dosyada {self.rows} satır. Değişen değer: {len(self.changes)} "
            f"({per_field})."
        )
        skipped = (
            f"Elle düzeltildiği için korunan: {len(self.kept)}; "
            f"dosyada olup Cetvel'de olmayan: {len(self.unknown)}; "
            f"Cetvel'de olup dosyada olmayan: {len(self.missing)}."
        )
        lines = [counts, skipped]
        for title, found, separator in (
            ("Elle düzeltilmiş, dosyadaki değer farklı", self.kept, "\n  - "),
            ("Dosyada olup Cetvel'de olmayan", self.unknown, ", "),
            ("Cetvel'de olup dosyada olmayan", self.missing, ", "),
            ("Değişen değerler", self.changes, "\n  - "),
        ):
            if not found:
                continue
            shown = _within(found, budget, len(separator))
            # A bulleted list starts with its first bullet on a line of its own.
            start = separator if separator.startswith("\n") else "\n  "
            body = separator.join(found[:shown])
            if shown < len(found):
                body += f"{separator}… ve {len(found) - shown} tane daha"
            lines.append(f"\n{title} ({len(found)}){start}{body}")
        return "\n".join(lines)


def _within(found: list[str], budget: int | None, separator: int) -> int:
    """How many of ``found`` fit in ``budget`` characters."""
    if budget is None:
        return len(found)
    used = 0
    for count, line in enumerate(found):
        used += len(line) + separator
        if used > budget:
            return count
    return len(found)


@transaction.atomic
def import_items(path: Path, year: int, *, dry_run: bool = False) -> Summary:
    """Write the file's values into the draft or current edition of ``year``.

    Any error rejects the whole file. With ``dry_run`` nothing is written.
    """
    report = Report()
    edition = Edition.objects.select_for_update().filter(year=year).first()
    if edition is None:
        report.error(Rule.EDITION, f"{year} Cetvel Sürümü yok.")
    elif not is_writable(edition):
        report.error(
            Rule.EDITION,
            f"{year} Cetvel Sürümü yayınlanmış ve Geçerli değil; salt okunurdur.",
        )
    if report.errors:
        raise TariffImportError(report)
    rows = read_csv(path, COLUMNS, report)
    if rows is None:
        raise TariffImportError(report)
    nodes = items_of(edition)
    summary = Summary(rows=len(rows))
    changed = _apply_rows(rows, nodes, summary, report)
    if report.errors:
        raise TariffImportError(report)
    summary.missing = [
        label_of(key)
        for key, _ in sorted(nodes.items(), key=lambda item: item[1].path)
        if key not in changed.seen
    ]
    if changed.nodes and not dry_run:
        Node.objects.bulk_update(
            changed.nodes.values(),
            list(ATTRS.values()),
            batch_size=500,
        )
        mark_changed(edition)
    return summary


@dataclass
class _Read:
    """The items the rows named, and those they changed."""

    seen: dict[tuple, str] = field(default_factory=dict)
    nodes: dict[int, Node] = field(default_factory=dict)


def _apply_rows(rows: list, nodes: dict, summary: Summary, report: Report) -> _Read:
    """Set the new values on the unsaved ``nodes``."""
    done = _Read()
    for where, row in rows:
        key = _key(where, row, report)
        if key is None:
            continue
        if key in done.seen:
            report.error(
                Rule.DUPLICATE_ITEM,
                f"{where}: {label_of(key)}; ilki: {done.seen[key]}.",
            )
            continue
        done.seen[key] = where
        values = _values(where, key, row, report)
        node = nodes.get(key)
        if node is None:
            summary.unknown.append(label_of(key))
        else:
            _apply(node, values, summary, done.nodes)
    return done


def _key(where: str, row: dict, report: Report) -> tuple | None:
    code, section_no = row["code"], row["section_no"]
    if bool(code) == bool(section_no):
        report.error(
            Rule.ITEM_ROW,
            f"{where}: 'code' ya da 'section_no' alanlarından tam biri dolu olmalı.",
        )
        return None
    value = code or section_no
    name = "code" if code else "section_no"
    # The length too: int() raises on thousands of digits.
    longest = CODE_LENGTHS[Level.GTIP] if code else SECTION_NO_DIGITS
    if len(value) > longest or not (value.isascii() and value.isdigit()):
        report.error(
            Rule.ITEM_ROW,
            f"{where}: '{name}' en çok {longest} rakam olmalı: {value[:20]!r}.",
        )
        return None
    return ("code", code) if code else ("section", int(section_no))


def _values(where: str, key: tuple, row: dict, report: Report) -> dict:
    """The fields the row speaks of, as the database holds them."""
    values: dict = {}
    if text := clean_description(row["description"]):
        if len(text) > MAX_DESCRIPTION:
            report.error(
                Rule.ITEM_VALUE,
                f"{where}: 'description' en çok {MAX_DESCRIPTION} karakter olabilir.",
            )
        values["description"] = text
    if text := row["unit"]:
        unit = Unit.YOK if text == NO_UNIT else text
        if unit not in Unit.values:
            report.error(Rule.ITEM_VALUE, f"{where}: bilinmeyen Ölçü Birimi: {text!r}.")
        values["unit"] = str(unit)
    if text := row["limit"]:
        limit = parse_limit(text)
        if limit is None:
            report.error(
                Rule.ITEM_VALUE,
                f"{where}: 'limit' 0-999,999 arasında, ondalık nokta ile ve en çok "
                f"3 ondalıklı olmalı: {text!r}.",
            )
        values["legal_limit"] = limit
    kind, code = key
    # A code's length tells its level, also for one the tree does not have.
    if (kind == "section" or len(code) != CODE_LENGTHS[Level.GTIP]) and any(
        name in values for name in GTIP_ONLY
    ):
        report.error(
            Rule.ITEM_VALUE,
            f"{where}: 'unit' ve 'limit' yalnızca GTİP satırında olabilir.",
        )
    return values


def _apply(node: Node, values: dict, summary: Summary, changed: dict) -> None:
    for name, new in values.items():
        old = getattr(node, ATTRS[name])
        if old == new:
            continue
        line = (
            f"{label_of(key_of(node))} {LABELS[name]}: "
            f"{_shown(name, old)} → {_shown(name, new)}"
        )
        if getattr(node, MARKERS[name]):
            summary.kept.append(line)
            continue
        setattr(node, ATTRS[name], new)
        summary.changes.append(line)
        summary.changed[name] += 1
        changed[node.pk] = node


def _shown(name: str, value) -> str:
    if value is None or value == "":
        return "boş"
    if name == "legal_limit":
        return decimal_text(value)
    text = " ".join(value.split())
    return repr(text if len(text) <= PREVIEW else f"{text[:PREVIEW]}…")
