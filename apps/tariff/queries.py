from django.db.models import Q

from .models import Level
from .models import Node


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
