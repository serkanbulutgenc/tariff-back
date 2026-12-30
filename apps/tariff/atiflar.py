"""Atıflar: mentions of a Bölüm or a coded node in an Açıklama or a Yazı
(tariff-infra#195).

The site turns them into links as it draws a text; nothing is written to the
text. The front end finds them with the same rules (``src/lib/atif.ts`` there);
``tests/fixtures/atif_cases.json`` holds the cases both must agree on. Where a
mention leads is decided here only.
"""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING
from typing import NamedTuple

from .models import Level
from .models import Node

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .models import Edition

MAX_CODE_LENGTH = 12
SECTION_COUNT = 21
# A Pozisyon and longer; below this there is no falling back to a parent.
PARENT_FROM = 6


class Mention(NamedTuple):
    # "code", "chapter" or "section".
    kind: str
    # Digits: the Kod, or the Bölüm No.
    value: str
    start: int
    end: int


LETTER = r"[^\W\d_]"
# White space within a paragraph: at most one line break.
SPACE = r"(?:[^\S\n]+(?:\n[^\S\n]*)?|\n[^\S\n]*)"
GAP = rf"(?:{SPACE})?"
SUFFIX = rf"(?:inci|ıncı|üncü|uncu|nci|ncı|ncü|ncu)(?!{LETTER})"
ORDINAL = rf"(?:{GAP}\\?\.|{GAP}['’]?{GAP}{SUFFIX})"
SEPARATOR = (
    rf"(?:{GAP},{GAP}(?:(?:veya|ve){SPACE})?"
    rf"|{SPACE}(?:veya|ve|ila|ilâ|ile){SPACE}"
    rf"|{GAP}-{GAP})"
)
ENDING = rf"{LETTER}*(?:['’]{LETTER}+)?"

# `33.04`, `0201.10`, `0204.22.30.00`.
DOTTED = re.compile(
    r"(?<![\d.%\\])(?:\d{4}\.\d{2}(?:\.\d{2}){0,3}|\d{2}\.\d{2})(?!\d|\.\d)",
)

# A number after "Fasıl" that is not the number of a note or an ordinal.
CHAPTER_NUMBER = (
    rf"\d{{1,2}}(?!\d|[.,]\d|{LETTER}"
    rf"|{GAP}(?:no|nolu|numaralı)(?!{LETTER})"
    rf"|\.{GAP}(?:no|nolu|not)(?!{LETTER})"
    rf"|{GAP}['’]?{GAP}{SUFFIX}"
    rf"|{GAP}\({GAP}{LETTER}{GAP}\))"
)
# "Fasıl 39", "Fasıl 39, 40 veya 63".
CHAPTER_AFTER = re.compile(
    rf"(?<![^\W_])(?P<head>(?:[Ff]asıl(?:lar)?|FASIL(?:LAR)?){SPACE})"
    rf"(?P<list>{CHAPTER_NUMBER}(?:{SEPARATOR}{CHAPTER_NUMBER})*)",
)
# "16 ncı fasılda", "2 nci veya 3 üncü Fasıllarda", "4 üncü Faslın".
CHAPTER_BEFORE = re.compile(
    r"(?<![\d.,%\\])(?<![^\W\d_])"
    rf"(?P<list>(?:\d{{1,2}}(?:{ORDINAL})?{SEPARATOR})*\d{{1,2}}{ORDINAL})"
    rf"(?P<word>{GAP}(?:[Ff]as[ıi]l|[Ff]asl[ıiae]|FASIL|FASL[Iİ]){ENDING})",
)
CHAPTER_ITEM = re.compile(rf"\d{{1,2}}(?:{ORDINAL})?")

