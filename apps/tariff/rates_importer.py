"""Load rates.csv and groups.csv into the draft edition that holds the tree."""

from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

from .importer import TariffImportError
from .models import GENERAL_GROUP
from .models import Edition
from .models import Level
from .models import OriginGroup
from .models import Rate
from .rate_edits import apply_rate_edits
from .validation import Report
from .validation import Rule

if TYPE_CHECKING:
    from pathlib import Path

RATE_COLUMNS = ("code", "group", "calculable", "rate", "raw", "emy_rate")
GROUP_COLUMNS = ("code", "name", "description", "order")
CALCULABLE = {"true": True, "false": False}
PERCENT = re.compile(r"[0-9]+(\.[0-9]{1,3})?")
MAX_PERCENT = 100
ORDER = re.compile(r"[0-9]{1,4}")
CODE_LENGTH = OriginGroup._meta.get_field("code").max_length  # noqa: SLF001
NAME_LENGTH = OriginGroup._meta.get_field("name").max_length  # noqa: SLF001


@dataclass(frozen=True)
class Summary:
    """What the files hold, for the person checking that the data makes sense."""

    groups: list[OriginGroup]
    rates: list[Rate]

    def __str__(self) -> str:
        lines = ["Menşe Grubu başına:"]
        rows = Counter((r.group.code, r.calculable) for r in self.rates)
        for group in self.groups:
            yes, no = rows[group.code, True], rows[group.code, False]
            lines.append(
                f"  {group.code} ({group.name}): {yes + no} GTİP, "
                f"{yes} hesaplanabilir, {no} hesaplanamaz",
            )
        per_gtip: dict[int, set[bool]] = {}
        for rate in self.rates:
            per_gtip.setdefault(rate.node_id, set()).add(rate.calculable)
        kinds = Counter(frozenset(found) for found in per_gtip.values())
        lines.append(
            f"GTİP: {len(per_gtip)}; "
            f"hesaplanabilir: {kinds[frozenset({True})]}, "
            f"kısmen: {kinds[frozenset({True, False})]}, "
            f"hesaplanamaz: {kinds[frozenset({False})]}",
        )
        return "\n".join(lines)


@transaction.atomic
def import_rates(
    rates_path: Path,
    groups_path: Path,
    year: int,
    *,
    dry_run: bool = False,
) -> tuple[Summary, Report]:
    """Replace the groups and rates of the draft edition of ``year``.

    Return the summary and the report of warnings. Any error rejects both files.
    With ``dry_run`` they are checked and nothing is written.
    """
    report = Report()
    # The lock keeps the tree from being replaced or published meanwhile.
    edition = Edition.objects.select_for_update().filter(year=year).first()
    if edition is None:
        report.error(
            Rule.EDITION,
            f"{year} Cetvel Sürümü yok; önce import_tariff ile ağacı yükleyin.",
        )
    elif edition.published_at:
        report.error(
            Rule.EDITION,
            f"{year} Cetvel Sürümü yayınlanmış; salt okunurdur.",
        )
    if report.errors:
        raise TariffImportError(report)
    group_rows = read_csv(groups_path, GROUP_COLUMNS, report)
    rate_rows = read_csv(rates_path, RATE_COLUMNS, report)
    if group_rows is None or rate_rows is None:
        raise TariffImportError(report)
    gtips = dict(edition.nodes.filter(level=Level.GTIP).values_list("code", "id"))
    groups = _groups(group_rows, edition, report)
    rates = _rates(rate_rows, groups, gtips, report)
    if report.errors:
        raise TariffImportError(report)
    for code in groups.keys() - {rate.group.code for rate in rates}:
        report.warn(Rule.UNUSED_GROUP, f"{code}: hiçbir oran satırında yok.")
    # After the file is judged: what the Yönetici set by hand goes on top.
    rates = apply_rate_edits(edition, rates, groups, gtips, report)
    ordered = sorted(groups.values(), key=lambda g: (g.order, g.code))
    if not dry_run:
        # Cascades to the previous rates.
        edition.origin_groups.all().delete()
        OriginGroup.objects.bulk_create(ordered)
        Rate.objects.bulk_create(rates, batch_size=1000)
    return Summary(ordered, rates), report


