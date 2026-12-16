"""Load a tariff tree file into a draft edition.

The input is treebeard's ``load_bulk`` shape under a single ``tariffs`` key.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from django.db import IntegrityError
from django.db import transaction

from .models import Edition
from .models import Level
from .models import Node

if TYPE_CHECKING:
    from pathlib import Path

ROOT_KEY = "tariffs"
NODE_TYPES = {
    "SECTION": Level.SECTION,
    "CHAPTER": Level.CHAPTER,
    "HEADING": Level.HEADING,
    "SUBHEADING": Level.SUBHEADING,
    "GTIP": Level.GTIP,
}
MAX_SECTION_NO = 21
MAX_CODE_LENGTH = 12
# Field name -> (is the value acceptable, what it must be).
DATA_FIELDS = {
    "code": (lambda v: isinstance(v, str), "metin"),
    "name": (lambda v: isinstance(v, str) and v.strip(), "boş olmayan metin"),
    "node_type": (lambda v: v in NODE_TYPES, "bilinen bir node_type"),
    "description_detail": (lambda v: isinstance(v, str | None), "metin ya da null"),
    "is_leaf": (lambda v: isinstance(v, bool), "true/false"),
}


class TariffImportError(Exception):
    """The file was rejected. ``errors`` holds one readable line per problem."""

    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def import_tariff(path: Path, year: int) -> int:
    """Create (or replace) the draft edition for ``year``; return the row count."""
    roots = _read(path)
    errors: list[str] = []
    nodes: list[Node] = []
    _build(roots, parent=None, where=ROOT_KEY, nodes=nodes, errors=errors)
    if errors:
        raise TariffImportError(errors)

    with transaction.atomic():
        edition = Edition.objects.select_for_update().filter(year=year).first()
        if edition and edition.published_at:
            msg = f"{year} Cetvel Sürümü yayınlanmış; salt okunurdur."
            raise TariffImportError([msg])
        if edition:
            # Deleting through the queryset keeps treebeard out of the cascade.
            Node.objects.filter(edition=edition).delete()
        else:
            edition = Edition.objects.create(year=year)
        _place_after_existing_roots(nodes)
        for node in nodes:
            node.edition = edition
        try:
            Node.objects.bulk_create(nodes, batch_size=1000)
        except IntegrityError as exc:
            # Duplicate Kod or Bölüm No.
            detail = getattr(exc.__cause__, "diag", None)
            msg = f"Tekrar eden kayıt: {detail.message_detail if detail else exc}"
            raise TariffImportError([msg]) from exc
    return len(nodes)


def _read(path: Path) -> list:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        msg = f"Dosya okunamadı: {exc}"
        raise TariffImportError([msg]) from exc
    roots = document.get(ROOT_KEY) if isinstance(document, dict) else None
    if not isinstance(roots, list) or not roots or len(document) != 1:
        msg = f"Kökte yalnızca boş olmayan '{ROOT_KEY}' listesi bulunmalı."
        raise TariffImportError([msg])
    return roots


def _build(items, *, parent, where, nodes, errors) -> None:
    """Validate ``items`` and append unsaved nodes to ``nodes`` in tree order.

    Paths are relative to the first root; see ``_place_after_existing_roots``.
    """
    step = 0
    for index, item in enumerate(items):
        here = f"{where}[{index}]"
        problem = _schema_problem(item)
        if problem:
            errors.append(f"{here}: {problem}")
            continue
        data = item["data"]
        level = NODE_TYPES[data["node_type"]]
        code = data["code"]
        here = f"{where}[{index}] ({code or data['name']})"
        section_no = None
        if (level == Level.SECTION) != (parent is None):
            errors.append(f"{here}: Bölüm yalnızca ve her zaman en üst düzeydedir.")
        if level == Level.SECTION:
            if code.isdecimal() and 1 <= int(code) <= MAX_SECTION_NO:
                section_no = int(code)
            else:
                errors.append(f"{here}: Bölüm No 1-21 arasında olmalı.")
            code = ""
        elif not code:
            if level == Level.HEADING:
                level = Level.GROUPING
            else:
                errors.append(f"{here}: yalnızca HEADING kodsuz olabilir.")
        elif not (code.isascii() and code.isdigit() and len(code) <= MAX_CODE_LENGTH):
            errors.append(f"{here}: Kod en çok 12 rakam olmalı.")

        step += 1
        parent_path = parent.path if parent else ""
        depth = parent.depth + 1 if parent else 1
        node = Node(
            path=Node._get_path(parent_path, depth, step),  # noqa: SLF001
            depth=depth,
            numchild=len(item.get("children", [])),
            level=level,
            code=code[:MAX_CODE_LENGTH],
            section_no=section_no,
            name=data["name"],
            description_detail=data["description_detail"] or "",
            leaf=data["is_leaf"],
        )
        nodes.append(node)
        _build(
            item.get("children", []),
            parent=node,
            where=f"{here}.children",
            nodes=nodes,
            errors=errors,
        )


def _schema_problem(item) -> str | None:
    if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
        return "'data' nesnesi eksik."
    if set(item) - {"data", "children"}:
        return "yalnızca 'data' ve 'children' alanları olabilir."
    if not isinstance(item.get("children", []), list):
        return "'children' bir liste olmalı."
    return _data_problem(item["data"])


def _data_problem(data: dict) -> str | None:
    if missing := set(DATA_FIELDS) - set(data):
        return f"eksik alan: {', '.join(sorted(missing))}."
    if unknown := set(data) - set(DATA_FIELDS):
        return f"'data' içinde bilinmeyen alan: {', '.join(sorted(unknown))}."
    for field, (accepts, expected) in DATA_FIELDS.items():
        # An unhashable node_type cannot be looked up.
        if isinstance(data[field], list | dict) or not accepts(data[field]):
            if field == "node_type":
                return f"bilinmeyen node_type: {data[field]!r}."
            return f"'{field}' {expected} olmalı."
    return None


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
