"""The import steps, as the commands and the panel's jobs run them.

Each returns what the person running it reads: the warnings, what the files
hold and how many rows were (or, in a dry run, would be) written. A rejected file
raises ``TariffImportError``, whose report holds every problem found.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .importer import import_tariff
from .items_importer import import_items
from .rates_importer import import_rates

if TYPE_CHECKING:
    from pathlib import Path


def load_tree(path: Path, year: int, *, dry_run: bool) -> str:
    count, report = import_tariff(path, year, dry_run=dry_run)
    lines = [str(report)] if report.warnings else []
    if dry_run:
        lines.append(f"Deneme: {count} satır geçerli, hiçbir şey yazılmadı.")
    else:
        lines.append(f"{year} Taslak Sürüm: {count} satır yüklendi.")
    return "\n".join(lines)


def load_rates(rates: Path, groups: Path, year: int, *, dry_run: bool) -> str:
    summary, report = import_rates(rates, groups, year, dry_run=dry_run)
    lines = [str(report)] if report.warnings else []
    lines.append(str(summary))
    count = len(summary.rates)
    if dry_run:
        lines.append(f"Deneme: {count} oran satırı geçerli, hiçbir şey yazılmadı.")
    else:
        lines.append(f"{year} Taslak Sürüm: {count} oran satırı yüklendi.")
    return "\n".join(lines)


def load_items(
    path: Path,
    year: int,
    *,
    dry_run: bool,
    budget: int | None = None,
) -> str:
    """``budget`` shortens each list of the report; see ``Summary.text``."""
    summary = import_items(path, year, dry_run=dry_run)
    if dry_run:
        end = "Deneme: hiçbir şey yazılmadı; aktarımda yukarıdakiler olur."
    else:
        end = f"{year} Cetvel Sürümü: {len(summary.changes)} değer yazıldı."
    return f"{end}\n{summary.text(budget)}"
