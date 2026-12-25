"""The item fields: Açıklama, Ölçü Birimi and Kanuni Vergi Haddi (ADR 0005).

They alone may change in the Geçerli Sürüm. Every writer locks the edition first,
so that an edit and an import never lose each other's work.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import F
from django.utils import timezone

from .models import Edition
from .models import Level
from .models import Node

if TYPE_CHECKING:
    from collections.abc import Iterable

# Field name in the API and the items file -> model field.
ATTRS = {
    "description": "description_detail",
    "unit": "unit",
    "legal_limit": "legal_limit",
}
MARKERS = {name: f"{name}_by_hand" for name in ATTRS}
LABELS = {
    "description": "Açıklama",
    "unit": "Ölçü Birimi",
    "legal_limit": "Kanuni Vergi Haddi",
}
GTIP_ONLY = ("unit", "legal_limit")
MAX_DESCRIPTION = 200_000
LIMIT = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3})?")


def clean_description(text: str | None) -> str:
    """One form for every source, so that equal texts compare equal."""
    text = (text or "").replace("\x00", "").replace("\r\n", "\n")
    return text.replace("\r", "\n").strip()


def parse_limit(text: str) -> Decimal | None:
    """Decimal text with a point, 0 to 999.999; None if it is not that."""
    return Decimal(text) if LIMIT.fullmatch(text) else None


def is_writable(edition: Edition) -> bool:
    """A Taslak Sürüm or the Geçerli Sürüm."""
    return edition.is_current or edition.published_at is None


def mark_changed(edition: Edition) -> None:
    """Give the public responses a new cache tag."""
    Edition.objects.filter(pk=edition.pk).update(
        items_revision=F("items_revision") + 1,
    )


def key_of(node: Node) -> tuple[str, str | int]:
    """What identifies an item across trees: Bölüm No and Kod are apart."""
    if node.level == Level.SECTION:
        return "section", node.section_no
    return "code", node.code


def items_of(edition: Edition) -> dict[tuple, Node]:
    nodes = edition.nodes.exclude(level=Level.GROUPING)
    return {key_of(node): node for node in nodes}


def edit(node: Node, values: dict, actor_id: int) -> bool:
    """Set the Yönetici's ``values``; only one that differs becomes a hand edit.

    A form that sends every field must not shield the untouched ones from imports.
    Return whether anything changed.
    """
    changed = [
        name for name, value in values.items() if getattr(node, ATTRS[name]) != value
    ]
    if not changed:
        return False
    for name in changed:
        setattr(node, ATTRS[name], values[name])
        setattr(node, MARKERS[name], True)
    node.edited_at = timezone.now()
    node.edited_by_id = actor_id
    node.save(
        update_fields=[
            *(ATTRS[name] for name in changed),
            *(MARKERS[name] for name in changed),
            "edited_at",
            "edited_by_id",
        ],
    )
    return True


def carry_over(nodes: Iterable[Node], draft: Edition) -> None:
    """Fill the unsaved ``nodes`` of a tree about to replace the draft's.

    The draft's own values and hand-edit markers stay. An item the draft has no
    Açıklama for takes the Geçerli Sürüm's, never its unit or limit. A hand
    edit beats the file's text; otherwise the file's text beats what was there.
    """
    before = items_of(draft)
    current = Edition.objects.filter(is_current=True).first()
    source = items_of(current) if current else {}
    for node in nodes:
        if node.level == Level.GROUPING:
            continue
        key = key_of(node)
        old = before.get(key)
        if old:
            for name in GTIP_ONLY:
                setattr(node, ATTRS[name], getattr(old, ATTRS[name]))
                setattr(node, MARKERS[name], getattr(old, MARKERS[name]))
            node.edited_at = old.edited_at
            node.edited_by_id = old.edited_by_id
        # The draft's own Açıklama, if it has one or was cleared by hand.
        own = old and (old.description_detail or old.description_by_hand)
        kept = old if own else source.get(key)
        if kept and kept.description_by_hand:
            node.description_detail = kept.description_detail
            node.description_by_hand = True
        elif kept and not node.description_detail:
            node.description_detail = kept.description_detail


def lost_hand_edits(nodes: Iterable[Node], year: int) -> list[str]:
    """Hand-edited items of the draft that the new tree no longer has."""
    edition = Edition.objects.filter(year=year).first()
    if edition is None:
        return []
    kept = {key_of(node) for node in nodes if node.level != Level.GROUPING}
    lost = []
    for key, old in items_of(edition).items():
        fields = [LABELS[n] for n, marker in MARKERS.items() if getattr(old, marker)]
        if fields and key not in kept:
            lost.append(f"{label_of(key)}: {', '.join(fields)}")
    return lost


def label_of(key: tuple) -> str:
    kind, value = key
    return f"Bölüm {value}" if kind == "section" else str(value)