ROMAN = r"[IVX]{1,5}"
SECTION_NUMBER = rf"(?:{ROMAN}|\d{{1,2}})(?:{ORDINAL})?"
# "XVI. Bölüm", "VI. veya VII. Bölümlerde", "16 ncı Bölüm".
SECTION_BEFORE = re.compile(
    r"(?<![^\W_])(?<![\d.,%\\])"
    rf"(?P<list>(?:{SECTION_NUMBER}{SEPARATOR})*{SECTION_NUMBER})"
    rf"(?P<word>{GAP}(?:[Bb]ölüm|BÖLÜM){ENDING})",
)
SECTION_ITEM = re.compile(rf"(?P<number>{ROMAN}|\d{{1,2}})(?P<ordinal>{ORDINAL})?")
# "Bölüm XVI".
SECTION_AFTER = re.compile(
    rf"(?<![^\W_])(?:Bölüm|BÖLÜM)[^\S\n]+(?P<number>{ROMAN})(?![^\W_])",
)

ROMAN_VALUES = {"I": 1, "V": 5, "X": 10}


def _roman(text: str) -> int:
    total = 0
    for index, letter in enumerate(text):
        value = ROMAN_VALUES[letter]
        following = ROMAN_VALUES.get(text[index + 1 : index + 2], 0)
        total += -value if value < following else value
    return total


def _chapters(text: str) -> Iterable[Mention]:
    for match in CHAPTER_AFTER.finditer(text):
        start = match.start("list")
        for index, item in enumerate(re.finditer(r"\d{1,2}", match["list"])):
            # The first link takes the word with it: "Fasıl 39".
            begin = match.start() if index == 0 else start + item.start()
            yield Mention("chapter", item[0], begin, start + item.end())
    for match in CHAPTER_BEFORE.finditer(text):
        # "Not 4. Fasıl 39" is about 39, not 4; "59. Fasıl 5 no.lu" is about 59.
        word = match.start("word") + len(match["word"]) - len(match["word"].lstrip())
        if match["list"].endswith(".") and CHAPTER_AFTER.match(text, word):
            continue
        start = match.start("list")
        items = list(CHAPTER_ITEM.finditer(match["list"]))
        for item in items:
            end = match.end() if item is items[-1] else start + item.end()
            number = re.match(r"\d+", item[0])[0]
            yield Mention("chapter", number, start + item.start(), end)


def _sections(text: str) -> Iterable[Mention]:
    for match in SECTION_BEFORE.finditer(text):
        start = match.start("list")
        capital = match["word"].lstrip()[0] == "B"
        items = list(SECTION_ITEM.finditer(match["list"]))
        for item in items:
            number = item["number"]
            if number.isdigit():
                # "3 bölümden" counts parts; a Bölüm is "16 ncı Bölüm".
                if not (capital and items[-1]["ordinal"]):
                    continue
                value = int(number)
            else:
                value = _roman(number)
            end = match.end() if item is items[-1] else start + item.end()
            yield Mention("section", str(value), start + item.start(), end)
    for match in SECTION_AFTER.finditer(text):
        value = _roman(match["number"])
        yield Mention("section", str(value), match.start(), match.end())


def _in_range(mention: Mention) -> bool:
    if mention.kind == "chapter":
        return int(mention.value) > 0
    if mention.kind == "section":
        return 0 < int(mention.value) <= SECTION_COUNT
    return True


def find(text: str) -> list[Mention]:
    """The mentions of a plain run of text, in order, none overlapping."""
    found = [
        Mention("code", match[0].replace(".", ""), match.start(), match.end())
        for match in DOTTED.finditer(text)
    ]
    found += _chapters(text)
    found += _sections(text)
    result: list[Mention] = []
    end = 0
    for mention in sorted(found, key=lambda m: (m.start, -m.end)):
        if mention.start >= end and _in_range(mention):
            value = mention.value
            if mention.kind == "chapter":
                value = value.zfill(2)
            result.append(mention._replace(value=value))
            end = mention.end
    return result


