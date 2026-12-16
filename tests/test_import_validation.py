"""Every rejection rule and warning, on small trees built in code."""

import json
from http import HTTPStatus

import pytest
from django.core.management import CommandError
from django.core.management import call_command

from apps.tariff.models import Edition
from apps.tariff.models import Node
from apps.tariff.validation import Rule
from apps.tariff.validation import validate
from tests.synthetic import load_no_rates


def row(node_type, code, *children, name="Satır", leaf=None):
    data = {
        "code": code,
        "name": name,
        "node_type": node_type,
        "description_detail": None,
        "is_leaf": not children if leaf is None else leaf,
    }
    return {"data": data, "children": list(children)}


def section(no, *children):
    return row("SECTION", str(no), *children, name=f"Bölüm {no} adı")


def chapter(code, *children):
    return row("CHAPTER", code, *children)


def heading(code, *children):
    return row("HEADING", code, *children)


def sub(code, *children):
    return row("SUBHEADING", code, *children)


def gtip(code, *children):
    return row("GTIP", code, *children)


def group(*children, name="Diğerleri:"):
    return row("HEADING", "", *children, name=name)


def tree(*under_chapter_01, extra=(), skip=()):
    """A complete file: chapter 01 gets the rows under test, the rest are stubs."""
    skip = {"01", "77", *skip}
    stubs = [chapter(f"{n:02}") for n in range(2, 98) if f"{n:02}" not in skip]
    return [
        section(1, chapter("01", *under_chapter_01), *stubs, *extra),
    ]


def rules(roots) -> list[Rule]:
    _, report = validate(roots)
    return [problem.rule for problem in report.errors]


def only_error(roots) -> tuple[Rule, str]:
    _, report = validate(roots)
    assert len(report.errors) == 1, str(report)
    return report.errors[0].rule, report.errors[0].message


def test_a_complete_tree_has_nothing_to_report():
    nodes, report = validate(tree(heading("0101", gtip("010100000000"))))

    assert report.errors == []
    assert report.warnings == []
    assert len(nodes) == 99


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(sub("010100", gtip("010100000000")), id="chapter-subheading"),
        pytest.param(gtip("010100000000"), id="chapter-gtip"),
        pytest.param(heading("0101", gtip("010100000000")), id="heading-gtip"),
        pytest.param(
            sub("010100", sub("010110", gtip("010110000000"))),
            id="subheading-subheading",
        ),
        pytest.param(
            group(group(heading("0101", group(group(gtip("010100000000")))))),
            id="grouping-rows-at-any-depth",
        ),
        pytest.param(heading("9999"), id="code-need-not-start-with-its-parents"),
    ],
)
def test_allowed_forms(rows):
    assert rules(tree(rows)) == []


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(chapter("98", gtip("980000000000")), id="chapter-under-chapter"),
        pytest.param(heading("0101", heading("0102")), id="heading-under-heading"),
        pytest.param(sub("010100", heading("0101")), id="heading-under-subheading"),
        pytest.param(heading("0101", chapter("98")), id="chapter-under-heading"),
        pytest.param(row("SECTION", "2"), id="section-below-the-top"),
        pytest.param(
            heading("0101", group(heading("0102"))),
            id="grouping-rows-are-skipped",
        ),
        pytest.param(
            sub("010100", group(group(heading("0101")))),
            id="grouping-rows-do-not-hide-a-higher-level",
        ),
    ],
)
def test_rejected_forms(rows):
    assert Rule.HIERARCHY in rules(tree(rows))


@pytest.mark.parametrize(
    "child",
    [
        pytest.param(heading("0101"), id="coded"),
        pytest.param(group(heading("0101")), id="behind-a-grouping-row"),
    ],
)
def test_only_chapters_under_a_section(child):
    assert rules(tree(extra=[child])) == [Rule.HIERARCHY]


def test_only_sections_at_the_top():
    assert Rule.HIERARCHY in rules([*tree(), chapter("98")])


@pytest.mark.parametrize(
    "child",
    [
        gtip("010100000002"),
        heading("0101"),
        group(gtip("010100000002")),
    ],
)
def test_a_gtip_has_no_children(child):
    rule, message = only_error(tree(gtip("010100000001", child)))

    assert rule == Rule.GTIP_CHILDREN
    assert message == "Bölüm 1 > 01 > 010100000001: 1 alt satır."


