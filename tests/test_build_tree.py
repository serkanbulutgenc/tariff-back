"""The script that writes the tree file from the Fasıl sheets.

Every sheet here is synthetic.
"""

import json

import openpyxl
import pytest

from apps.tariff.validation import validate
from tests.synthetic import TREE
from tools.build_tree.__main__ import main
from tools.build_tree.sheets import name_of
from tools.build_tree.sheets import read_chapter

PAGE_HEADING = [
    ["", ""],
    ["POZİSYON NO", "EŞYANIN TANIMI"],
    ["1", "2"],
]


def rows_of(nodes, depth=0):
    """``(depth, code, name)`` of every node, in order."""
    for item in nodes:
        yield depth, item["data"]["code"], item["data"]["name"]
        yield from rows_of(item["children"], depth + 1)


def read(*rows, known=frozenset(), errors=None):
    found = [] if errors is None else errors
    sheet = [["FASIL 1", "Canlı hayvanlar"], *PAGE_HEADING, *rows]
    result = read_chapter(sheet, "01", "01.xls", found, set(known))
    if errors is None:
        assert found == []
    return list(rows_of(result.nodes))


def test_dashes_give_the_depth():
    assert read(
        ["01.01", "Atlar:"],
        ["", " - Damızlık:"],
        ["0101.21.00.00.00", " - - Kısraklar"],
        ["0101.29.10", " - - Kesimlik:"],
        ["0101 29 10 00 00", " - - - Atlar"],
        ["0101.30.00.00.00", " - Eşekler"],
    ) == [
        (0, "0101", "Atlar:"),
        (1, "", "Damızlık:"),
        (2, "010121000000", "Kısraklar"),
        (2, "", "Kesimlik:"),
        (3, "010129100000", "Atlar"),
        (1, "010130000000", "Eşekler"),
    ]


def test_wrapped_lines_page_headings_and_what_is_not_of_the_tree():
    assert read(
        ["01.01", "Atlar, eşekler ve bu"],
        *PAGE_HEADING,
        ["", "XVI. Bölümdeki hayvanlar:"],
        ["[01.02]", ""],
        ["", "silinen satırın devamı"],
        ["", "II.  İNEKLER VE"],
        ["", "    BOĞALAR"],
        ["0101.21.00.00.00", " - Damızlık"],
        ["", ""],
        ["", " (1) Çerçevesi olsun olmasın,"],
        ["", "     tek parça sayılır."],
    ) == [
        (0, "0101", "Atlar, eşekler ve bu XVI. Bölümdeki hayvanlar:"),
        (1, "010121000000", "Damızlık"),
    ]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("birlik- te olan", "birlikte olan"),
        ("müstah - zarlar", "müstahzarlar"),
        ("akrilonitril - bütadien", "akrilonitril - bütadien"),
        ("p- klorofenil", "p-klorofenil"),
        ("alkol- fenoller", "alkol-fenoller"),
        ("eter -gli- koller", "eter -gli-koller"),
        ("doğru- ya şekil", "doğruya şekil"),
        ("tuz- ya da şeker", "tuz- ya da şeker"),
        ("ön- ve arka", "ön- ve arka"),
        ("penta- hexa- hepta- veya", "penta- hexa- hepta- veya"),
        ("Atlantik ringası- Clupea", "Atlantik ringası- Clupea"),
    ],
)
def test_cut_words(text, name):
    known = {"müstahzarlar", "alkol-fenoller"}

    assert name_of(text, known, []) == name


def test_a_gtip_heading_its_own_split_becomes_a_gruplama_satiri():
    assert read(
        ["01.01", "Atlar:"],
        ["0101.21.00.10.00", " - Damızlık"],
        ["0101.21.00.10.11", " - - Dişi"],
        ["0101.21.00.10.19", " - - Diğerleri"],
    ) == [
        (0, "0101", "Atlar:"),
        (1, "", "Damızlık"),
        (2, "010121001011", "Dişi"),
        (2, "010121001019", "Diğerleri"),
    ]


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([[24.1, "Tütün"]], "unreadable code"),
        ([["0101.2", "Atlar"]], "unreadable code"),
        ([["02.01", "Et"]], "not of chapter"),
        ([["01.02", "İnek"], ["01.01", "At"]], "out of order"),
        ([["01.01", "At"], ["", " - Boş:"]], "groups no row"),
    ],
)
def test_what_cannot_be_read_with_certainty_is_an_error(rows, message):
    errors = []

    first = ["", ""] if rows[0][0] == "01.02" else ["01.01", "Atlar:"]

    read(first, *rows, errors=errors)

    assert any(message in error for error in errors)


