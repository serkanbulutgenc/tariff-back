"""A Fasıl's subtree, from its sheet of the tariff.

The first column is the code and the second the eşya name, whose leading dashes
give the depth. A long name wraps onto rows without a code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING

from tools.extract_items.chapters import cell_text
from tools.extract_items.chapters import is_heading

if TYPE_CHECKING:
    from collections.abc import Iterable

GTIP = re.compile(r"\d{4}\.\d\d\.\d\d\.\d\d\.\d\d")
# How each code is written, and what a row with it is. An eight-digit row is not a
# Kod: it only groups the rows under it, as a row without any code does.
KINDS = (
    (re.compile(r"\d\d\.\d\d"), "HEADING"),
    (re.compile(r"\d{4}\.\d\d"), "SUBHEADING"),
    (GTIP, "GTIP"),
)
GROUPING_CODE = re.compile(r"\d{4}\.\d\d\.\d\d")
ANY_CODE = re.compile(r"\d{2,4}\.\d\d(\.\d\d)*")
# A deeper indent is a list inside a wrapped name, not a new row of the tariff.
DASHES = re.compile(r" {0,3}((?:-\s*)+)")
# "II.  İNORGANİK BAZLAR": a title between two positions, in capitals. A wrapped
# line may start "XVI. Bölümdeki".
SUB_CHAPTER = re.compile(r"\s*[IVX]+\.-?\s*[A-ZÇĞİÖŞÜ]{3}")
# "(1) ...", under the last row of a sheet.
FOOTNOTE = re.compile(r" {0,2}\((\d+|\*+)\)\s")
# A word cut at the end of a line: "birlik- te" or "müstah - zarlar". A hyphen
# before "ve" and the like, or a list of them, stands for a shared ending.
CUT_WORD = re.compile(
    r"([^\W\d_]*[a-zçğıöşü])( ?- )"
    r"(?!(?:ve|veya|ya da|ile)\b)([a-zçğıöşü][^\W\d_]*+)(?!-)",
)
# A word, with the hyphens inside it.
WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")


@dataclass
class Row:
    """A row of the tariff, with its wrapped lines."""

    code: str
    depth: int
    text: str
    place: str


@dataclass
class Chapter:
    """What one sheet says."""

    nodes: list[dict] = field(default_factory=list)
    # The words that were put back together, to be looked over.
    joins: list[str] = field(default_factory=list)


def read_rows(rows: list[list], where: str) -> list[Row]:
    found: list[Row] = []
    # Set on a row that is not of the tree: its wrapped lines go with it.
    skipping = False
    for number, cells in enumerate(rows, start=1):
        cells = [*cells, "", "", "", ""][:4]  # noqa: PLW2901
        if is_heading([cell_text(value) for value in cells]):
            continue
        code = re.sub(r" +", ".", cell_text(cells[0])).rstrip(".")
        text = str(cells[1])
        dashes = DASHES.match(text)
        # Titles stand above the first position.
        if not found and not (ANY_CODE.fullmatch(code) or dashes):
            continue
        # A deleted position is shown in brackets.
        if code.startswith(("[", "(")) or (
            not code and (SUB_CHAPTER.match(text) or FOOTNOTE.match(text))
        ):
            skipping = True
        elif code or dashes:
            skipping = False
            depth = dashes[1].count("-") if dashes else 0
            body = text[dashes.end() :] if dashes else text
            found.append(Row(code, depth, body, f"{where} row {number}"))
        elif text.strip() and not skipping:
            found[-1].text += " " + text
    return found


def words_of(names: Iterable[str]) -> set[str]:
    return {word for name in names for word in WORD.findall(name)}


def name_of(text: str, known: set[str], joins: list[str]) -> str:
    """One line of single spaces, with the cut words put back together.

    ``known`` are the words of last year's names. A spaced hyphen may also divide
    two words, so it is closed only if the result is one of them.
    """

    def join(match: re.Match) -> str:
        first, hyphen, second = match.groups()
        whole, hyphenated = first + second, f"{first}-{second}"
        if hyphen == " - ":
            if whole not in known:
                return match[0]
        # "-alkol- fenoller" is one chain of hyphens.
        elif (
            hyphenated in known
            or len(first) == 1
            or match.string[match.start() - 1 : match.start()] == "-"
        ):
            whole = hyphenated
        joins.append(whole)
        return whole

    return CUT_WORD.sub(join, " ".join(text.split()))


def node(code: str, name: str, kind: str) -> dict:
    data = {
        "code": code,
        "name": name,
        "node_type": kind,
        "description_detail": None,
        "is_leaf": kind == "GTIP",
    }
    return {"data": data, "children": []}


def _kind_of(written: str) -> tuple[str | None, str]:
    """``(node_type, Kod)``; no type for what cannot be read."""
    for pattern, kind in KINDS:
        if pattern.fullmatch(written):
            return kind, written.replace(".", "")
    if not written or GROUPING_CODE.fullmatch(written):
        return "HEADING", ""
    return None, ""


def read_chapter(
    rows: list[list],
    chapter: str,
    where: str,
    errors: list[str],
    known: set[str],
) -> Chapter:
    """The rows under the Fasıl, as the tree file holds them."""
    result = Chapter()
    # (depth, node) of the rows that may still take children.
    open_rows: list[tuple[int, dict]] = []
    last = ""
    for row in read_rows(rows, where):
        kind, code = _kind_of(row.code)
        if kind is None:
            errors.append(f"{row.place}: unreadable code {row.code!r}.")
            continue
        if code:
            if not code.startswith(chapter):
                errors.append(f"{row.place}: {row.code} is not of chapter {chapter}.")
            if code <= last:
                errors.append(f"{row.place}: {row.code} is out of order or twice.")
            last = code
        name = name_of(row.text, known, result.joins)
        if not name:
            errors.append(f"{row.place}: a row without a name.")
        item = node(code, name, kind)
        while open_rows and open_rows[-1][0] >= row.depth:
            open_rows.pop()
        parent = open_rows[-1][1]["children"] if open_rows else result.nodes
        parent.append(item)
        if kind != "GTIP":
            open_rows.append((row.depth, item))
    result.nodes = _split_headers(result.nodes)
    _check_groups(result.nodes, where, errors)
    return result


def _split_headers(nodes: list[dict]) -> list[dict]:
    """A GTİP ending in 00 whose next siblings share its first ten digits only
    heads their split: it becomes a Gruplama Satırı over them."""
    nodes = [{**n, "children": _split_headers(n["children"])} for n in nodes]
    found, start = [], 0
    while start < len(nodes):
        data = nodes[start]["data"]
        end = start + 1
        if data["node_type"] == "GTIP" and data["code"].endswith("00"):
            while (
                end < len(nodes)
                and nodes[end]["data"]["node_type"] == "GTIP"
                and nodes[end]["data"]["code"][:10] == data["code"][:10]
            ):
                end += 1
        if end > start + 1:
            header = node("", data["name"], "HEADING")
            header["children"] = nodes[start + 1 : end]
            found.append(header)
        else:
            found.append(nodes[start])
        start = end
    return found


def _check_groups(nodes: list[dict], where: str, errors: list[str]) -> None:
    for item in nodes:
        data, children = item["data"], item["children"]
        if not data["code"] and not children:
            errors.append(f"{where}: {data['name']!r} groups no row.")
        data["is_leaf"] = not children
        _check_groups(children, where, errors)
