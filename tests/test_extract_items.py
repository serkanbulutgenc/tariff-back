"""The script that writes the items file from the Excel sources (tariff-infra#164).

Every sheet here is synthetic.
"""

import json

import openpyxl
import pytest
import xlwt
from django.core.management import call_command

from apps.tariff.items import parse_limit
from apps.tariff.models import Node
from apps.tariff.models import Unit
from tests.synthetic import TREE
from tools.extract_items.__main__ import main
from tools.extract_items.chapters import UNITS
from tools.extract_items.chapters import limit_of
from tools.extract_items.chapters import read_chapter
from tools.extract_items.chapters import unit_of
from tools.extract_items.notes import lines_of
from tools.extract_items.notes import markdown_of
from tools.extract_items.notes import roman
from tools.extract_items.notes import split_parts
from tools.extract_items.workbooks import shown_rows
from tools.extract_items.workbooks import value_rows

GTIP = "0101.21.00.00.00"
PAGE_HEADING = [
    ["", "", "ÖLÇÜ\nBİRİMİ", "474\nVERGİ\nHADDİ"],
    ["POZİSYON NO", "EŞYANIN TANIMI", "", ""],
    ["1", "2", 3.0, 4.0],
]


def chapter(*rows, errors=None):
    found = [] if errors is None else errors
    result = read_chapter([*PAGE_HEADING, *rows], "01", "01.xls", found)
    if errors is None:
        assert found == []
    return result


def notes(*rows):
    errors = []
    text = markdown_of(lines_of([list(row) for row in rows]), "F.xls", errors)
    assert errors == []
    return text


def test_values_on_the_row_of_the_code():
    assert chapter([GTIP, " - - Damızlıklar ", " Baş", "10 "]) == {
        "010121000000": ("Baş", "10"),
    }


def test_values_on_a_wrapped_row_after_a_page_break():
    rows = [
        [GTIP, " - - Uzun bir ad", "", ""],
        ["", "", "", ""],
        *PAGE_HEADING,
        ["", "       - 450 mg/kg veya daha az içeren", "", ""],
        ["", "         ve devamı)", "-", 0.0],
    ]

    assert chapter(*rows) == {"010121000000": ("-", "0")}


def test_a_code_with_spaces_and_one_with_neither_value():
    rows = [["0101.29 00 00 00", " - Diğerleri", "", ""]]

    assert chapter(*rows) == {"010129000000": ("", "")}


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (["", " - Atlar:", "-", ""], "belongs to no GTİP"),
        (["0101.29", " - Diğerleri:", "Adet", ""], "belongs to no GTİP"),
        (["", "   devamı", "", 5.0], "a second unit or limit"),
        (["0101.21.00.0000", " - Atlar", "", ""], "unreadable code"),
        (["0201.21.00.00.00", " - Atlar", "", ""], "is not of chapter 01"),
        ([GTIP, " - Atlar", "", ""], "listed twice"),
        (["0101.29.00.00.00", " - Atlar", "okka", ""], "unknown unit 'okka'"),
        (["0101.29.00.00.00", " - Atlar", "-", "2,5"], "unreadable limit"),
    ],
)
def test_what_cannot_be_read_with_certainty_is_an_error(row, message):
    errors = []

    chapter([GTIP, " - Ad", "-", 10.0], row, errors=errors)

    assert len(errors) == 1
    assert message in errors[0]


@pytest.mark.parametrize(
    ("spelled", "unit"),
    [
        ("   Adet", "Adet"),
        ("Gr", "Gram"),
        ("m³ (1)", "m3"),
        ("   m3   (1) ", "m3"),
        ("Adet (1)", "Adet"),
        ("1 000 m3", "1000 m3"),
        ("1000 Ad.", "1000 Adet"),
        ("Ct/I", "ct/l"),
        ("1000 kWs", "1000 kWh"),
        ("Lt alk. % 100", "Litre saf alkol (%100)"),
        ("Kg/net eda", "Kg net kurutulmuş ağırlık"),
        ("- ", "-"),
        ("okka", None),
    ],
)
def test_unit_spellings(spelled, unit):
    assert unit_of(spelled) == unit


def test_every_unit_the_script_writes_is_on_the_list():
    assert set(UNITS.values()) - {"-"} <= set(Unit.values)


@pytest.mark.parametrize(
    ("cell", "written"),
    [(50.0, "50"), (0.0, "0"), ("120 ", "120"), ("2.5", "2.5"), ("1000", None)],
)
def test_limits(cell, written):
    assert limit_of(cell) == written
    if written:
        assert parse_limit(written) is not None


