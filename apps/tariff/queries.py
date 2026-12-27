from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q

from .models import Level
from .models import Membership
from .models import Node

if TYPE_CHECKING:
    from decimal import Decimal


def children_of(node: Node) -> list[dict]:
    """Rows directly under ``node``, descending through grouping rows only."""
    rows: dict[str, list[dict]] = {node.path: []}
    parents = [node.path]
    depth = node.depth
    while parents:
        depth += 1
        under_parents = Q()
        for path in parents:
            under_parents |= Q(path__startswith=path)
        found = Node.objects.filter(under_parents, depth=depth).order_by("path")
        parents = []
        for child in found:
            grouping = child.level == Level.GROUPING
            nested: list[dict] = []
            rows[child.path[: -Node.steplen]].append(
                {
                    "kind": "grouping" if grouping else "node",
                    "name": child.name,
                    "code": None if grouping else child.code,
                    "level": None if grouping else child.level,
                    "is_leaf": child.leaf,
                    "children": nested,
                },
            )
            if grouping:
                rows[child.path] = nested
                parents.append(child.path)
    return rows[node.path]


def ancestors_of(node: Node) -> list[dict]:
    kinds = {Level.SECTION: "section", Level.GROUPING: "grouping"}
    return [
        {
            "kind": kinds.get(ancestor.level, "node"),
            "name": ancestor.name,
            "no": ancestor.section_no,
            "code": ancestor.code or None,
            "level": None if ancestor.level in kinds else ancestor.level,
        }
        for ancestor in Node.objects.get_ancestors(node)
    ]


def rates_of(node: Node) -> list[dict]:
    rates = node.rates.select_related("group").order_by("group__order", "group__code")
    members: dict[str, list] = {}
    rows = Membership.objects.filter(edition_id=node.edition_id)
    for row in rows.order_by("country_id"):
        members.setdefault(row.group_code, []).append(
            {"country": row.country_id, "note": row.note or None},
        )
    return [
        {
            "members": members.get(rate.group.code, []),
            "group": {
                "code": rate.group.code,
                "name": rate.group.name,
                "description": rate.group.description,
            },
            "calculable": rate.calculable,
            "rate": decimal_text(rate.rate),
            "raw": rate.raw or None,
            "emy_rate": decimal_text(rate.emy_rate),
        }
        for rate in rates
    ]


def decimal_text(value: Decimal | None) -> str | None:
    """Without trailing zeros: 12.500 is "12.5", 10.000 is "10"."""
    return None if value is None else f"{value.normalize():f}"
