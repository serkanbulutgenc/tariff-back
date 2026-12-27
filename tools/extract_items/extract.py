"""Put the chapter sheets and the notes into one items file."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING

from .chapters import read_chapter
from .notes import lines_of
from .notes import markdown_of
from .notes import split_parts
from .workbooks import shown_rows
from .workbooks import value_rows

if TYPE_CHECKING:
    from pathlib import Path

COLUMNS = ("code", "section_no", "unit", "limit", "description")
# "01 fasıl 2026.xls", "55_fasil_2026.xlsx"
CHAPTER_FILE = re.compile(r"(\d\d)[ _].*\.xlsx?")
# "Fasıl 1.xls"
NOTES_FILE = re.compile(r"Fasıl (\d+)\.xls")
# Special codes for statistics; it has no notes.
NO_NOTES = {"99"}


class ExtractError(Exception):
    """Something in the sources cannot be read with certainty."""


@dataclass
class Tree:
    """What of the tariff tree the sources are compared with."""

    # Bölüm No -> its Fasıl codes, in order.
    sections: dict[int, list[str]] = field(default_factory=dict)
    gtips: set[str] = field(default_factory=set)
    # Fasıllar with nothing under them (77 is reserved); they need no files.
    empty: set[str] = field(default_factory=set)

    @property
    def chapters(self) -> list[str]:
        return sorted(code for codes in self.sections.values() for code in codes)


def read_tree(path: Path) -> Tree:
    tree = Tree()

    def walk(node: dict) -> None:
        data = node["data"]
        if data["node_type"] == "GTIP":
            tree.gtips.add(data["code"])
        for child in node.get("children") or []:
            walk(child)

    for section in json.loads(path.read_text(encoding="utf-8"))["tariffs"]:
        tree.sections[int(section["data"]["code"])] = [
            child["data"]["code"] for child in section["children"]
        ]
        walk(section)
        tree.empty.update(
            child["data"]["code"]
            for child in section["children"]
            if not child.get("children")
        )
    return tree


def folder_of(source: Path, ending: str) -> Path:
    found = [path for path in source.glob(f"*{ending}") if path.is_dir()]
    if len(found) != 1:
        msg = f"{source} must hold one folder named '… {ending}'."
        raise ExtractError(msg)
    return found[0]


def files_of(folder: Path, pattern: re.Pattern) -> dict[str, list[Path]]:
    """``{two-digit chapter: its files}``."""
    files: dict[str, list[Path]] = {}
    for path in sorted(folder.iterdir()):
        if match := pattern.fullmatch(path.name):
            files.setdefault(f"{int(match[1]):02d}", []).append(path)
    return files


def read_gtips(folder: Path, tree: Tree, errors: list[str]) -> dict:
    """``{code: (unit, limit)}`` of every chapter sheet."""
    files = files_of(folder, CHAPTER_FILE)
    errors += [
        f"No sheet for chapter {chapter}."
        for chapter in tree.chapters
        if chapter not in files and chapter not in tree.empty
    ]
    gtips: dict[str, tuple[str, str]] = {}
    for chapter, paths in files.items():
        readings = [
            read_chapter(value_rows(path), chapter, path.name, errors) for path in paths
        ]
        # Two files for one chapter are fine only if they say the same.
        if any(reading != readings[0] for reading in readings):
            names = ", ".join(path.name for path in paths)
            errors.append(f"Chapter {chapter}: these files disagree: {names}.")
        gtips.update(readings[0])
    return gtips


def read_notes(folder: Path, tree: Tree, errors: list[str]) -> tuple[dict, dict]:
    """The Açıklama of the Bölümler and of the Fasıllar, for those with notes."""
    files = files_of(folder, NOTES_FILE)
    first_of = {codes[0]: number for number, codes in tree.sections.items()}
    sections: dict[int, str] = {}
    chapters: dict[str, str] = {}
    for chapter in tree.chapters:
        if chapter not in files:
            if chapter not in NO_NOTES | tree.empty:
                errors.append(f"No notes file for chapter {chapter}.")
            continue
        path = files[chapter][0]
        number = first_of.get(chapter)
        section_part, chapter_part = split_parts(
            lines_of(shown_rows(path)),
            number,
            path.name,
            errors,
        )
        if number and (text := markdown_of(section_part, path.name, errors)):
            sections[number] = text
        if text := markdown_of(chapter_part, path.name, errors):
            chapters[chapter] = text
    return sections, chapters


def extract(source: Path, tree_file: Path, out: Path) -> str:
    """Write ``out`` and return the summary. Nothing is written on any error."""
    errors: list[str] = []
    tree = read_tree(tree_file)
    gtips = read_gtips(folder_of(source, "TGTC"), tree, errors)
    sections, chapters = read_notes(folder_of(source, "FASIL NOTLARI"), tree, errors)
    if errors:
        raise ExtractError("\n".join(errors))
    rows = [("", number, "", "", text) for number, text in sorted(sections.items())]
    rows += [(code, "", "", "", text) for code, text in sorted(chapters.items())]
    rows += [
        (code, "", unit, limit, "")
        for code, (unit, limit) in sorted(gtips.items())
        if unit or limit
    ]
    with out.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return summary(tree, gtips, sections, chapters, out)


def summary(
    tree: Tree,
    gtips: dict,
    sections: dict,
    chapters: dict,
    out: Path,
) -> str:
    units = Counter(unit or "(empty)" for unit, _ in gtips.values())
    values = list(gtips.values())
    lines = [
        (
            f"GTİP codes in the chapter files: {len(gtips)}; in the tree: "
            f"{len(tree.gtips)}."
        ),
        (
            f"Neither unit nor limit: {values.count(('', ''))}; unit only: "
            f"{sum(bool(u) and not v for u, v in values)}; limit only: "
            f"{sum(bool(v) and not u for u, v in values)}."
        ),
        "Per unit (- is Birim yok): "
        + ", ".join(f"{unit} {count}" for unit, count in units.most_common()),
        f"Açıklama: {len(sections)} Bölüm, {len(chapters)} Fasıl.",
        _listed("Bölüm without notes", set(tree.sections) - set(sections)),
        _listed("Fasıl without notes", set(tree.chapters) - set(chapters)),
        _listed("In the files, not in the tree", gtips.keys() - tree.gtips),
        _listed("In the tree, not in the files", tree.gtips - gtips.keys()),
        f"{out}: {out.stat().st_size} bytes.",
    ]
    return "\n".join(lines)


def _listed(title: str, found: set) -> str:
    return f"{title} ({len(found)}): {', '.join(map(str, sorted(found)))}"
