"""The Fasıl and Bölüm notes, from a sheet of hard-wrapped lines to markdown.

The sheets lay text out with leading spaces, which markdown reads as code. Here a
paragraph is one line with no indent. The official numbering is kept as written
(escaped, so that no renderer renumbers it) and tables become GFM tables.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FASIL = re.compile(r"FAS[Iİ]L\s+[0-9l]+")  # one file writes "FASIL l7"
BOLUM = re.compile(r"BÖLÜM\s+([IVX]+)")
# "Notlar", "Ek Not:", "Alt Pozisyon Notu", alone on a line.
HEADING = re.compile(r"(?:(?:Alt [Pp]ozisyon|Ek) )?[Nn]ot(?:u|lar|ları)? ?:?")
# A cell that only numbers the text in the column beside it.
CELL_MARKER = re.compile(r"\d{1,2}\.|\(\w{1,3}\)|-")
# A numbered or bulleted item: "1.", "(a)", "(ij)", "a)", "-".
MARKER = re.compile(
    r"(?P<number>\d{1,2} ?\.(?!\d))"
    r"|\((?:\d{1,2}|\w|ij|[ivx]+|[IVX]+) ?\)(?=\s|$|[A-ZÇĞİÖŞÜ0-9])"
    r"|[a-z]\)(?=\s)|-(?=\s|[^\W\d])",
)
# What follows a marker when it is a reference that wrapped onto a new line.
REFERENCE = re.compile(r"\s*(?:ve |veya |ila |bend|numaral|şık|fıkra|nolu |no\.)")
NUMBER_REFERENCE = re.compile(r"\s*(?:[Ff]as[ıi]?l|[Bb]ölüm|notu)")
# A row of a table drawn with spaces: a label, then six or more numbers.
SPACED_ROW = re.compile(
    r"\s*(?P<label>\D.*?)\s{2,}(?P<values>\d[\d,]*(?:\s+\d[\d,]*){5,})"
    r"(?P<tail>\s+ve üzeri)?\s*",
)
# A list of amounts under a dash, one to a line and with no marker of its own.
AMOUNT = re.compile(r"% ?\d")
AMOUNT_BEFORE = ("; veya", " ve", ";")
# A line this much shorter than the sheet's widest, beyond the next word, was
# ended on purpose.
SLACK = 10
ROMAN = ("I", "V", "X")
# Left of this indent and this long, column A is covered by the text in column B.
HIDDEN_INDENT = 12
HIDDEN_LENGTH = 50
# A degree sign that floats in a far column, away from the text it belongs to.
STRAY = "º"


@dataclass
class Line:
    text: str


@dataclass
class TableRow:
    cells: dict[int, str]


BLANK = Line("")
# Stands for a line break inside a paragraph until the text is escaped.
BREAK = "\x00"


def roman(number: int) -> str:
    tens, ones = divmod(number, 10)
    units = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX")
    return ROMAN[2] * tens + units[ones]


def lines_of(rows: list[list[str]]) -> list[Line | TableRow]:
    """One line or table row for each row of the sheet."""
    lines: list[Line | TableRow] = [_line(row) for row in rows]
    # A lone row with two cells is wrapped text, not a table.
    tables = [index for index, line in enumerate(lines) if isinstance(line, TableRow)]
    for index in tables:
        if not any(
            isinstance(lines[other], TableRow)
            for other in (_neighbour(lines, index, -1), _neighbour(lines, index, 1))
            if other is not None
        ):
            lines[index] = Line(" ".join(lines[index].cells.values()))
    return lines


def _neighbour(lines: list, index: int, step: int) -> int | None:
    """The next row with something on it."""
    index += step
    while 0 <= index < len(lines):
        if lines[index] != BLANK:
            return index
        index += step
    return None


def _line(row: list[str]) -> Line | TableRow:
    cells = {
        column: value.replace("\xa0", " ").rstrip()
        for column, value in enumerate(row)
        if value.strip() and value.strip() != STRAY
    }
    if not cells:
        return BLANK
    if len(cells) == 1:
        text = next(iter(cells.values()))
        if spaced := SPACED_ROW.fullmatch(text):
            values = spaced["values"].split()
            values[-1] += spaced["tail"] or ""
            return TableRow(dict(enumerate([spaced["label"], *values])))
        return Line(text)
    first = cells.get(0, "")
    if CELL_MARKER.fullmatch(first.strip()):
        return Line(" ".join(cells.values()))
    if (
        1 in cells
        and len(first) - len(first.lstrip()) >= HIDDEN_INDENT
        and len(first.strip()) > HIDDEN_LENGTH
    ):
        del cells[0]
        return Line(" ".join(cells.values()))
    return TableRow({column: value.strip() for column, value in cells.items()})


def split_parts(
    lines: list,
    section_no: int | None,
    where: str,
    errors: list[str],
) -> tuple[list, list]:
    """``(Bölüm part, Fasıl part)``, each without its "BÖLÜM"/"FASIL" line.

    ``section_no`` is set for a Bölüm's first Fasıl, whose file starts with the
    Bölüm's own notes.
    """
    texts = [line.text.strip() if isinstance(line, Line) else "" for line in lines]
    first = next((index for index, text in enumerate(texts) if text), 0)
    start = next(
        (index for index, text in enumerate(texts) if FASIL.fullmatch(text)),
        None,
    )
    heading = BOLUM.fullmatch(texts[first]) if texts else None
    if section_no is None:
        if start != first:
            errors.append(f"{where}: it must start with its FASIL line.")
            return [], []
        return [], lines[start + 1 :]
    if start is None or not heading or heading[1] != roman(section_no):
        errors.append(
            f"{where}: it must hold BÖLÜM {roman(section_no)}, then its FASIL line.",
        )
        return [], []
    return lines[first + 1 : start], lines[start + 1 :]


def markdown_of(part: list, where: str, errors: list[str]) -> str:
    """The notes of a part; "" if it holds only the title."""
    begin = next(
        (
            index
            for index, line in enumerate(part)
            if isinstance(line, Line) and HEADING.fullmatch(_squeeze(line.text))
        ),
        len(part),
    )
    # What is left out is the title, which the tariff writes in capitals.
    errors.extend(
        f"{where}: text before the first 'Not' heading: {line}"
        for line in part[:begin]
        if not isinstance(line, Line) or any(char.islower() for char in line.text)
    )
    return "\n\n".join(_blocks(part[begin:]))


def _squeeze(text: str) -> str:
    return " ".join(text.split())


def _width(lines: list) -> int:
    """The length at which the sheet's text wraps: nearly its longest line."""
    lengths = sorted(
        len(line.text) for line in lines if isinstance(line, Line) and line.text
    )
    return lengths[int(len(lengths) * 0.95)] if lengths else 0


