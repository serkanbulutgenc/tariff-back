import json
from http import HTTPStatus
from pathlib import Path

import pytest
from django.core.management import call_command

from config.api import api
from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db

ROOT = Path(__file__).parent.parent


@pytest.fixture
def published():
    publish_synthetic()


def names(rows):
    return [row["name"] for row in rows]


def test_sections(client, published):
    body = client.get("/api/v1/sections/").json()

    assert body["edition"] == 2026
    assert [s["no"] for s in body["sections"]] == [1, 10, 15]


def test_section_10_and_chapter_10_are_different_things(client, published):
    section = client.get("/api/v1/sections/10/").json()
    chapter = client.get("/api/v1/nodes/10/").json()

    assert section["name"] == "Sentetik kâğıt hamuru"
    assert [c["code"] for c in section["children"]] == ["10"]
    assert chapter["name"] == "Hububat"
    assert chapter["level"] == "chapter"


def test_grouping_rows_nest_down_to_the_first_coded_row(client, published):
    body = client.get("/api/v1/nodes/0101/").json()

    horses, donkeys = body["children"]
    assert horses["kind"] == "grouping"
    assert horses["code"] is None
    assert names(horses["children"]) == ["Damızlıklar", "Diğerleri:"]
    # The coded row's own children belong to its page.
    assert horses["children"][1]["children"] == []
    assert donkeys["code"] == "010130000000"


def test_ancestors_include_grouping_rows(client, published):
    body = client.get("/api/v1/nodes/010129100000/").json()

    assert body["level"] == "gtip"
    assert body["is_leaf"] is True
    assert body["children"] == []
    assert [(a["kind"], a["no"], a["code"], a["name"]) for a in body["ancestors"]] == [
        ("section", 1, None, "Sentetik canlı hayvanlar"),
        ("node", None, "01", "Canlı hayvanlar"),
        ("node", None, "0101", "Canlı atlar, eşekler:"),
        ("grouping", None, None, "Atlar:"),
        ("node", None, "010129", "Diğerleri:"),
        ("grouping", None, None, "Kasaplık olanlar:"),
        ("grouping", None, None, "Yerli:"),
    ]


@pytest.mark.parametrize(
    ("code", "children"),
    [
        ("01", ["0101", "010200", "010900000000"]),
        ("010200", ["010210"]),
        ("77", []),
    ],
)
def test_skipped_levels(client, published, code, children):
    body = client.get(f"/api/v1/nodes/{code}/").json()

    assert [c["code"] for c in body["children"]] == children


@pytest.mark.parametrize(
    ("url", "status", "code"),
    [
        ("/api/v1/nodes/999999/", HTTPStatus.NOT_FOUND, "node_not_found"),
        ("/api/v1/nodes/1/", HTTPStatus.NOT_FOUND, "node_not_found"),
        ("/api/v1/nodes/abc/", HTTPStatus.NOT_FOUND, "node_not_found"),
        ("/api/v1/sections/2/", HTTPStatus.NOT_FOUND, "node_not_found"),
        ("/api/v1/sections/99999999999/", HTTPStatus.NOT_FOUND, "node_not_found"),
        ("/api/v1/sections/abc/", HTTPStatus.UNPROCESSABLE_ENTITY, "validation_error"),
        ("/api/v1/nothing/", HTTPStatus.NOT_FOUND, "not_found"),
    ],
)
def test_errors_share_one_shape(client, published, url, status, code):
    response = client.get(url)

    assert response.status_code == status
    body = response.json()
    assert set(body) == {"code", "message", "details"}
    assert body["code"] == code


def test_index_lists_every_coded_node_for_the_sitemap(client, published):
    body = client.get("/api/v1/nodes/index/").json()

    codes = [row["code"] for row in body["results"]]
    # Coded nodes only: no sections and no grouping rows.
    assert all(code.isdigit() for code in codes)
    assert codes == sorted(codes)
    assert {"01", "0101", "010129", "010129100000"} <= set(codes)
    assert body["edition"] == 2026
    assert (body["count"], body["page"], body["page_size"]) == (len(codes), 1, 5000)


def test_index_is_paginated(client, published):
    everything = client.get("/api/v1/nodes/index/").json()["results"]

    pages = [
        client.get(f"/api/v1/nodes/index/?page={page}&page_size=10").json()
        for page in range(1, len(everything) // 10 + 3)
    ]

    assert [row for page in pages for row in page["results"]] == everything
    assert all(page["count"] == len(everything) for page in pages)
    assert [page["page"] for page in pages[:2]] == [1, 2]
    assert len(pages[0]["results"]) == 10
    assert pages[-1]["results"] == []


@pytest.mark.parametrize(
    "query",
    ["page=0", "page=abc", "page=99999999999", "page_size=0", "page_size=5001"],
)
def test_index_rejects_bad_paging(client, published, query):
    response = client.get(f"/api/v1/nodes/index/?{query}")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "validation_error"


def test_unexpected_errors_share_the_shape(client, published, monkeypatch):
    def boom(node):
        raise RuntimeError

    monkeypatch.setattr("apps.tariff.api.children_of", boom)

    response = client.get("/api/v1/nodes/01/")

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.json()["code"] == "server_error"


def test_missing_trailing_slash_still_redirects(client, published):
    response = client.get("/api/v1/nodes/01")

    assert response.status_code == HTTPStatus.MOVED_PERMANENTLY
    assert response.url == "/api/v1/nodes/01/"


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/sections/",
        "/api/v1/sections/1/",
        "/api/v1/nodes/01/",
        "/api/v1/nodes/index/",
        "/api/v1/meta/",
    ],
)
def test_conditional_requests(client, published, url):
    first = client.get(url)
    etag = first["ETag"]

    cached = client.get(url, headers={"if-none-match": etag})

    assert first["Cache-Control"] == "public, max-age=300"
    assert cached.status_code == HTTPStatus.NOT_MODIFIED
    assert cached["ETag"] == etag
    call_command("publish_edition", 2026)
    assert client.get(url, headers={"if-none-match": etag}).status_code == HTTPStatus.OK


def test_openapi_snapshot_is_current(settings):
    # The snapshot describes the whole contract, what is switched off included.
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    settings.YAZI_ENABLED = True
    settings.BTB_ENABLED = True
    snapshot = json.loads((ROOT / "openapi.json").read_text())

    assert snapshot == json.loads(json.dumps(api.get_openapi_schema())), (
        "Stale openapi.json; run: just openapi"
    )