def test_wrapped_lines_become_paragraphs_without_indent():
    text = notes(
        ["         Notlar"],
        [""],
        ["     1. Bu fasıla aşağıdakiler"],
        ["         dahildir:"],
        ["         (a) 03.01 pozisyonundaki (b) ve"],
        ["         (c) bendlerindeki eşya;"],
        ["           - %10 veya daha az krom;"],
        [""],
        ["     4.Bununla beraber 2*4 işlemi ve 82. fasılın"],
        ["         1. notunda belirtilenler."],
    )

    assert text.split("\n\n") == [
        "### Notlar",
        "1\\. Bu fasıla aşağıdakiler dahildir:",
        "(a) 03.01 pozisyonundaki (b) ve (c) bendlerindeki eşya;",
        "- %10 veya daha az krom;",
        "4\\.Bununla beraber 2\\*4 işlemi ve 82. fasılın 1. notunda belirtilenler.",
    ]


def test_side_by_side_cells_and_tables():
    hidden = " " * 16 + "Sütun B'nin örttüğü, görünmeyen eski bir metin parçası" * 2
    text = notes(
        ["Notlar", "", ""],
        ["     6. ", "0210.11 pozisyonu", ""],
        [hidden, "(a) Un"],
        ["", "", ""],
        ["Element", "", "Oran (%)"],
        ["", "", ""],
        ["Fe | Si", "", "0,5"],
        ["(1) Diğer elementler."],
        ["veya en az 103", "", " Gy"],
    )

    assert text.split("\n\n") == [
        "### Notlar",
        "6\\. 0210.11 pozisyonu",
        "(a) Un",
        "| Element | Oran (%) |\n| --- | --- |\n| Fe \\| Si | 0,5 |",
        "(1) Diğer elementler. veya en az 103 Gy",
    ]


def test_a_part_with_only_its_title_has_no_notes():
    assert notes(["İPEK"], [""]) == ""


def test_text_before_the_heading_must_be_a_title():
    errors = []

    markdown_of(lines_of([["Bu bir not."], ["Notlar"]]), "F.xls", errors)

    assert "before the first 'Not' heading" in errors[0]


def test_a_bolum_is_split_from_its_first_fasil():
    rows = [["BÖLÜM X"], ["ADI"], ["Not"], ["a"], ["FASIL l0"], ["AD"]]
    errors = []

    section, fasil = split_parts(lines_of(rows), 10, "F.xls", errors)

    assert errors == []
    assert [line.text for line in section] == ["ADI", "Not", "a"]
    assert [line.text for line in fasil] == ["AD"]
    split_parts(lines_of(rows), 9, "F.xls", errors)
    split_parts(lines_of(rows), None, "F.xls", errors)
    assert len(errors) == 2


def test_an_xlsx_named_xls_is_read_by_its_content(tmp_path):
    book = openpyxl.Workbook()
    book.active.append([GTIP, " - Ad", "Adet", 25])
    book.create_sheet().append(["a stale copy"])
    path = tmp_path / "01.xls"
    book.save(path)

    assert value_rows(path) == [[GTIP, " - Ad", "Adet", 25]]


def test_the_cells_of_the_notes_read_as_excel_shows_them(tmp_path):
    book = xlwt.Workbook()
    sheet = book.add_sheet("Sayfa1")
    raised = xlwt.easyfont("escapement superscript")
    lowered = xlwt.easyfont("escapement subscript")
    sheet.write_rich_text(0, 0, ["50 x 10", ("3", raised), " Fe", ("2", lowered)])
    sheet.write(0, 1, 0.025, xlwt.easyxf(num_format_str="0.00%"))
    sheet.write(0, 2, 0.45, xlwt.easyxf(num_format_str="0%"))
    sheet.write(0, 3, 4.4)
    sheet.write(0, 4, 115.0)
    path = tmp_path / "Fasıl 1.xls"
    book.save(str(path))

    assert shown_rows(path) == [["50 x 10³ Fe₂", "%2,50", "%45", "4,4", "115"]]


def write_xls(path, rows):
    book = xlwt.Workbook()
    sheet = book.add_sheet("Sayfa1")
    for number, row in enumerate(rows):
        for column, value in enumerate(row):
            sheet.write(number, column, value)
    book.save(str(path))


