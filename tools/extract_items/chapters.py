"""Each GTİP's unit and 474 limit, from a chapter sheet of the tariff.

The columns are: code, eşya name, Ölçü Birimi, Kanuni Vergi Haddi. A long name
wraps onto rows without a code, and the two values are often on one of those.
"""

from __future__ import annotations

import re
from decimal import Decimal
from decimal import InvalidOperation

GTIP = re.compile(r"\d{4}\.\d\d\.\d\d\.\d\d\.\d\d")
# The items file's limit, as apps.tariff.items reads it.
LIMIT = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3})?")
# A deeper dash is a list inside a wrapped name, not a new row of the tariff.
NEW_ROW = re.compile(r" {0,3}-")
# The file's spelling of each unit ("-" is "Birim yok"), by the spellings in the
# sheets and in "ölçü birimleri.xls", without spaces, the "(1)"
# footnote mark and capitals. The tests hold the values to the model's list.
UNITS = {
    "-": "-",
    "adet": "Adet",
    "p/st": "Adet",
    "100adet": "100 Adet",
    "100p/st": "100 Adet",
    "1000adet": "1000 Adet",
    "1000ad": "1000 Adet",
    "1000p/st": "1000 Adet",
    "çift": "Çift",
    "p/a": "Çift",
    "baş": "Baş",
    "hücreadet": "Hücre adedi",
    "ce/el": "Hücre adedi",
    "m": "Metre",
    "metre": "Metre",
    "m2": "m2",
    "m3": "m3",
    "1000m3": "1000 m3",
    "l": "Litre",
    "litre": "Litre",
    "ltalk.%100": "Litre saf alkol (%100)",
    "lalc.%100": "Litre saf alkol (%100)",
    "g": "Gram",
    "gr": "Gram",
    "gram": "Gram",
    "karat": "Karat",
    "c/k": "Karat",
    "gif/s": "Gram fissile izotop",
    "kgn": "Kg N",
    "kgk2o": "Kg K2O",
    "kgkoh": "Kg KOH",
    "kgnaoh": "Kg NaOH",
    "kgp2o5": "Kg P2O5",
    "kgh2o2": "Kg H2O2",
    "kgu": "Kg U",
    "kgmet.am": "Kg metil amin",
    "kg%90sdt": "Kg %90 kuru ürün",
    "kg-neteda": "Kg net kurutulmuş ağırlık",
    "kg/neteda": "Kg net kurutulmuş ağırlık",
    "kgc5h14cino": "Kg kolin klorür",
    "1000kwh": "1000 kWh",
    "1000kws": "1000 kWh",
    "tj": "TJ",
    "gt": "GT",
    "ct/l": "ct/l",
    "ct/i": "ct/l",
    "tco2": "t CO2",
    "t.co2": "t CO2",
}


def unit_of(text: str) -> str | None:
    """The unit a cell spells, as the items file writes it; None if unknown."""
    key = text.replace("(1)", "").replace("³", "3").replace("²", "2")
    key = "".join(key.split()).casefold().rstrip(".")
    return UNITS.get(key)


def limit_of(value: object) -> str | None:
    """The limit as the items file writes it; None if it is not one."""
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    text = f"{number:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text if LIMIT.fullmatch(text) else None


def cell_text(value: object) -> str:
    """A cell without the spaces around it; a whole number without ".0"."""
    if isinstance(value, float) and value == int(value):
        value = int(value)
    return str(value).strip()


def is_heading(cells: list[str]) -> bool:
    """A column heading, repeated on later pages."""
    code, name, unit, limit = cells
    return (
        code.startswith("POZİSYON")
        or unit in ("ÖLÇÜ", "BİRİMİ")
        or "BİRİMİ" in unit
        or "VERGİ" in limit
        or (code, name) == ("1", "2")
    )


def read_chapter(
    rows: list[list],
    chapter: str,
    where: str,
    errors: list[str],
) -> dict[str, tuple[str, str]]:
    """``{code: (unit, limit)}``, each as the items file writes it or ""."""
    cells_of: dict[str, list] = {}
    current: list | None = None
    for number, row in enumerate(rows, start=1):
        row = [*row, "", "", "", ""][:4]  # noqa: PLW2901
        cells = [cell_text(value) for value in row]
        if is_heading(cells):
            continue
        place = f"{where} row {number}"
        code = re.sub(r" +", ".", cells[0]).rstrip(".")
        values = cells[2:]
        if GTIP.fullmatch(code):
            digits = code.replace(".", "")
            if not digits.startswith(chapter):
                errors.append(f"{place}: {code} is not of chapter {chapter}.")
            if digits in cells_of:
                errors.append(f"{place}: {code} is listed twice.")
            current = cells_of[digits] = list(values)
            continue
        if code or NEW_ROW.match(str(row[1])):
            current = None
            # Nine or more digits are a mistyped GTİP, which must not be lost.
            digits = code.replace(".", "")
            if digits.isdigit() and len(digits) > 8:  # noqa: PLR2004
                errors.append(f"{place}: unreadable code {code!r}.")
        if any(values):
            _continue(current, values, place, errors)
    return {
        code: _values(code, unit, limit, where, errors)
        for code, (unit, limit) in cells_of.items()
    }


def _continue(
    current: list | None,
    values: list[str],
    place: str,
    errors: list[str],
) -> None:
    """Take the unit and limit of a wrapped row into its GTİP's."""
    if current is None:
        errors.append(f"{place}: a unit or limit that belongs to no GTİP.")
    elif any(new and old for new, old in zip(values, current, strict=True)):
        errors.append(f"{place}: a second unit or limit for one GTİP.")
    else:
        current[:] = [old or new for old, new in zip(current, values, strict=True)]


def _values(
    code: str,
    unit: str,
    limit: str,
    where: str,
    errors: list[str],
) -> tuple[str, str]:
    written_unit = written_limit = ""
    if unit:
        found = unit_of(unit)
        if found is None:
            errors.append(f"{where}: {code}: unknown unit {unit!r}.")
        else:
            written_unit = found
    if limit:
        written_limit = limit_of(limit)
        if written_limit is None:
            errors.append(f"{where}: {code}: unreadable limit {limit!r}.")
            written_limit = ""
    return written_unit, written_limit
