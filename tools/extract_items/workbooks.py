"""Read the first sheet of an Excel file, whatever its name says it is.

The other sheets of the source files are stale copies.
"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

import openpyxl
import xlrd

if TYPE_CHECKING:
    from pathlib import Path

# An .xlsx file is a zip archive; some of them are named .xls.
ZIP_MAGIC = b"PK"
SUPERSCRIPT = str.maketrans("0123456789+-ˉ()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁽⁾ⁿ")
SUBSCRIPT = str.maketrans("0123456789+-()", "₀₁₂₃₄₅₆₇₈₉₊₋₍₎")


def value_rows(path: Path) -> list[list]:
    """The cells' values; an empty cell is ""."""
    content = path.read_bytes()
    if content.startswith(ZIP_MAGIC):
        book = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        return [
            ["" if value is None else value for value in row]
            for row in book.worksheets[0].iter_rows(values_only=True)
        ]
    sheet = xlrd.open_workbook(file_contents=content).sheet_by_index(0)
    return [sheet.row_values(index) for index in range(sheet.nrows)]


def shown_rows(path: Path) -> list[list[str]]:
    """The cells as Excel shows them: percentages, superscripts and subscripts.

    For the notes, which are all in the old format.
    """
    book = xlrd.open_workbook(path, formatting_info=True)
    sheet = book.sheet_by_index(0)
    return [
        [_shown(book, sheet, row, column) for column in range(sheet.ncols)]
        for row in range(sheet.nrows)
    ]


def _shown(book, sheet, row: int, column: int) -> str:
    value = sheet.cell_value(row, column)
    style = book.xf_list[sheet.cell_xf_index(row, column)]
    if sheet.cell_type(row, column) == xlrd.XL_CELL_NUMBER:
        return _number(value, book.format_map[style.format_key].format_str)
    text = str(value)
    # A cell may be raised or lowered as a whole, or only some runs of it.
    runs = [(0, style.font_index), *sheet.rich_text_runlist_map.get((row, column), [])]
    ends = [start for start, _ in runs[1:]] + [len(text)]
    parts = []
    for (start, font), end in zip(runs, ends, strict=True):
        part = text[start:end]
        escapement = book.font_list[font].escapement
        if escapement == 1:
            part = part.translate(SUPERSCRIPT)
        elif escapement == 2:  # noqa: PLR2004 - Excel's code for subscript
            part = part.translate(SUBSCRIPT)
        parts.append(part)
    return "".join(parts)


def _number(value: float, number_format: str) -> str:
    """With a decimal comma, and as a percentage if the cell is formatted as one."""
    if number_format.endswith("%"):
        decimals = len(number_format[:-1].partition(".")[2])
        return "%" + f"{value * 100:.{decimals}f}".replace(".", ",")
    if value == int(value):
        return str(int(value))
    return str(value).replace(".", ",")
