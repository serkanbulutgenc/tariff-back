"""Load a tariff tree file into a draft edition.

The input is treebeard's ``load_bulk`` shape under a single ``tariffs`` key.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from django.db import transaction

from .items import carry_over
from .items import kept_names
from .items import lost_hand_edits
from .models import Edition
from .models import Node
from .validation import Report
from .validation import Rule
from .validation import validate

if TYPE_CHECKING:
    from pathlib import Path

ROOT_KEY = "tariffs"


class TariffImportError(Exception):
    """The input was rejected. ``report`` holds every problem found."""

    def __init__(self, report: Report):
        super().__init__(str(report))
        self.report = report


def import_tariff(
    path: Path,
    year: int,
    *,
    dry_run: bool = False,
) -> tuple[int, Report]:
    """Create (or replace) the draft edition for ``year``.

    Return the row count and the report of warnings. Any error rejects the whole
    file. With ``dry_run`` the file is checked and nothing is written.
    """
    nodes, report = validate(_read(path))
    if Edition.objects.filter(year=year, published_at__isnull=False).exists():
        report.error(Rule.EDITION, _read_only(year))
    if report.errors:
        raise TariffImportError(report)
    for message in lost_hand_edits(nodes, year):
        report.warn(Rule.LOST_EDITS, message)
    for message in kept_names(nodes, year):
        report.warn(Rule.KEPT_EDITS, message)
    if not dry_run:
        _write(nodes, year)
    return len(nodes), report


@transaction.atomic
def _write(nodes: list[Node], year: int) -> None:
    edition = Edition.objects.select_for_update().filter(year=year).first()
    # Checked again under the lock: it may have been published meanwhile.
    if edition and edition.published_at:
        raise TariffImportError(_rejection(Rule.EDITION, _read_only(year)))
    if edition:
        # Read before the nodes go, in the same transaction.
        carry_over(nodes, edition)
        # Deleting through the queryset keeps treebeard out of the cascade.
        Node.objects.filter(edition=edition).delete()
    else:
        edition = Edition.objects.create(year=year)
        carry_over(nodes, edition)
    _place_after_existing_roots(nodes)
    for node in nodes:
        node.edition = edition
    Node.objects.bulk_create(nodes, batch_size=1000)


def _read(path: Path) -> list:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        msg = f"Dosya okunamadı: {exc}"
        raise TariffImportError(_rejection(Rule.FILE, msg)) from exc
    roots = document.get(ROOT_KEY) if isinstance(document, dict) else None
    if not isinstance(roots, list) or not roots or len(document) != 1:
        msg = f"Kökte yalnızca boş olmayan '{ROOT_KEY}' listesi bulunmalı."
        raise TariffImportError(_rejection(Rule.FILE, msg))
    return roots


def _read_only(year: int) -> str:
    return f"{year} Cetvel Sürümü yayınlanmış; salt okunurdur."


def _rejection(rule: Rule, message: str) -> Report:
    report = Report()
    report.error(rule, message)
    return report


def _place_after_existing_roots(nodes: list[Node]) -> None:
    """Shift root steps past other editions' roots: paths are unique table-wide."""
    last = Node.objects.get_last_root_node()
    if last is None:
        return
    offset = Node._str2int(last.path)  # noqa: SLF001
    for node in nodes:
        step = Node._str2int(node.path[: Node.steplen])  # noqa: SLF001
        prefix = Node._get_path("", 1, step + offset)  # noqa: SLF001
        node.path = prefix + node.path[Node.steplen :]