def _ended_on_purpose(previous: str, text: str, width: int) -> bool:
    """Whether a sentence stops short of the margin and a new one follows."""
    previous = previous.rstrip()
    # A code may open a sentence, but only a full stop says one ended before it.
    opens = text[0].isupper() and previous.endswith((".", ":", ";"))
    return (opens or (text[0].isdigit() and previous.endswith("."))) and width - len(
        previous,
    ) > len(text.split(maxsplit=1)[0]) + SLACK


def _new_paragraph(paragraph: list, previous: str, text: str, width: int) -> bool:
    """Whether ``text`` starts afresh; a listed amount only gets a line break."""
    if _starts_item(text, paragraph[-1]) or _ended_on_purpose(previous, text, width):
        return True
    if AMOUNT.match(text) and paragraph[-1].endswith(AMOUNT_BEFORE):
        paragraph[-1] += BREAK
    return False


def _blocks(lines: list) -> list[str]:
    blocks: list[str] = []
    paragraph: list[str] = []
    width = _width(lines)
    previous = ""
    table: list[dict[int, str]] = []

    def close_paragraph() -> None:
        if paragraph:
            blocks.append(_paragraph(paragraph))
            paragraph.clear()

    def close_table() -> None:
        if table:
            blocks.append(_table(table))
            table.clear()

    for line in lines:
        if isinstance(line, TableRow):
            close_paragraph()
            table.append(line.cells)
            continue
        text = _squeeze(line.text)
        if not text:
            close_paragraph()
            continue
        close_table()
        if HEADING.fullmatch(text):
            close_paragraph()
            blocks.append(f"### {text}")
            continue
        if paragraph and _new_paragraph(paragraph, previous, text, width):
            close_paragraph()
        paragraph.append(text)
        previous = line.text
    close_paragraph()
    close_table()
    return blocks


def _starts_item(text: str, previous: str) -> bool:
    """Whether a line that follows another without a blank opens a new item."""
    marker = MARKER.match(text)
    if not marker:
        return False
    if previous.endswith((".", ":", ";")):
        return True
    rest = text[marker.end() :]
    if REFERENCE.match(rest):
        return False
    return not (marker["number"] and NUMBER_REFERENCE.match(rest))


def _paragraph(lines: list[str]) -> str:
    text = lines[0]
    for line in lines[1:]:
        # A word cut at the end of a line keeps its hyphen and gets no space.
        cut = text.endswith(BREAK) or (text.endswith("-") and text[-2:-1].isalnum())
        text += line if cut else f" {line}"
    # A backslash at the end of a line is markdown's line break.
    text = _escape(text).replace(BREAK, "\\\n")
    if number := re.match(r"(\d+)( ?)([.)])(?!\d)", text):
        return f"{number[1]}{number[2]}\\{text[number.end() - 1 :]}"
    # A "-" followed by a space stays a bullet; any other would be read as markup.
    if text.startswith(("#", ">", "+", "=")) or re.match(r"-[- ]*$", text):
        return f"\\{text}"
    return text


def _escape(text: str) -> str:
    return re.sub(r"([\\`*_<~|])", r"\\\1", text)


def _table(rows: list[dict[int, str]]) -> str:
    columns = sorted({column for row in rows for column in row})
    written = [
        "| "
        + " | ".join(_escape(_squeeze(row.get(column, ""))) for column in columns)
        + " |"
        for row in rows
    ]
    written.insert(1, "|" + " --- |" * len(columns))
    return "\n".join(written)
