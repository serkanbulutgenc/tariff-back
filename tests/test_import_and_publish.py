import copy
import json
from http import HTTPStatus
from pathlib import Path

import pytest
from django.core.management import CommandError
from django.core.management import call_command

from apps.tariff.models import Edition
from apps.tariff.models import Node

pytestmark = pytest.mark.django_db

TREE = Path(__file__).parent / "fixtures" / "synthetic" / "tree.json"


def load(path=TREE, year=2026):
    call_command("import_tariff", str(path), edition=year)


def tree_with(tmp_path, change) -> Path:
    document = copy.deepcopy(json.loads(TREE.read_text()))
    change(document["tariffs"])
    path = tmp_path / "tree.json"
    path.write_text(json.dumps(document))
    return path


def test_import_creates_a_draft_that_visitors_cannot_see(client):
    load()

    assert not Edition.objects.get(year=2026).is_current
    assert client.get("/api/v1/sections/").status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert client.get("/api/v1/nodes/01/").status_code == HTTPStatus.SERVICE_UNAVAILABLE


def test_publish_switches_the_current_edition(client, tmp_path):
    load()
    call_command("publish_edition", 2026)
    renamed = tree_with(
        tmp_path,
        lambda roots: roots[0]["data"].update(name="Yeni ad"),
    )
    load(renamed, year=2027)
    assert client.get("/api/v1/sections/").json()["edition"] == 2026

    call_command("publish_edition", 2027)

    body = client.get("/api/v1/sections/").json()
    assert body["edition"] == 2027
    assert body["sections"][0] == {"no": 1, "name": "Yeni ad"}
    assert Edition.objects.filter(is_current=True).count() == 1
    assert client.get("/api/v1/nodes/01/").json()["edition"] == 2027


def test_publishing_a_missing_edition_fails():
    with pytest.raises(CommandError):
        call_command("publish_edition", 2030)


def test_a_draft_can_be_imported_again():
    load()
    rows = Node.objects.count()

    load()

    assert Node.objects.count() == rows
    assert Edition.objects.count() == 1


def test_a_published_edition_is_read_only():
    load()
    call_command("publish_edition", 2026)

    with pytest.raises(CommandError, match="salt okunur"):
        load()


def first_chapter(roots):
    return roots[0]["children"][0]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: first_chapter(r)["data"].pop("name"), "eksik alan: name"),
        (
            lambda r: first_chapter(r)["data"].update(node_type="BOOK"),
            "bilinmeyen node_type",
        ),
        (
            lambda r: r[0]["data"].update(children=r[0].pop("children")),
            "bilinmeyen alan: children",
        ),
        (lambda r: first_chapter(r)["data"].update(code=""), "kodsuz"),
        (lambda r: first_chapter(r)["data"].update(code="01.01"), "rakam"),
        (lambda r: r[0]["data"].update(code="22"), "Bölüm No"),
        (lambda r: r[1]["data"].update(code="1"), "Tekrar eden"),
        (lambda r: first_chapter(r)["data"].update(code="10"), "Tekrar eden"),
    ],
)
def test_a_rejected_file_writes_nothing(tmp_path, change, message):
    path = tree_with(tmp_path, change)

    with pytest.raises(CommandError, match=message):
        load(path)

    assert not Edition.objects.exists()
    assert not Node.objects.exists()