def sources(tmp_path, *rows):
    """Sheets that say what the synthetic tree does, with its first one replaced."""
    folder = tmp_path / "2027 TGTC"
    folder.mkdir()
    tree = json.loads(TREE.read_text(encoding="utf-8"))
    chapters = [c for section in tree["tariffs"] for c in section["children"]]
    for index, chapter in enumerate(chapters):
        if not chapter["children"]:
            continue
        number = chapter["data"]["code"]
        book = openpyxl.Workbook()
        for row in rows if index == 0 and rows else sheet_of(chapter["children"]):
            book.active.append(row)
        book.save(folder / f"{number} fasıl 2027.xlsx")
    return tmp_path


def sheet_of(nodes, depth=0):
    for item in nodes:
        code = item["data"]["code"]
        if len(code) == 4:
            code = f"{code[:2]}.{code[2:]}"
        elif len(code) == 6:
            code = f"{code[:4]}.{code[4:]}"
        elif code:
            code = ".".join([code[:4], code[4:6], code[6:8], code[8:10], code[10:]])
        yield [code, "- " * depth + item["data"]["name"]]
        yield from sheet_of(item["children"], depth + 1)


def test_the_tree_built_from_the_sheets_is_accepted(tmp_path):
    out = tmp_path / "tree.json"

    assert main([str(sources(tmp_path)), str(TREE), str(out)]) == 0

    built = json.loads(out.read_text(encoding="utf-8"))
    last = json.loads(TREE.read_text(encoding="utf-8"))
    assert validate(built["tariffs"])[1].errors == []
    assert list(rows_of(built["tariffs"])) == list(rows_of(last["tariffs"]))


def test_nothing_is_written_on_an_error(tmp_path, capsys):
    out = tmp_path / "tree.json"
    source = sources(tmp_path, ["99.01", "Yanlış"])

    assert main([str(source), str(TREE), str(out)]) == 1

    assert not out.exists()
    assert "not of chapter" in capsys.readouterr().err


def test_a_fasil_without_a_sheet_is_an_error(tmp_path, capsys):
    source = sources(tmp_path)
    next(iter(sorted((source / "2027 TGTC").iterdir()))).unlink()

    assert main([str(source), str(TREE), str(tmp_path / "tree.json")]) == 1

    assert "No sheet for chapter" in capsys.readouterr().err


def test_two_sheets_of_one_fasil_must_agree(tmp_path, capsys):
    source = sources(tmp_path)
    first = next(iter(sorted((source / "2027 TGTC").iterdir())))
    book = openpyxl.load_workbook(first)
    book.active.cell(1, 2, "Başka bir ad")
    book.save(first.with_name(first.name.replace(" ", "_")))

    assert main([str(source), str(TREE), str(tmp_path / "tree.json")]) == 1

    assert "these files disagree" in capsys.readouterr().err


def test_the_summary_shows_what_is_new_at_every_level(tmp_path, capsys):
    tree = json.loads(TREE.read_text(encoding="utf-8"))
    first = tree["tariffs"][0]["children"][0]["children"]
    rows = list(sheet_of(first))
    # A mistyped Pozisyon at the end, over nothing of its own, with a garbled sign.
    last_code = rows[-1][0].replace(".", "")[:4]
    stray = f"{last_code[:2]}.98"
    source = sources(tmp_path, *rows, [stray, "0 oC altında £ 5"])

    assert main([str(source), str(TREE), str(tmp_path / "tree.json")]) == 0

    report = capsys.readouterr().out
    assert "New codes (1):" in report
    assert stray.replace(".", "") in report
    assert "garbled sign, as £ for ≤ or oC for °C (1)" in report


def test_a_code_under_one_it_does_not_start_with_is_reported(tmp_path, capsys):
    tree = json.loads(TREE.read_text(encoding="utf-8"))
    rows = list(sheet_of(tree["tariffs"][0]["children"][0]["children"]))
    head = rows[-1][0].replace(".", "")[:2]
    source = sources(
        tmp_path,
        *rows,
        [f"{head}.97", "Pozisyon:"],
        [f"{head}98.10", "- Başka pozisyonun altı"],
    )

    assert main([str(source), str(TREE), str(tmp_path / "tree.json")]) == 0

    assert f"{head}9810 under {head}97" in capsys.readouterr().out
