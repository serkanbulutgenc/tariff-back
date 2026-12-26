"""Açıklama, Ölçü Birimi and Kanuni Vergi Haddi (tariff-infra#163, ADR 0005).

Bölüm 10 and Fasıl 10 are both in the synthetic tree: Bölüm No is not a Kod.
"""

import csv
import json
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.core.cache import cache
from django.core.management import CommandError
from django.core.management import call_command

from apps.tariff.models import Edition
from apps.tariff.models import Node
from apps.tariff.models import Unit
from apps.yonetim.tasks import REJECTED
from tests.synthetic import TREE
from tests.synthetic import load_synthetic
from tests.synthetic import publish_synthetic

from .test_yonetim import account
from .test_yonetim import enrol
from .test_yonetim import enter_code
from .test_yonetim_tarife import BASE
from .test_yonetim_tarife import _no_queue  # noqa: F401
from .test_yonetim_tarife import dump_calls  # noqa: F401
from .test_yonetim_tarife import run
from .test_yonetim_tarife import upload

pytestmark = pytest.mark.django_db

ITEMS = f"{BASE}kalemler/"
HORSE = "010121000000"
DONKEY = "010130000000"


@pytest.fixture(autouse=True)
def _on(settings, tmp_path):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    settings.TARIFF_SOURCES = str(tmp_path / "sources")
    # Rate limit counters: every test here signs in.
    cache.clear()


@pytest.fixture
def admin(client):
    return enter_code(client, enrol(account()))


def item_url(key, year=2026):
    kind, value = ("bolum", key) if isinstance(key, int) else ("kod", key)
    return f"{ITEMS}{year}/{kind}/{value}/"


