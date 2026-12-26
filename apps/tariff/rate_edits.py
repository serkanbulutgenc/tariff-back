"""Rates set by hand: what one says, and how it survives an import (ADR 0006)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .models import Rate
from .queries import decimal_text
from .validation import Rule

if TYPE_CHECKING:
    from decimal import Decimal

    from .models import Edition
    from .validation import Report

# calculable, rate, raw, emy_rate
Value = tuple[bool, "Decimal | None", str, "Decimal | None"]


def value_of(row) -> Value:
    """What a ``Rate`` or a ``RateEdit`` says, comparable.

    A calculable rate's raw cell is only how the source wrote the percentage.
    """
    raw = "" if row.calculable else row.raw
    return row.calculable, row.rate, raw, row.emy_rate


def rate_text(value: Value | None) -> str:
    """As people read it; empty where there is no rate."""
    if value is None:
        return ""
    calculable, rate, raw, emy_rate = value
    text = f"%{decimal_text(rate)}" if calculable else raw
    if emy_rate is not None:
        text += f", EMY %{decimal_text(emy_rate)}"
    return text


def apply_rate_edits(
    edition: Edition,
    rates: list[Rate],
    groups: dict,
    gtips: dict,
    report: Report,
) -> list[Rate]:
    """The file's ``rates`` with the edition's hand edits on top.

    ``groups`` is by code and ``gtips`` maps Kod to node id. Warn where the file
    says something else, and where an edit's GTİP or Menşe Grubu is gone.
    """
    edits = list(edition.rate_edits.order_by("code", "group_code"))
    if not edits:
        return rates
    by_key = {(rate.node_id, rate.group.code): rate for rate in rates}
    for edit in edits:
        where = f"{edit.code} {edit.group_code}"
        if edit.code not in gtips or edit.group_code not in groups:
            report.warn(Rule.LOST_RATE_EDITS, where)
            continue
        key = gtips[edit.code], edit.group_code
        found = by_key.get(key)
        in_file = value_of(found) if found else None
        by_hand = None if edit.removed else value_of(edit)
        if in_file != by_hand:
            report.warn(
                Rule.KEPT_EDITS,
                f"{where}: dosyada {rate_text(in_file) or 'yok'}, "
                f"elle {rate_text(by_hand) or 'kaldırılmış'}",
            )
        if edit.removed:
            by_key.pop(key, None)
        elif in_file != by_hand:
            by_key[key] = Rate(
                node_id=key[0],
                group=groups[edit.group_code],
                calculable=edit.calculable,
                rate=edit.rate,
                raw=edit.raw,
                emy_rate=edit.emy_rate,
            )
    return list(by_key.values())
