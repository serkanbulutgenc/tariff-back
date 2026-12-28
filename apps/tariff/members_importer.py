"""Load members.csv: which Ülke is in which Menşe Grubu of an edition."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from django.db import transaction

from .importer import TariffImportError
from .items import is_writable
from .items import mark_changed
from .member_edits import apply_member_edits
from .models import GENERAL_GROUP
from .models import Country
from .models import Edition
from .models import Membership
from .rates_importer import read_csv
from .validation import Report
from .validation import Rule

if TYPE_CHECKING:
    from pathlib import Path

COLUMNS = ("group", "country", "note")


@transaction.atomic
def import_members(path: Path, year: int, *, dry_run: bool) -> str:
    """The membership alone, into a Taslak Sürüm or the Geçerli Sürüm."""
    report = Report()
    edition = Edition.objects.select_for_update().filter(year=year).first()
    if edition is None:
        report.error(Rule.EDITION, f"{year} Cetvel Sürümü yok.")
    elif not is_writable(edition):
        report.error(Rule.EDITION, f"{year} Cetvel Sürümü salt okunurdur.")
    if report.errors:
        raise TariffImportError(report)
    codes = list(edition.origin_groups.values_list("code", flat=True))
    return replace_members(path, year, codes, dry_run=dry_run)


@transaction.atomic
def replace_members(path: Path, year: int, codes: list, *, dry_run: bool) -> str:
    """Replace the edition's membership; ``codes`` are its Menşe Grubu.

    Its hand edits stay on top of the file. Return what the person loading it
    reads. Any error rejects the file. The caller has locked the edition and seen
    that it may be written.
    """
    report = Report()
    edition = Edition.objects.get(year=year)
    rows = read_csv(path, COLUMNS, report)
    if rows is None:
        raise TariffImportError(report)
    members = _members(rows, edition, set(codes), report)
    if report.errors:
        raise TariffImportError(report)
    members = apply_member_edits(edition, members, set(codes), report)
    counts = Counter(member.group_code for member in members)
    listed = sorted(set(codes) - {GENERAL_GROUP})
    for code in listed:
        if not counts[code]:
            report.warn(Rule.EMPTY_GROUP, f"{code}: hiç üyesi yok.")
    if not dry_run:
        edition.memberships.all().delete()
        Membership.objects.bulk_create(members)
        mark_changed(edition)
    lines = [str(report)] if report.warnings else []
    lines.append("Menşe Grubu başına Ülke:")
    lines.extend(f"  {code}: {counts[code]}" for code in listed)
    return "\n".join(lines)


def _members(rows: list, edition: Edition, codes: set, report: Report) -> list:
    countries = set(Country.objects.values_list("code", flat=True))
    members = []
    seen: set[tuple[str, str]] = set()
    for where, row in rows:
        group, country = row["group"], row["country"]
        problems = []
        if group == GENERAL_GROUP:
            problems.append(f"'{GENERAL_GROUP}' grubunun üye listesi yoktur.")
        elif group not in codes:
            problems.append(f"bilinmeyen Menşe Grubu: {group!r}.")
        if country not in countries:
            problems.append(f"bilinmeyen Ülke kodu: {country!r}.")
        if (group, country) in seen:
            problems.append(f"tekrar eden (grup, Ülke): {group}, {country}.")
        seen.add((group, country))
        for problem in problems:
            report.error(Rule.MEMBER_ROW, f"{where}: {problem}")
        if not problems:
            members.append(
                Membership(
                    edition=edition,
                    group_code=group,
                    country_id=country,
                    note=row["note"],
                ),
            )
    return members