def read(client, token, key, year=2026):
    response = client.get(item_url(key, year), HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def patch(client, token, key, body, year=2026):
    return client.patch(
        item_url(key, year),
        body,
        content_type="application/json",
        HTTP_X_SESSION_TOKEN=token,
    )


def edit(client, token, key, year=2026, **body):
    response = patch(client, token, key, body, year)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def found(client, token, **params):
    response = client.get(ITEMS, params, HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def keys(page):
    return [row["code"] or row["section_no"] for row in page["results"]]


def items_file(tmp_path, *rows, name="items.csv"):
    """Rows as dicts; a missing column is an empty cell."""
    path = tmp_path / name
    columns = ["code", "section_no", "unit", "limit", "description"]
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, columns, restval="")
        writer.writeheader()
        writer.writerows(rows)
    return path


def load(path, year=2026, *, dry_run=False):
    from io import StringIO  # noqa: PLC0415

    out = StringIO()
    call_command("import_items", str(path), edition=year, dry_run=dry_run, stdout=out)
    return out.getvalue()


def node(key, year=2026):
    lookup = {"section_no": key} if isinstance(key, int) else {"code": key}
    return Node.objects.get(edition__year=year, **lookup)


def tree_with(tmp_path, change):
    """The synthetic tree after ``change(data, children)`` has seen every row."""
    document = json.loads(TREE.read_text(encoding="utf-8"))

    def walk(rows):
        for row in list(rows):
            if change(row["data"], row) is False:
                rows.remove(row)
            else:
                walk(row.get("children", []))

    walk(document["tariffs"])
    path = tmp_path / "tree.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


# Management API


def test_only_a_yonetici_reaches_the_items(client):
    publish_synthetic()

    assert client.get(ITEMS, {"edition": 2026}).status_code == HTTPStatus.NOT_FOUND
    assert client.patch(item_url(HORSE), {}).status_code == HTTPStatus.NOT_FOUND


def test_edit_read_and_clear_one_item(client, admin):
    publish_synthetic()

    body = edit(
        client,
        admin,
        HORSE,
        description="  **At**\r\nnotu ",
        unit="Baş",
        legal_limit="250",
    )

    assert body == read(client, admin, HORSE)
    assert body["description"] == "**At**\nnotu"
    assert (body["unit"], body["legal_limit"]) == ("Baş", "250")
    assert body["by_hand"] == {
        "name": False,
        "description": True,
        "unit": True,
        "legal_limit": True,
    }
    assert (body["edited_by"], body["editable"]) == ("yonetici@example.com", True)
    assert body["edited_at"]
    assert body["ancestors"][0]["kind"] == "section"

    body = edit(client, admin, HORSE, legal_limit=None, unit="Birim yok")
    assert (body["unit"], body["legal_limit"]) == ("Birim yok", None)
    assert body["description"] == "**At**\nnotu"
    assert edit(client, admin, HORSE, legal_limit="0")["legal_limit"] == "0"
    assert edit(client, admin, HORSE, legal_limit="")["legal_limit"] is None
    assert edit(client, admin, HORSE, description="")["description"] is None


def test_only_a_changed_field_becomes_a_hand_edit(client, admin):
    """A form sending every field must not shield the others from imports."""
    publish_synthetic()

    body = edit(client, admin, HORSE, description="", unit="Adet", legal_limit=None)

    assert body["by_hand"] == {
        "name": False,
        "description": False,
        "unit": True,
        "legal_limit": False,
    }
    edition = Edition.objects.get()
    edit(client, admin, HORSE, unit="Adet")
    assert Edition.objects.get().items_revision == edition.items_revision


def test_a_bolum_is_addressed_by_its_number(client, admin):
    publish_synthetic()

    body = edit(client, admin, 10, description="Bölüm notu")

    assert (body["section_no"], body["code"], body["level"]) == (10, None, "section")
    assert node(10).description_detail == "Bölüm notu"
    assert node("10").description_detail == ""


@pytest.mark.parametrize(
    ("key", "body"),
    [
        ("0101", {"unit": "Adet"}),
        (1, {"legal_limit": "5"}),
        ("01", {"unit": None}),
        (HORSE, {"unit": "Kilo"}),
        (HORSE, {"legal_limit": "1000"}),
        (HORSE, {"legal_limit": "-1"}),
        (HORSE, {"legal_limit": "1,5"}),
    ],
)
def test_a_field_that_does_not_fit_is_refused(client, admin, key, body):
    publish_synthetic()

    response = patch(client, admin, key, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content


def test_unknown_items_and_editions(client, admin):
    publish_synthetic()

    for url in (item_url("9999"), item_url(9), item_url(HORSE, 2030)):
        response = client.get(url, HTTP_X_SESSION_TOKEN=admin)
        assert response.status_code == HTTPStatus.NOT_FOUND, url


def test_an_earlier_published_edition_is_read_only(client, admin, tmp_path):
    publish_synthetic(2025)
    publish_synthetic(2026)

    response = patch(client, admin, HORSE, {"unit": "Adet"}, year=2025)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "edition_read_only"
    assert read(client, admin, HORSE, year=2025)["editable"] is False
    assert found(client, admin, edition=2025)["editable"] is False
    path = items_file(tmp_path, {"code": HORSE, "unit": "Adet"})
    with pytest.raises(CommandError, match="salt okunur"):
        load(path, year=2025)
    assert node(HORSE, 2025).unit == ""
    with pytest.raises(CommandError, match="yok"):
        load(path, year=2030)


def test_a_draft_can_be_edited(client, admin):
    load_synthetic()

    assert edit(client, admin, HORSE, unit="Adet")["editable"] is True


def test_browse_search_and_filter_by_empty_field(client, admin):
    load_synthetic()

    top = found(client, admin, edition=2026, level="section")
    assert keys(top) == [1, 10, 15]
    assert keys(found(client, admin, edition=2026, parent_section=10)) == ["10"]
    # Through the grouping rows.
    assert HORSE in keys(found(client, admin, edition=2026, parent_code="0101"))
    assert keys(found(client, admin, edition=2026, q="0101.21")) == [HORSE]
    # Turkish letters in any case, with or without their dots.
    for q in ("EŞEKLER", "esekler", "Eşekler"):
        assert DONKEY in keys(found(client, admin, edition=2026, q=q)), q
    assert HORSE in keys(found(client, admin, edition=2026, q="DAMIZLIKLAR"))

    every = found(client, admin, edition=2026)
    gtips = Node.objects.filter(level="gtip").count()
    assert every["count"] == Node.objects.exclude(level="grouping").count()
    for field in ("unit", "legal_limit"):
        assert found(client, admin, edition=2026, empty=field)["count"] == gtips
    edit(client, admin, HORSE, unit="Birim yok", legal_limit="0", description="x")
    for field in ("unit", "legal_limit"):
        assert found(client, admin, edition=2026, empty=field)["count"] == gtips - 1
    empty = found(client, admin, edition=2026, empty="description")
    assert empty["count"] == every["count"] - 1


def tree(client, token, year=2026, **params):
    url = f"{ITEMS}{year}/agac/"
    response = client.get(url, params, HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def test_the_tree_is_read_one_branch_at_a_time(client, admin):
    load_synthetic()

    top = tree(client, admin)
    assert top["editable"] is True
    assert [row["section_no"] for row in top["rows"]] == [1, 10, 15]
    chapters = tree(client, admin, parent_section=10)["rows"]
    assert [row["code"] for row in chapters] == ["10"]

    def walk(rows):
        for row in rows:
            yield row
            yield from walk(row["children"])

    # Grouping rows stay, with their rows under them.
    rows = tree(client, admin, parent_code="0101")["rows"]
    groupings = [row for row in walk(rows) if row["level"] is None]
    assert groupings
    assert all(row["code"] is None and row["children"] for row in groupings)
    assert HORSE in [row["code"] for row in walk(rows)]


def test_the_tree_of_an_old_edition_and_unknown_parents(client, admin):
    publish_synthetic(2025)
    publish_synthetic(2026)

    assert tree(client, admin, year=2025)["editable"] is False
    for url, params, code in (
        (f"{ITEMS}2030/agac/", {}, "edition_not_found"),
        (f"{ITEMS}2026/agac/", {"parent_code": "9999"}, "node_not_found"),
    ):
        response = client.get(url, params, HTTP_X_SESSION_TOKEN=admin)
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert response.json()["code"] == code


# Public API


def test_the_public_bolum_and_kod_return_the_fields(client, admin):
    publish_synthetic()
    section = client.get("/api/v1/sections/10/").json()
    horse = client.get(f"/api/v1/nodes/{HORSE}/").json()
    assert section["description"] is None
    assert (horse["description"], horse["unit"], horse["legal_limit"]) == (
        None,
        None,
        None,
    )

    edit(client, admin, 10, description="# Not")
    edit(client, admin, HORSE, unit="100 Adet", legal_limit="250.500")

    assert client.get("/api/v1/sections/10/").json()["description"] == "# Not"
    horse = client.get(f"/api/v1/nodes/{HORSE}/").json()
    assert (horse["unit"], horse["legal_limit"]) == ("100 Adet", "250.5")
    heading = client.get("/api/v1/nodes/0101/").json()
    assert heading["description"] is None
    assert not {"unit", "legal_limit"} & set(heading)


@pytest.mark.parametrize(
    "path",
    ["/api/v1/sections/1/", f"/api/v1/nodes/{HORSE}/"],
)
def test_edits_and_imports_change_the_cache_tag(client, admin, tmp_path, path):
    publish_synthetic()

    def tag():
        return client.get(path)["ETag"]

    def fresh(old):
        return client.get(path, HTTP_IF_NONE_MATCH=old).status_code == HTTPStatus.OK

    first = tag()
    assert not fresh(first)
    edit(client, admin, HORSE, unit="Adet")
    edited = tag()
    assert edited != first
    assert fresh(first)

    file = items_file(tmp_path, {"code": HORSE, "limit": "5"})
    load(file, dry_run=True)
    assert tag() == edited
    load(file)
    imported = tag()
    assert imported != edited
    # Nothing left to change.
    load(file)
    assert tag() == imported


# Import


def test_the_import_replaces_what_was_never_edited_by_hand(client, admin, tmp_path):
    publish_synthetic()
    load(
        items_file(
            tmp_path,
            {"code": HORSE, "unit": "Adet", "limit": "10", "description": "Eski"},
            {"section_no": "10", "description": "Bölüm"},
            {"code": DONKEY, "unit": "-", "limit": "0"},
        ),
    )
    assert (node(DONKEY).unit, node(DONKEY).legal_limit) == (Unit.YOK, 0)
    assert node(10).description_detail == "Bölüm"
    assert not node(HORSE).unit_by_hand
    edit(client, admin, HORSE, unit="Baş", legal_limit=None)
    file = items_file(
        tmp_path,
        {"code": HORSE, "unit": "Çift", "limit": "20", "description": "Yeni\r\nmetin"},
        # An empty cell says nothing.
        {"code": DONKEY, "limit": "250"},
        {"code": "999999999999", "unit": "Adet"},
    )

    tried = load(file, dry_run=True)

    assert node(HORSE).description_detail == "Eski"
    assert node(DONKEY).legal_limit == 0
    assert "hiçbir şey yazılmadı" in tried
    assert f"{HORSE} Açıklama: 'Eski' → 'Yeni metin'" in tried
    assert f"{DONKEY} Kanuni Vergi Haddi: 0 → 250" in tried
    kept = tried.split("Elle düzeltilmiş")[1].split("Dosyada olup")[0]
    assert f"{HORSE} Ölçü Birimi: 'Baş' → 'Çift'" in kept
    assert f"{HORSE} Kanuni Vergi Haddi: boş → 20" in kept
    unknown, missing = tried.split("Dosyada olup Cetvel'de olmayan (1)")[1].split(
        "Cetvel'de olup dosyada olmayan (",
    )
    missing = missing.split("Değişen değerler (")[0]
    assert "999999999999" in unknown
    assert "Bölüm 10" in missing
    assert HORSE not in missing

    load(file)

    horse = node(HORSE)
    assert horse.description_detail == "Yeni\nmetin"
    assert (horse.unit, horse.legal_limit) == ("Baş", None)
    donkey = node(DONKEY)
    assert (donkey.unit, donkey.legal_limit) == (Unit.YOK, Decimal(250))


def test_a_cleared_description_is_not_filled_again(client, admin, tmp_path):
    publish_synthetic()
    load(items_file(tmp_path, {"code": "0101", "description": "Dosyadan"}))
    edit(client, admin, "0101", description=None)

    load(items_file(tmp_path, {"code": "0101", "description": "Dosyadan"}))

    assert node("0101").description_detail == ""


@pytest.mark.parametrize(
    "row",
    [
        {"unit": "Adet"},
        {"code": "01", "section_no": "1"},
        {"code": "01.01", "description": "x"},
        {"code": "0101", "unit": "Adet"},
        {"section_no": "1", "limit": "3"},
        {"code": HORSE, "unit": "adet"},
        {"code": HORSE, "limit": "1000"},
        {"code": HORSE, "limit": "%5"},
        {"section_no": "1" * 5000},
    ],
)
def test_a_bad_row_rejects_the_whole_file(tmp_path, row):
    load_synthetic()
    path = items_file(tmp_path, {"code": DONKEY, "unit": "Adet"}, row)

    with pytest.raises(CommandError, match="reddedildi"):
        load(path)

    assert node(DONKEY).unit == ""


def test_a_duplicate_row_and_a_wrong_header_are_refused(tmp_path):
    load_synthetic()
    twice = items_file(tmp_path, {"code": HORSE}, {"code": HORSE})
    with pytest.raises(CommandError, match="Tekrar eden"):
        load(twice)
    header = tmp_path / "header.csv"
    header.write_text("code,unit\n", encoding="utf-8")
    with pytest.raises(CommandError, match="başlık"):
        load(header)


def test_a_very_long_description_is_read(tmp_path):
    load_synthetic()
    text = "not " * 45_000

    load(items_file(tmp_path, {"section_no": "1", "description": text}))

    assert len(node(1).description_detail) == len(text.strip())


# Tree import and the next year


def test_a_tree_import_keeps_values_and_markers(client, admin, tmp_path):
    load_synthetic()
    load(
        items_file(
            tmp_path,
            {"code": DONKEY, "unit": "Adet", "limit": "3", "description": "Dosya"},
            {"section_no": "10", "description": "Bölüm on"},
            {"code": "10", "description": "Fasıl on"},
        ),
    )
    edit(client, admin, HORSE, unit="Baş", legal_limit="12", description="Elle")
    edit(client, admin, DONKEY, description=None)

    def text_in_file(data, row):
        # The tree has its own text for what was edited, and for another row.
        if data["code"] in (HORSE, DONKEY, "0101"):
            data["description_detail"] = "Ağaçtan"

    # Once with the null texts of the real file, once with texts.
    for tree in (TREE, tree_with(tmp_path, text_in_file)):
        call_command("import_tariff", str(tree), edition=2026)

    horse, donkey = node(HORSE), node(DONKEY)
    assert (horse.unit, horse.legal_limit, horse.description_detail) == (
        "Baş",
        12,
        "Elle",
    )
    assert horse.unit_by_hand
    assert horse.legal_limit_by_hand
    assert horse.description_by_hand
    assert horse.edited_by_id
    assert horse.edited_at
    # Cleared by hand: the file's text does not come back.
    assert (donkey.description_detail, donkey.description_by_hand) == ("", True)
    assert (donkey.unit, donkey.legal_limit, donkey.unit_by_hand) == ("Adet", 3, False)
    assert node("0101").description_detail == "Ağaçtan"
    assert node(10).description_detail == "Bölüm on"
    assert node("10").description_detail == "Fasıl on"
    # And the null texts blank nothing.
    call_command("import_tariff", str(TREE), edition=2026)
    assert node("0101").description_detail == "Ağaçtan"


def test_a_tree_import_names_the_hand_edits_it_would_drop(client, admin, tmp_path):
    from io import StringIO  # noqa: PLC0415

    load_synthetic()
    edit(client, admin, DONKEY, unit="Baş")
    tree = tree_with(tmp_path, lambda data, row: data["code"] != DONKEY)
    out = StringIO()

    call_command("import_tariff", str(tree), edition=2026, dry_run=True, stdout=out)

    assert f"{DONKEY}: Ölçü Birimi" in out.getvalue()


def test_a_new_year_copies_the_description_only(client, admin, tmp_path):
    publish_synthetic()
    load(
        items_file(
            tmp_path,
            {"code": HORSE, "unit": "Adet", "limit": "3", "description": "Kaynak"},
            {"section_no": "10", "description": "Bölüm on"},
            {"code": "0101", "description": "Silinecek"},
        ),
    )
    edit(client, admin, DONKEY, description="Elle", unit="Baş")
    edit(client, admin, "0101", description=None)

    def text_in_file(data, row):
        if data["code"] in (HORSE, DONKEY, "0101"):
            data["description_detail"] = "Yeni ağaç"

    call_command("import_tariff", str(tree_with(tmp_path, text_in_file)), edition=2027)

    horse, donkey, heading = (node(k, 2027) for k in (HORSE, DONKEY, "0101"))
    # A source value gives way to the new file's; a hand edit does not.
    assert (horse.description_detail, horse.description_by_hand) == ("Yeni ağaç", False)
    assert (donkey.description_detail, donkey.description_by_hand) == ("Elle", True)
    assert (heading.description_detail, heading.description_by_hand) == ("", True)
    assert node(10, 2027).description_detail == "Bölüm on"
    assert node("10", 2027).description_detail == ""
    for row in (horse, donkey):
        assert (row.unit, row.legal_limit, row.unit_by_hand) == ("", None, False)
        assert row.edited_at is None


def test_an_item_new_in_a_later_tree_import_also_takes_the_description(
    client,
    admin,
    tmp_path,
):
    publish_synthetic()
    edit(client, admin, DONKEY, description="Elle")
    without = tree_with(tmp_path, lambda data, row: data["code"] != DONKEY)
    call_command("import_tariff", str(without), edition=2027)

    call_command("import_tariff", str(TREE), edition=2027)

    assert node(DONKEY, 2027).description_detail == "Elle"


def test_a_draft_loaded_before_the_text_takes_it_at_the_next_tree_import(
    client,
    admin,
):
    publish_synthetic()
    call_command("import_tariff", str(TREE), edition=2027)
    edit(client, admin, HORSE, year=2027, unit="Baş")
    edit(client, admin, HORSE, description="Sonradan", unit="Adet")

    call_command("import_tariff", str(TREE), edition=2027)

    horse = node(HORSE, 2027)
    assert (horse.description_detail, horse.description_by_hand) == ("Sonradan", True)
    assert horse.unit == "Baş"


def test_a_rollback_brings_the_old_values_back(client, admin, tmp_path):
    publish_synthetic()
    edit(client, admin, HORSE, unit="Adet")
    publish_synthetic(2027)
    edit(client, admin, HORSE, year=2027, unit="Baş")

    call_command("publish_edition", 2026)

    assert client.get(f"/api/v1/nodes/{HORSE}/").json()["unit"] == "Adet"


# Panel upload


def test_the_panel_tries_and_imports_the_items_file(client, admin, tmp_path):
    publish_synthetic()
    content = items_file(tmp_path, {"code": HORSE, "unit": "Adet"}).read_bytes()
    response = upload(client, admin, items=content)
    assert response.status_code == HTTPStatus.CREATED, response.content
    assert response.json()["items_size"] == len(content)
    upload_id = response.json()["id"]

    tried = run(client, admin, upload_id, "items", dry_run=True)
    assert node(HORSE).unit == ""
    done = run(client, admin, upload_id, "items", dry_run=False)

    assert tried["state"] == done["state"] == "succeeded", done
    assert f"{HORSE} Ölçü Birimi: boş → 'Adet'" in tried["report"]
    assert done["dump"] == "before-2026-items.dump"
    assert node(HORSE).unit == "Adet"


def test_the_panel_shortens_long_lists_but_drops_none(
    client,
    admin,
    tmp_path,
    monkeypatch,
):
    publish_synthetic()
    edit(client, admin, DONKEY, unit="Baş")
    path = items_file(
        tmp_path,
        {"code": HORSE, "unit": "Adet", "limit": "5", "description": "Metin"},
        {"code": DONKEY, "unit": "Adet"},
        {"code": "999999999998", "unit": "Adet"},
        {"code": "999999999999", "unit": "Adet"},
    )
    monkeypatch.setattr("apps.yonetim.tasks.ITEMS_LIST_BUDGET", 20)
    upload_id = upload(client, admin, items=path.read_bytes()).json()["id"]

    report = run(client, admin, upload_id, "items", dry_run=True)["report"]

    for heading in (
        "Elle düzeltilmiş, dosyadaki değer farklı (1)",
        "Dosyada olup Cetvel'de olmayan (2)",
        "Cetvel'de olup dosyada olmayan (",
        "Değişen değerler (3)",
    ):
        assert heading in report
    assert "… ve 1 tane daha" in report
    assert "… ve 3 tane daha" in report
    # The command prints everything.
    full = load(path, dry_run=True)
    assert "tane daha" not in full
    assert "999999999999" in full


def test_the_panel_reports_a_rejected_items_file(client, admin):
    publish_synthetic()
    upload_id = upload(client, admin, items=b"a,b\n").json()["id"]

    failed = run(client, admin, upload_id, "items", dry_run=True)

    assert (failed["state"], failed["error"]) == ("failed", REJECTED)
    assert "başlık" in failed["report"]
