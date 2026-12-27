"""Put the chapter sheets under last year's Bölümler and Fasıllar.

The sheets do not say which Fasıl belongs to which Bölüm, and the names of both
are kept as they were: all of that comes from last year's tree.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from tools.extract_items.extract import CHAPTER_FILE
from tools.extract_items.extract import ExtractError
from tools.extract_items.extract import files_of
from tools.extract_items.extract import folder_of
from tools.extract_items.workbooks import value_rows

from .sheets import Chapter
from .sheets import read_chapter
from .sheets import words_of

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

YEAR = re.compile(r"20\d\d")
# What a symbol font leaves behind in a cell.
ODD = re.compile(r"£|\d ?o[CF]\b")


def chapters_of(tree: dict) -> Iterator[dict]:
    for section in tree["tariffs"]:
        yield from section["children"]


def gtips_of(nodes: list[dict]) -> Iterator[str]:
    for item in nodes:
        if item["data"]["node_type"] == "GTIP":
            yield item["data"]["code"]
        yield from gtips_of(item.get("children") or [])


def coded(nodes: list[dict], above: str = "") -> Iterator[tuple[str, str, str]]:
    """``(code, name, code of the nearest coded ancestor)``; Bölüm numbers are not
    Kodlar."""
    for item in nodes:
        data = item["data"]
        code = "" if data["node_type"] == "SECTION" else data["code"]
        if code:
            yield code, data["name"], above
        yield from coded(item.get("children") or [], code or above)


def astray(tree: dict) -> set[tuple[str, str]]:
    """The codes that do not start with the code above them."""
    return {
        (code, above)
        for code, _, above in coded(tree["tariffs"])
        if not code.startswith(above)
    }


def _sheet(
    number: str,
    paths: list[Path],
    errors: list[str],
    known: set[str],
) -> Chapter:
    readings = [
        read_chapter(value_rows(path), number, path.name, errors, known)
        for path in paths
    ]
    if any(reading.nodes != readings[0].nodes for reading in readings):
        names = ", ".join(path.name for path in paths)
        errors.append(f"Chapter {number}: these files disagree: {names}.")
    return readings[0]


def build(source: Path, last_tree: Path, out: Path) -> str:
    """Write ``out`` and return the summary. Nothing is written on any error."""
    last = json.loads(last_tree.read_text(encoding="utf-8-sig"))
    tree = json.loads(last_tree.read_text(encoding="utf-8-sig"))
    files = files_of(folder_of(source, "TGTC"), CHAPTER_FILE)
    errors: list[str] = []
    joins: list[str] = []
    words = words_of(name for _, name, _ in coded(last["tariffs"]))
    known = {chapter["data"]["code"] for chapter in chapters_of(last)}
    errors += [
        f"Chapter {number} has a sheet but is not in last year's tree."
        for number in sorted(files.keys() - known)
    ]
    for chapter in chapters_of(tree):
        number = chapter["data"]["code"]
        if number not in files:
            # A reserved Fasıl has nothing under it and no sheet.
            if chapter["children"]:
                errors.append(f"No sheet for chapter {number}.")
            continue
        sheet = _sheet(number, files[number], errors, words)
        chapter["children"] = sheet.nodes
        chapter["data"]["is_leaf"] = not sheet.nodes
        joins += sheet.joins
    if errors:
        raise ExtractError("\n".join(errors))
    out.write_text(json.dumps(tree, ensure_ascii=False), encoding="utf-8")
    return summary(last, tree, files, joins, out)


def summary(
    last: dict,
    tree: dict,
    files: dict[str, list[Path]],
    joins: list[str],
    out: Path,
) -> str:
    old_names = {code: name for code, name, _ in coded(last["tariffs"])}
    names = {code: name for code, name, _ in coded(tree["tariffs"])}
    total = len(set(gtips_of(tree["tariffs"])))
    before = len(set(gtips_of(last["tariffs"])))
    lines = [f"GTİP codes: {total}; last year: {before}."]
    # Every level: a mistyped Alt Pozisyon would import without a word.
    for title, found in (
        ("New", names.keys() - old_names.keys()),
        ("Gone", old_names.keys() - names.keys()),
    ):
        lines.append(f"{title} codes ({len(found)}):")
        lines += [
            f"  Fasıl {number}: {', '.join(codes)}"
            for number, codes in _by_chapter(found)
        ]
    stray = sorted(astray(tree) - astray(last))
    lines.append(f"Newly under a code they do not start with ({len(stray)}):")
    lines += [f"  {code} under {above}" for code, above in stray]
    changed = sorted(
        code
        for code in names.keys() & old_names.keys()
        if old_names[code] != names[code]
    )
    spaced = [c for c in changed if _bare(old_names[c]) == _bare(names[c])]
    lines.append(f"Names changed only in spacing: {len(spaced)}.")
    lines.append(f"Other changed names ({len(changed) - len(spaced)}):")
    lines += [
        f"  {code}: {old_names[code]} → {names[code]}"
        for code in changed
        if code not in spaced
    ]
    odd = sorted(code for code, name in names.items() if ODD.search(name))
    lines.append(
        f"Names with a garbled sign, as £ for ≤ or oC for °C ({len(odd)}): "
        f"{', '.join(odd)}",
    )
    lines.append(f"Words joined across lines ({len(joins)}): {', '.join(joins)}")
    # A hint only: a sheet that did not change keeps last year's name.
    years = {
        path.name: max(YEAR.findall(path.name), default="")
        for paths in files.values()
        for path in paths
    }
    newest = max(years.values(), default="")
    older = sorted(name for name, year in years.items() if year != newest)
    lines.append(f"Sheets not named {newest} ({len(older)}): {', '.join(older)}")
    lines.append(f"{out}: {out.stat().st_size} bytes.")
    return "\n".join(lines)


def _bare(name: str) -> str:
    return "".join(name.split())


def _by_chapter(codes: set[str]) -> list[tuple[str, list[str]]]:
    found: dict[str, list[str]] = {}
    for code in sorted(codes):
        found.setdefault(code[:2], []).append(code)
    return list(found.items())
