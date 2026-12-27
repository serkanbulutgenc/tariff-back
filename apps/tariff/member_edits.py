"""Ülke membership set by hand, and how it survives a load (ADR 0006 and 0007).

The value of one (Menşe Grubu, Ülke) is its note, empty where there is none, or
``None`` where the Ülke is not in the group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .models import Membership
from .validation import Rule

if TYPE_CHECKING:
    from .models import Edition
    from .validation import Report


def member_text(note: str | None) -> str:
    """As people read it; empty where the Ülke is not in the group."""
    if note is None:
        return ""
    return f"Üye, not: {note}" if note else "Üye"


def apply_member_edits(
    edition: Edition,
    members: list[Membership],
    codes: set,
    report: Report,
) -> list[Membership]:
    """The file's ``members`` with the edition's hand edits on top.

    ``codes`` are the edition's Menşe Grubu. Warn where the file says something
    else, and where an edit's Menşe Grubu is gone.
    """
    edits = list(edition.membership_edits.order_by("group_code", "country_id"))
    if not edits:
        return members
    by_key = {(m.group_code, m.country_id): m for m in members}
    for edit in edits:
        where = f"{edit.group_code} {edit.country_id}"
        if edit.group_code not in codes:
            report.warn(Rule.LOST_MEMBER_EDITS, where)
            continue
        key = edit.group_code, edit.country_id
        found = by_key.get(key)
        in_file = found.note if found else None
        by_hand = None if edit.removed else edit.note
        if in_file == by_hand:
            continue
        report.warn(
            Rule.KEPT_EDITS,
            f"{where}: dosyada {member_text(in_file) or 'yok'}, "
            f"elle {member_text(by_hand) or 'kaldırılmış'}",
        )
        if by_hand is None:
            del by_key[key]
        else:
            by_key[key] = Membership(
                edition=edition,
                group_code=edit.group_code,
                country_id=edit.country_id,
                note=by_hand,
            )
    return list(by_key.values())