@pytest.mark.parametrize(
    "rows",
    [
        row("HEADING", "0101", leaf=False),
        row("HEADING", "0101", gtip("010100000000"), leaf=True),
    ],
)
def test_is_leaf_must_match_the_presence_of_children(rows):
    assert rules(tree(rows)) == [Rule.IS_LEAF]


@pytest.mark.parametrize("reserved", ["77", "98"])
def test_an_empty_reserved_chapter_is_only_a_warning(reserved):
    _, report = validate(tree(extra=[row("CHAPTER", reserved, leaf=False)]))

    assert report.errors == []
    assert [p.rule for p in report.warnings] == [Rule.RESERVED_EMPTY]
    assert reserved in report.warnings[0].message


@pytest.mark.parametrize(
    "duplicate",
    [
        pytest.param([heading("0101"), heading("0101")], id="siblings"),
        pytest.param(
            [heading("0101", sub("010100")), sub("010100")],
            id="different-parents",
        ),
    ],
)
def test_a_code_appears_once(duplicate):
    rule, message = only_error(tree(*duplicate))

    assert rule == Rule.DUPLICATE_CODE
    assert "ilki: Bölüm 1 > 01 > 0101" in message


@pytest.mark.parametrize("no", ["0", "22", "I", ""])
def test_section_no_range(no):
    assert rules([*tree(), section(no)]) == [Rule.SECTION_NO]


@pytest.mark.parametrize("no", ["1", "01"])
def test_section_no_is_unique(no):
    assert rules([*tree(), section(no)]) == [Rule.SECTION_NO]


def test_a_section_no_is_not_a_chapter_code():
    assert rules([*tree(), section(10)]) == []


@pytest.mark.parametrize(
    "rows",
    [
        heading("01011"),
        sub("01011000"),
        gtip("0101000000"),
        heading("01.1"),
        heading("\uff10\uff11\uff10\uff11"),  # full-width digits
    ],
)
def test_code_format(rows):
    assert rules(tree(rows)) == [Rule.CODE_FORMAT]


def test_chapter_code_format():
    assert rules(tree(extra=[chapter("100")])) == [Rule.CODE_FORMAT]


@pytest.mark.parametrize("node_type", ["CHAPTER", "SUBHEADING", "GTIP"])
def test_only_headings_can_be_grouping_rows(node_type):
    roots = tree(heading("0101", row(node_type, "")))

    assert Rule.CODELESS in rules(roots)


def test_a_grouping_row_needs_children():
    rule, message = only_error(tree(heading("0101", group())))

    assert rule == Rule.CHILDLESS_GROUPING
    assert message == 'Bölüm 1 > 01 > 0101 > "Diğerleri:" (1. satır)'


def test_every_chapter_must_be_present():
    rule, message = only_error(tree(skip=["24"]))

    assert rule == Rule.MISSING_CHAPTER
    assert message == "Fasıl 24 yok."


def edit(change):
    item = heading("0101")
    change(item)
    return item


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda i: i["data"].pop("name"), "eksik alan: name"),
        (lambda i: i["data"].pop("code"), "eksik alan: code"),
        (lambda i: i["data"].update(node_type="BOOK"), "bilinmeyen node_type"),
        (lambda i: i["data"].update(node_type=[]), "bilinmeyen node_type"),
        (lambda i: i["data"].update(children=[]), "bilinmeyen alan: children"),
        (lambda i: i["data"].update(name=" "), "'name'"),
        (lambda i: i["data"].update(is_leaf="yes"), "'is_leaf'"),
        (lambda i: i.update(extra=1), "bilinmeyen alan: extra"),
        (lambda i: i.update(children={}), "'children' bir liste"),
        (lambda i: i.pop("data"), "'data' nesnesi eksik"),
    ],
)
def test_schema_violations(change, expected):
    rule, message = only_error(tree(edit(change)))

    assert rule == Rule.SCHEMA
    assert expected in message
    assert message.startswith("Bölüm 1 > 01 > ")


def test_problems_under_a_broken_row_are_still_found():
    broken = heading("0101", gtip("1"))
    broken["data"]["node_type"] = "BOOK"

    assert rules(tree(broken)) == [Rule.SCHEMA, Rule.CODE_FORMAT]


def test_the_report_groups_by_rule_and_keeps_paths():
    _, report = validate(tree(heading("1"), group(), heading("2"), skip=["24"]))

    text = str(report)

    assert text.startswith("Hata: 4\n  Eksik Fasıl: 1\n")
    assert "[Hata] Kod biçimi (2)\n  - Bölüm 1 > 01 > 1: " in text
    assert "\n  - Bölüm 1 > 01 > 2: " in text
    assert text.count("[Hata] Kod biçimi") == 1