def write_sources(folder):
    """A sheet and a notes file for every Fasıl of the synthetic tree."""
    sheets = folder / "2026 TGTC"
    notes_folder = folder / "2026 FASIL NOTLARI"
    sheets.mkdir(parents=True)
    notes_folder.mkdir()

    def gtips(node):
        if node["data"]["node_type"] == "GTIP":
            yield node["data"]["code"]
        for child in node.get("children") or []:
            yield from gtips(child)

    for section in json.loads(TREE.read_text(encoding="utf-8"))["tariffs"]:
        for index, fasil in enumerate(section["children"]):
            code = fasil["data"]["code"]
            rows = [
                [f"{g[:4]}.{g[4:6]}.{g[6:8]}.{g[8:10]}.{g[10:]}", " - Ad", "m2", 5.0]
                for g in gtips(fasil)
            ]
            write_xls(sheets / f"{code} fasıl 2026.xls", rows)
            lines = [[f"FASIL {int(code)}"], ["AD"], ["Not"], [f"Fasıl {code} notu."]]
            if index == 0:
                number = int(section["data"]["code"])
                lines = [
                    [f"BÖLÜM {roman(number)}"],
                    ["AD"],
                    ["Not"],
                    [f"Bölüm {number} notu."],
                    *lines,
                ]
            write_xls(notes_folder / f"Fasıl {int(code)}.xls", lines)


@pytest.mark.django_db
def test_the_written_file_imports(tmp_path, capsys):
    write_sources(tmp_path / "source")
    out = tmp_path / "items.csv"

    assert main([str(tmp_path / "source"), str(TREE), str(out)]) == 0

    assert "Neither unit nor limit: 0" in capsys.readouterr().out
    call_command("import_tariff", str(TREE), edition=2026)
    call_command("import_items", str(out), edition=2026)
    gtips = Node.objects.filter(level="gtip")
    assert {(node.unit, node.legal_limit) for node in gtips} == {("m2", 5)}
    fasil = Node.objects.get(code="10")
    assert fasil.description_detail == "### Not\n\nFasıl 10 notu."
    bolum = Node.objects.get(section_no=10)
    assert bolum.description_detail == "### Not\n\nBölüm 10 notu."


def test_nothing_is_written_when_a_source_cannot_be_read(tmp_path, capsys):
    write_sources(tmp_path / "source")
    sheet = next((tmp_path / "source" / "2026 TGTC").iterdir())
    write_xls(sheet, [["", " - Ad", "Adet", ""]])
    out = tmp_path / "items.csv"

    assert main([str(tmp_path / "source"), str(TREE), str(out)]) == 1

    assert not out.exists()
    assert "belongs to no GTİP" in capsys.readouterr().err


def test_numbers_are_shown_as_written_and_lines_stay_apart():
    """A markdown ordered list would renumber 3, 5 as 3, 4."""
    text = notes(
        ["Notlar"],
        ["  3. Üçüncü not, satırın sonuna kadar uzanan uzunca bir cümle ile biter."],
        ["5. Beşinci not."],
        ["Kısa satırdan sonra yeni bir cümle."],
        ["7224.10.10 alt pozisyonu, tam stopla biten kısa satırdan sonra 1,2,3-"],
        ["hexan ile başlar."],
        ["7225.30.10 alt pozisyonu."],
        ["(i)Birinci;"],
        ["(ii)İkinci:"],
        ["- % 0,6 dan az karbon ve"],
        ["  % 0,7 veya daha fazla silisyum ve"],
        ["  % 4 veya daha fazla tungsten."],
    )

    assert text.split("\n\n") == [
        "### Notlar",
        "3\\. Üçüncü not, satırın sonuna kadar uzanan uzunca bir cümle ile biter.",
        "5\\. Beşinci not.",
        "Kısa satırdan sonra yeni bir cümle.",
        (
            "7224.10.10 alt pozisyonu, tam stopla biten kısa satırdan "
            "sonra 1,2,3-hexan "
            "ile başlar."
        ),
        "7225.30.10 alt pozisyonu.",
        "(i)Birinci;",
        "(ii)İkinci:",
        (
            "- % 0,6 dan az karbon ve\\\n% 0,7 veya daha fazla silisyum ve\\\n"
            "% 4 veya daha fazla tungsten."
        ),
    ]


def test_a_table_drawn_with_spaces():
    text = notes(
        ["Notlar"],
        ["RENK (C)    0    0,5  1    1,5  2    7,5  ve üzeri"],
        ["AKIŞ-I      4    4    4    5,4  9    2650"],
    )

    assert text.split("\n\n")[1].split("\n") == [
        "| RENK (C) | 0 | 0,5 | 1 | 1,5 | 2 | 7,5 ve üzeri |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        "| AKIŞ-I | 4 | 4 | 4 | 5,4 | 9 | 2650 |",
    ]