# What of a Markdown source is not running text.
NOT_TEXT = re.compile(
    r"""
      ^[ \t]*(?P<fence>```+|~~~+).*?(?:^[ \t]*(?P=fence)[ \t]*$|\Z)  # fenced code
    | (?P<ticks>`+).+?(?P=ticks)                                     # inline code
    | !?\[(?:\\.|[^\[\]\\])*\](?:\([^)\n]*\)|\[[^\]\n]*\])           # links, images
    | ^[ \t]*\[[^\]\n]+\]:[^\n]*$                                    # definitions
    | <[^<>\n]*>                                                     # HTML, autolinks
    | https?://\S+
    | ^[ \t]*:::[^\n]*$                                              # block fences
    | ^[ \t>]*\d{1,9}[.)](?=[ \t])                                   # list numbers
    """,
    re.MULTILINE | re.DOTALL | re.VERBOSE,
)


# A character reference; written inside a mention, it turns the link off.
REFERENCE = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")


def find_in_markdown(source: str) -> list[Mention]:
    """The mentions of a Markdown text; positions are those of ``source``."""
    masked = NOT_TEXT.sub(lambda m: "\x00" * len(m[0]), source)
    # Read as the front end reads it, references decoded, so that a turned-off
    # number does not take the rest of its list with it.
    characters: list[str] = []
    # Where each of those characters starts in the source.
    starts: list[int] = []
    referenced: set[int] = set()
    position = 0
    for match in REFERENCE.finditer(masked):
        decoded = html.unescape(match[0])
        if len(decoded) != 1:
            continue
        characters += masked[position : match.start()]
        starts += range(position, match.start())
        referenced.add(len(characters))
        characters.append(decoded)
        starts.append(match.start())
        position = match.end()
    characters += masked[position:]
    starts += range(position, len(masked) + 1)
    return [
        mention._replace(start=starts[mention.start], end=starts[mention.end])
        for mention in find("".join(characters))
        if referenced.isdisjoint(range(mention.start, mention.end))
    ]


def _candidates(code: str) -> list[str]:
    """The Kods that may stand for ``code``, the best first."""
    found = [code]
    # Padded with zeros: an unsplit Pozisyon is filed as its Alt Pozisyon.
    if len(code) == 4:  # noqa: PLR2004
        found.append(code + "00")
    if 4 <= len(code) < MAX_CODE_LENGTH:  # noqa: PLR2004
        found.append(code.ljust(MAX_CODE_LENGTH, "0"))
    if len(code) >= PARENT_FROM:
        for length in range(len(code) - 2, 1, -2):
            found.append(code[:length])
            if length == 4:  # noqa: PLR2004
                found.append(code[:length] + "00")
    return found


class Target(NamedTuple):
    code: str
    name: str
    # The coded and grouping ancestors, from the top: with the name, "Tam tanım".
    parents: list[str]


def resolve_codes(edition: Edition, codes: Iterable[str]) -> dict[str, Target]:
    """Where each of ``codes`` leads in ``edition``; one with no target is absent."""
    wanted = {code: _candidates(code) for code in codes}
    nodes = {
        node.code: node
        for node in edition.nodes.filter(
            code__in={c for options in wanted.values() for c in options},
        )
    }
    hits = {}
    for code, options in wanted.items():
        hit = next((nodes[c] for c in options if c in nodes), None)
        if hit:
            hits[code] = hit

    def above(node: Node) -> list[str]:
        step = Node.steplen
        return [node.path[:end] for end in range(step, len(node.path), step)]

    ancestors = dict(
        Node.objects.filter(path__in={p for n in hits.values() for p in above(n)})
        .exclude(level=Level.SECTION)
        .values_list("path", "name"),
    )
    return {
        code: Target(
            node.code,
            node.name,
            [ancestors[p] for p in above(node) if p in ancestors],
        )
        for code, node in hits.items()
    }


def resolve_sections(edition: Edition, numbers: Iterable[int]) -> dict[int, str]:
    """The names of the Bölümler of ``numbers`` that ``edition`` has."""
    rows = edition.nodes.filter(section_no__in=set(numbers))
    return dict(rows.values_list("section_no", "name"))
