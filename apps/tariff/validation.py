"""Check a whole tariff tree and collect every problem, without touching the database.

The loader deliberately does not check that a code starts with its parent's code.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from enum import StrEnum

from .items import clean_description
from .models import Level
from .models import Node

NODE_TYPES = {
    "SECTION": Level.SECTION,
    "CHAPTER": Level.CHAPTER,
    "HEADING": Level.HEADING,
    "SUBHEADING": Level.SUBHEADING,
    "GTIP": Level.GTIP,
}
# How the report names each level (GLOSSARY.md).
LEVEL_NAMES = {
    Level.SECTION: "Bölüm",
    Level.CHAPTER: "Fasıl",
    Level.HEADING: "Pozisyon",
    Level.SUBHEADING: "Alt Pozisyon",
    Level.GTIP: "GTİP",
    Level.GROUPING: "Gruplama Satırı",
}
# Coded levels from the top; a child must rank below its nearest coded ancestor.
RANKS = {
    Level.CHAPTER: 1,
    Level.HEADING: 2,
    Level.SUBHEADING: 3,
    Level.GTIP: 4,
}
CODE_LENGTHS = {
    Level.CHAPTER: 2,
    Level.HEADING: 4,
    Level.SUBHEADING: 6,
    Level.GTIP: 12,
}
MAX_SECTION_NO = 21
SECTION_NO_DIGITS = len(str(MAX_SECTION_NO))
# Every one of these must be in the file, except the reserved ones.
CHAPTERS = [f"{number:02}" for number in range(1, 98)]
RESERVED_CHAPTERS = {"77", "98"}
# Stand-ins for "nearest coded ancestor" when there is no usable one.
TOP = "top"
UNKNOWN = "unknown"
LABEL_LENGTH = 40

# Field name -> (is the value acceptable, what it must be).
DATA_FIELDS = {
    "code": (lambda v: isinstance(v, str), "metin"),
    "name": (lambda v: isinstance(v, str) and v.strip(), "boş olmayan metin"),
    "node_type": (lambda v: isinstance(v, str) and v in NODE_TYPES, "bilinen tür"),
    "description_detail": (lambda v: isinstance(v, str | None), "metin ya da null"),
    "is_leaf": (lambda v: isinstance(v, bool), "true/false"),
}


class Rule(StrEnum):
    """The report lists problems under these headings, in this order."""

    FILE = "Dosya"
    EDITION = "Cetvel Sürümü"
    SCHEMA = "Şema"
    MISSING_CHAPTER = "Eksik Fasıl"
    HIERARCHY = "Hiyerarşi"
    GTIP_CHILDREN = "GTİP'in alt satırı olamaz"
    IS_LEAF = "is_leaf alt satırlarla çelişiyor"
    CODELESS = "Yalnızca Bölüm ve Gruplama Satırı kodsuz olabilir"
    CODE_FORMAT = "Kod biçimi"
    DUPLICATE_CODE = "Tekrar eden Kod"
    SECTION_NO = "Bölüm No"
    CHILDLESS_GROUPING = "Alt satırı olmayan Gruplama Satırı"
    RESERVED_EMPTY = "Saklı tutulan Fasıl boş"
    LOST_EDITS = "Elle düzeltmesi olan kalem yeni ağaçta yok; düzeltme silinir"
    KEPT_EDITS = "Elle düzeltilmiş, dosyadaki farklı; elle yazılan korunur"
    # Rates import.
    CSV_FORMAT = "CSV biçimi"
    GROUP = "Menşe Grubu sözlüğü"
    UNKNOWN_CODE = "Ağaçta GTİP yaprağı olmayan Kod"
    UNKNOWN_GROUP = "Bilinmeyen Menşe Grubu"
    DUPLICATE_RATE = "Tekrar eden (Kod, grup)"
    RATE_VALUE = "Oran alanları"
    MISSING_GENERAL = "DU satırı olmayan GTİP"
    UNUSED_GROUP = "Kullanılmayan Menşe Grubu"
    LOST_RATE_EDITS = "Elle düzeltilmiş oranın yeri yok; düzeltme uygulanmadı"
    # Membership load.
    MEMBER_ROW = "Üyelik satırı"
    EMPTY_GROUP = "Üyesi olmayan Menşe Grubu"
    LOST_MEMBER_EDITS = "Elle düzeltilmiş üyeliğin grubu yok; düzeltme uygulanmadı"
    # Items import.
    ITEM_ROW = "Kalem satırı"
    ITEM_VALUE = "Kalem değeri"
    DUPLICATE_ITEM = "Tekrar eden kalem"


@dataclass(frozen=True)
class Problem:
    rule: Rule
    message: str


@dataclass
class Report:
    """Errors reject the import; warnings do not."""

    errors: list[Problem] = field(default_factory=list)
    warnings: list[Problem] = field(default_factory=list)

    def error(self, rule: Rule, message: str) -> None:
        self.errors.append(Problem(rule, message))

    def warn(self, rule: Rule, message: str) -> None:
        self.warnings.append(Problem(rule, message))

    def __str__(self) -> str:
        lines = []
        for title, problems in (("Hata", self.errors), ("Uyarı", self.warnings)):
            grouped = {
                rule: found
                for rule in Rule
                if (found := [p.message for p in problems if p.rule == rule])
            }
            if not grouped:
                continue
            lines.append(f"{title}: {len(problems)}")
            lines.extend(f"  {rule}: {len(found)}" for rule, found in grouped.items())
            for rule, found in grouped.items():
                lines.append(f"\n[{title}] {rule} ({len(found)})")
                lines.extend(f"  - {message}" for message in found)
            lines.append("")
        return "\n".join(lines).rstrip()


@dataclass(frozen=True)
class _Row:
    """One item of the file, as far as it could be understood."""

    level: Level
    code: str
    data: dict
    # None when "children" is not a list, so presence of children is unknown.
    child_count: int | None
    where: str


def validate(roots: list) -> tuple[list[Node], Report]:
    """Return unsaved nodes in tree order, and the report.

    The nodes are fit to be saved only if the report has no errors. Their paths
    are relative to the first root.
    """
    walk = _Walk()
    walk.items(roots, parent=None, ancestor=TOP, where="")
    for chapter in CHAPTERS:
        if chapter not in walk.chapters and chapter not in RESERVED_CHAPTERS:
            walk.report.error(Rule.MISSING_CHAPTER, f"Fasıl {chapter} yok.")
    return walk.nodes, walk.report


class _Walk:
    def __init__(self):
        self.report = Report()
        self.nodes: list[Node] = []
        self.chapters: set[str] = set()
        # Code or Bölüm No -> where it was first seen.
        self.codes: dict[str, str] = {}
        self.section_nos: dict[int, str] = {}

    def items(self, items: list, *, parent, ancestor, where: str) -> None:
        for position, item in enumerate(items, start=1):
            self._item(item, position, parent=parent, ancestor=ancestor, where=where)

    def _item(self, item, position, *, parent, ancestor, where) -> None:
        data = item.get("data") if isinstance(item, dict) else None
        children = item.get("children", []) if isinstance(item, dict) else []
        here = _join(where, _label(data, position))
        for problem in _schema_problems(item):
            self.report.error(Rule.SCHEMA, f"{here}: {problem}")
        if not isinstance(children, list):
            children = []
        if data is None or not _is_usable(data):
            # Still check what is underneath, without guessing this row's level.
            self.items(children, parent=parent, ancestor=UNKNOWN, where=here)
            return

        level = NODE_TYPES[data["node_type"]]
        code = data["code"]
        if level == Level.HEADING and not code:
            level = Level.GROUPING
        raw_children = item.get("children", [])
        row = _Row(
            level=level,
            code=code,
            data=data,
            child_count=len(raw_children) if isinstance(raw_children, list) else None,
            where=here,
        )
        self._check_hierarchy(row, ancestor)
        self._check_children(row)
        section_no = None
        if level == Level.SECTION:
            section_no = self._check_section_no(row)
        elif level != Level.GROUPING:
            self._check_code(row)

        node = _node(row, parent=parent, position=position, section_no=section_no)
        self.nodes.append(node)
        self.items(
            children,
            parent=node,
            ancestor=ancestor if level == Level.GROUPING else level,
            where=here,
        )

    def _check_hierarchy(self, row: _Row, ancestor: str) -> None:
        problem = _hierarchy_problem(row.level, ancestor)
        if problem:
            self.report.error(Rule.HIERARCHY, f"{row.where}: {problem}")

    def _check_children(self, row: _Row) -> None:
        if row.child_count is None:
            return
        has_children = row.child_count > 0
        reserved = row.level == Level.CHAPTER and row.code in RESERVED_CHAPTERS
        if reserved and not has_children:
            self.report.warn(Rule.RESERVED_EMPTY, f"{row.where}: alt satır yok.")
            return
        if row.level == Level.GTIP and has_children:
            self.report.error(
                Rule.GTIP_CHILDREN,
                f"{row.where}: {row.child_count} alt satır.",
            )
        if row.level == Level.GROUPING and not has_children:
            self.report.error(Rule.CHILDLESS_GROUPING, row.where)
        is_leaf = row.data.get("is_leaf")
        if isinstance(is_leaf, bool) and is_leaf == has_children:
            state = "var" if has_children else "yok"
            self.report.error(
                Rule.IS_LEAF,
                f"{row.where}: is_leaf={str(is_leaf).lower()}, alt satır {state}.",
            )

    def _check_section_no(self, row: _Row) -> int | None:
        code = row.code
        # The length check comes first: int() raises on thousands of digits.
        if not (
            _is_digits(code)
            and len(code) <= SECTION_NO_DIGITS
            and 1 <= int(code) <= MAX_SECTION_NO
        ):
            self.report.error(
                Rule.SECTION_NO,
                f"{row.where}: Bölüm No 1-{MAX_SECTION_NO} arasında olmalı: {code!r}.",
            )
            return None
        number = int(code)
        if number in self.section_nos:
            self.report.error(
                Rule.SECTION_NO,
                f"{row.where} ({row.data.get('name')}): Tekrar eden Bölüm No; "
                f"ilki: {self.section_nos[number]}.",
            )
        else:
            self.section_nos[number] = f"{row.where} ({row.data.get('name')})"
        return number

    def _check_code(self, row: _Row) -> None:
        code = row.code
        if not code:
            self.report.error(
                Rule.CODELESS,
                f"{row.where}: {LEVEL_NAMES[row.level]} kodsuz.",
            )
            return
        length = CODE_LENGTHS[row.level]
        if not (_is_digits(code) and len(code) == length):
            self.report.error(
                Rule.CODE_FORMAT,
                f"{row.where}: {LEVEL_NAMES[row.level]} Kodu {length} rakam "
                f"olmalı: {code!r}.",
            )
        if code in self.codes:
            self.report.error(
                Rule.DUPLICATE_CODE,
                f"{row.where}: Tekrar eden Kod {code}; ilki: {self.codes[code]}.",
            )
        else:
            self.codes[code] = row.where
        if row.level == Level.CHAPTER:
            self.chapters.add(code)


def _hierarchy_problem(level: Level, ancestor: str) -> str | None:
    """Judge a row against its nearest coded ancestor."""
    # Rows under a GTİP are reported once, on the GTİP.
    if ancestor in {UNKNOWN, Level.GTIP}:
        return None
    problem = None
    if level == Level.SECTION:
        if ancestor != TOP:
            problem = "Bölüm yalnızca en üst düzeyde olabilir."
    elif ancestor == TOP:
        problem = "en üst düzeyde yalnızca Bölüm olabilir."
    elif level == Level.GROUPING:
        pass
    elif ancestor == Level.SECTION:
        if level != Level.CHAPTER:
            problem = f"Bölüm altında yalnızca Fasıl olabilir: {LEVEL_NAMES[level]}."
    elif (
        RANKS[level] <= RANKS[Level(ancestor)]
        and not level == ancestor == Level.SUBHEADING
    ):
        problem = (
            f"{LEVEL_NAMES[level]}, {LEVEL_NAMES[Level(ancestor)]} altında olamaz."
        )
    return problem


def _node(row: _Row, *, parent: Node | None, position: int, section_no) -> Node:
    depth = parent.depth + 1 if parent else 1
    return Node(
        path=Node._get_path(parent.path if parent else "", depth, position),  # noqa: SLF001
        depth=depth,
        numchild=row.child_count or 0,
        level=row.level,
        code="" if row.level == Level.SECTION else row.code,
        section_no=section_no,
        name=row.data.get("name"),
        description_detail=clean_description(row.data.get("description_detail")),
        leaf=row.data.get("is_leaf"),
    )


def _schema_problems(item) -> list[str]:
    if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
        return ["'data' nesnesi eksik."]
    problems = []
    if unknown := set(item) - {"data", "children"}:
        problems.append(f"bilinmeyen alan: {', '.join(sorted(unknown))}.")
    if not isinstance(item.get("children", []), list):
        problems.append("'children' bir liste olmalı.")
    data = item["data"]
    if missing := set(DATA_FIELDS) - set(data):
        problems.append(f"eksik alan: {', '.join(sorted(missing))}.")
    if unknown := set(data) - set(DATA_FIELDS):
        problems.append(
            f"'data' içinde bilinmeyen alan: {', '.join(sorted(unknown))}.",
        )
    for name, (accepts, expected) in DATA_FIELDS.items():
        if name not in data or accepts(data[name]):
            continue
        if name == "node_type":
            problems.append(f"bilinmeyen node_type: {data[name]!r}.")
        else:
            problems.append(f"'{name}' {expected} olmalı.")
    return problems


def _is_usable(data) -> bool:
    """Whether the row's level and code are known."""
    return isinstance(data, dict) and all(
        name in data and DATA_FIELDS[name][0](data[name])
        for name in ("node_type", "code")
    )


def _is_digits(code: str) -> bool:
    return code.isascii() and code.isdigit()


def _label(data, position: int) -> str:
    """One step of a path: the Kod, or name and sibling position if it has none."""
    data = data if isinstance(data, dict) else {}
    code = data.get("code")
    if code and isinstance(code, str):
        return f"Bölüm {code}" if data.get("node_type") == "SECTION" else code
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        return f"{position}. satır"
    if len(name) > LABEL_LENGTH:
        name = f"{name[:LABEL_LENGTH]}…"
    return f'"{name}" ({position}. satır)'


def _join(where: str, label: str) -> str:
    return f"{where} > {label}" if where else label