def write(tmp_path, roots):
    path = tmp_path / "tree.json"
    path.write_text(json.dumps({"tariffs": roots}))
    return str(path)


@pytest.mark.django_db
def test_one_rejection_cancels_the_whole_import(tmp_path):
    good = write(tmp_path, tree())
    call_command("import_tariff", good, edition=2026)
    rows = Node.objects.count()
    bad = write(tmp_path, tree(heading("1")))

    with pytest.raises(CommandError, match="Kod biçimi"):
        call_command("import_tariff", bad, edition=2026)

    # The earlier draft is untouched.
    assert Node.objects.count() == rows
    assert not Node.objects.filter(code="1").exists()


@pytest.mark.django_db
def test_dry_run_writes_nothing(tmp_path, capsys):
    path = write(tmp_path, tree(extra=[row("CHAPTER", "77", leaf=False)]))

    call_command("import_tariff", path, edition=2026, dry_run=True)

    output = capsys.readouterr().out
    assert "[Uyarı] Saklı tutulan Fasıl boş (1)" in output
    assert "hiçbir şey yazılmadı" in output
    assert not Edition.objects.exists()
    assert not Node.objects.exists()


@pytest.mark.django_db
def test_dry_run_leaves_an_existing_draft_alone(tmp_path):
    call_command("import_tariff", write(tmp_path, tree()), edition=2026)
    paths = list(Node.objects.values_list("pk", flat=True))
    other = write(tmp_path, tree(heading("0101")))

    call_command("import_tariff", other, edition=2026, dry_run=True)

    assert list(Node.objects.values_list("pk", flat=True)) == paths


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("roots", "message"),
    [
        (tree(skip=["24"]), "Fasıl 24 yok"),
        (tree(heading("0101"), heading("0101")), "Tekrar eden"),
    ],
)
def test_dry_run_exits_non_zero_on_errors(tmp_path, roots, message):
    path = write(tmp_path, roots)

    # From the command line a CommandError is exit status 1.
    with pytest.raises(CommandError, match=message):
        call_command("import_tariff", path, "--edition=2026", "--dry-run")

    assert not Edition.objects.exists()


@pytest.mark.django_db
def test_dry_run_reports_a_published_edition(tmp_path):
    path = write(tmp_path, tree())
    call_command("import_tariff", path, edition=2026)
    load_no_rates(tmp_path, 2026)
    call_command("publish_edition", 2026)

    with pytest.raises(CommandError, match="salt okunur"):
        call_command("import_tariff", path, edition=2026, dry_run=True)


@pytest.mark.django_db
def test_rollback_to_a_previous_edition(client, tmp_path):
    call_command("import_tariff", write(tmp_path, tree()), edition=2026)
    load_no_rates(tmp_path, 2026)
    call_command("publish_edition", 2026)
    first = client.get("/api/v1/sections/")["ETag"]
    newer = write(tmp_path, tree(heading("0101")))
    call_command("import_tariff", newer, edition=2027)
    load_no_rates(tmp_path, 2027)
    call_command("publish_edition", 2027)
    second = client.get("/api/v1/sections/")["ETag"]
    rows = Node.objects.count()

    call_command("publish_edition", 2026)

    response = client.get("/api/v1/sections/", headers={"if-none-match": second})
    assert response.status_code == HTTPStatus.OK
    assert response.json()["edition"] == 2026
    assert response["ETag"] not in {first, second}
    assert client.get("/api/v1/nodes/0101/").status_code == HTTPStatus.NOT_FOUND
    assert Node.objects.count() == rows
    assert Node.objects.filter(edition__year=2027, code="0101").exists()


def test_an_overlong_section_no_is_reported():
    assert rules([*tree(), section("1" * 5000)]) == [Rule.SECTION_NO]


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (heading("0101", heading("0102")), "Pozisyon, Pozisyon altında olamaz."),
        (sub("010100", heading("0101")), "Pozisyon, Alt Pozisyon altında olamaz."),
        (row("SUBHEADING", ""), "Alt Pozisyon kodsuz."),
        (sub("0101", gtip("010100000000")), "Alt Pozisyon Kodu 6 rakam olmalı"),
    ],
)
def test_the_report_names_levels_in_turkish(rows, expected):
    _, report = validate(tree(rows))

    assert expected in str(report)