def read_csv(path: Path, columns: tuple, report: Report) -> list | None:
    """Return ``(where, row)`` pairs, or None if the file cannot be used."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.reader(file, strict=True)
            header = next(reader, [])
            if sorted(header) != sorted(columns):
                report.error(
                    Rule.CSV_FORMAT,
                    f"{path.name}: başlık satırı şu sütunlardan oluşmalı: "
                    f"{','.join(columns)}.",
                )
                return None
            rows = []
            for cells in reader:
                if not cells:
                    continue
                where = f"{path.name} satır {reader.line_num}"
                if len(cells) != len(header):
                    report.error(
                        Rule.CSV_FORMAT,
                        f"{where}: sütun sayısı {len(header)} olmalı: {len(cells)}.",
                    )
                    continue
                values = (cell.strip() for cell in cells)
                rows.append((where, dict(zip(header, values, strict=True))))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        report.error(Rule.FILE, f"{path.name}: Dosya okunamadı: {exc}")
        return None
    return rows


def _groups(rows: list, edition: Edition, report: Report) -> dict[str, OriginGroup]:
    groups: dict[str, OriginGroup] = {}
    for where, row in rows:
        code, name, order = row["code"], row["name"], row["order"]
        problems = []
        for field, value, limit in (
            ("code", code, CODE_LENGTH),
            ("name", name, NAME_LENGTH),
        ):
            if not value:
                problems.append(f"'{field}' zorunlu.")
            elif len(value) > limit:
                problems.append(f"'{field}' en çok {limit} karakter olabilir.")
        if not ORDER.fullmatch(order):
            problems.append(f"'order' 0-9999 arasında tam sayı olmalı: {order!r}.")
        if code in groups:
            problems.append(f"tekrar eden grup: {code!r}.")
        for problem in problems:
            report.error(Rule.GROUP, f"{where}: {problem}")
        if code and code not in groups:
            # Kept even if faulty, so that its rates are not called unknown.
            groups[code] = OriginGroup(
                edition=edition,
                code=code,
                name=name,
                description=row["description"],
                order=int(order) if ORDER.fullmatch(order) else 0,
            )
    if GENERAL_GROUP not in groups:
        report.error(Rule.GROUP, f"'{GENERAL_GROUP}' grubu yok.")
    return groups


def _rates(rows: list, groups: dict, gtips: dict, report: Report) -> list[Rate]:
    rates = []
    seen: set[tuple[str, str]] = set()
    for where, row in rows:
        code, group = row["code"], row["group"]
        if code not in gtips:
            report.error(Rule.UNKNOWN_CODE, f"{where}: {_no_leaf(code)}")
        if group not in groups:
            report.error(
                Rule.UNKNOWN_GROUP,
                f"{where}: bilinmeyen Menşe Grubu: {group!r}.",
            )
        if (code, group) in seen:
            report.error(
                Rule.DUPLICATE_RATE,
                f"{where}: tekrar eden (Kod, grup): {code}, {group}.",
            )
        seen.add((code, group))
        calculable, rate, emy_rate, problems = _values(row)
        for problem in problems:
            report.error(Rule.RATE_VALUE, f"{where}: {problem}")
        if code in gtips and group in groups:
            rates.append(
                Rate(
                    node_id=gtips[code],
                    group=groups[group],
                    calculable=calculable,
                    rate=rate,
                    raw=row["raw"],
                    emy_rate=emy_rate,
                ),
            )
    for code in gtips:
        if (code, GENERAL_GROUP) not in seen:
            report.error(Rule.MISSING_GENERAL, f"{code}: {GENERAL_GROUP} satırı yok.")
    return rates


def _no_leaf(code: str) -> str:
    return f"ağaçta GTİP yaprağı olmayan Kod: {code!r}."


def _values(row: dict) -> tuple[bool, Decimal | None, Decimal | None, list[str]]:
    """Judge the three rate fields; ``calculable`` is never inferred from them."""
    problems = []
    calculable = CALCULABLE.get(row["calculable"])
    if calculable is None:
        problems.append(f"'calculable' true ya da false olmalı: {row['calculable']!r}.")
    elif calculable and not row["rate"]:
        problems.append("calculable=true ise 'rate' zorunlu.")
    elif not calculable:
        if row["rate"]:
            problems.append("calculable=false ise 'rate' boş olmalı.")
        if not row["raw"]:
            problems.append("calculable=false ise 'raw' zorunlu.")
    numbers = {}
    for name in ("rate", "emy_rate"):
        text = row[name]
        numbers[name] = parse_percent(text)
        if text and numbers[name] is None:
            problems.append(
                f"'{name}' 0-{MAX_PERCENT} arasında, ondalık nokta ile ve en çok "
                f"3 ondalıklı olmalı: {text!r}.",
            )
    return bool(calculable), numbers["rate"], numbers["emy_rate"], problems


def parse_percent(text: str) -> Decimal | None:
    if not PERCENT.fullmatch(text):
        return None
    value = Decimal(text)
    return value if value <= MAX_PERCENT else None
