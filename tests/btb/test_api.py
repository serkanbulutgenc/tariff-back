"""The public BTB endpoint (tariff-infra#139)."""

from datetime import date
from datetime import timedelta
from http import HTTPStatus

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.btb import api as btb_api
from apps.btb.models import Btb
from apps.btb.models import BtbCode
from apps.btb.models import SyncRun
from apps.tariff.models import Edition
from apps.tariff.models import Level
from apps.tariff.models import Node
from config.api import api

pytestmark = pytest.mark.django_db

URL = "/api/v1/btb/"
HORSE = "010121000000"
POSITION = "0101"


@pytest.fixture(autouse=True)
def _on(settings):
    settings.BTB_ENABLED = True


@pytest.fixture
def edition():
    """A current Edition holding the horse and its Pozisyon; no search index needed."""
    current = Edition.objects.create(
        year=2026,
        is_current=True,
        published_at=timezone.now(),
    )
    heading = Node.objects.add_root(
        {
            "edition": current,
            "level": Level.HEADING,
            "code": POSITION,
            "name": "Canlı atlar",
            "leaf": False,
        },
    )
    Node.objects.add_child(
        heading,
        {
            "edition": current,
            "level": Level.GTIP,
            "code": HORSE,
            "name": "Safkan",
            "leaf": True,
        },
    )
    return current


def make(no, *codes, start=date(2025, 1, 1), missing_walks=0, **fields):
    btb = Btb.objects.create(
        no=no,
        description=f"Eşya {no}",
        rationale=f"Gerekçe {no}",
        validity_start=start,
        missing_walks=missing_walks,
        **fields,
    )
    for code in codes or (HORSE,):
        BtbCode.objects.create(btb=btb, code=code)
    return btb


def get(client, code=HORSE, **headers):
    return client.get(f"{URL}kod/{code}/", headers=headers)


def test_a_code_gets_its_btbs_in_the_agreed_shape(client, edition):
    make("2025-1", start=date(2025, 3, 4))

    response = get(client)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "count": 1,
        "synced_at": None,
        "results": [
            {
                "no": "2025-1",
                "validity_start": "2025-03-04",
                "description": "Eşya 2025-1",
                "rationale": "Gerekçe 2025-1",
            },
        ],
    }


def test_hidden_btbs_are_never_returned_nor_counted(client, edition):
    make("A", missing_walks=0)
    make("B", missing_walks=1)
    make("C", missing_walks=2)

    body = get(client).json()

    assert body["count"] == 2
    assert {r["no"] for r in body["results"]} == {"A", "B"}


def test_newest_validity_first_then_the_higher_number(client, edition):
    make("A", start=date(2024, 1, 1))
    make("B", start=date(2025, 1, 1))
    make("C", start=date(2025, 1, 1))

    assert [r["no"] for r in get(client).json()["results"]] == ["C", "B", "A"]


def test_the_list_is_capped_but_the_count_is_the_real_total(
    client,
    edition,
    monkeypatch,
):
    monkeypatch.setattr(btb_api, "MAX_RESULTS", 3)
    for i in range(5):
        make(f"N{i}", start=date(2025, 1, 1) + timedelta(days=i))

    body = get(client).json()

    assert body["count"] == 5
    assert [r["no"] for r in body["results"]] == ["N4", "N3", "N2"]


def test_the_cap_is_a_hundred(client, edition):
    assert btb_api.MAX_RESULTS == 100


def test_only_the_cited_code_not_the_ones_above_it(client, edition):
    make("ITEM", HORSE)
    make("ABOVE", POSITION)

    assert [r["no"] for r in get(client).json()["results"]] == ["ITEM"]
    assert [r["no"] for r in get(client, POSITION).json()["results"]] == ["ABOVE"]


def test_one_btb_citing_several_codes_shows_on_each(client, edition):
    make("TWO", HORSE, POSITION)

    assert get(client).json()["count"] == 1
    assert get(client, POSITION).json()["count"] == 1


def test_a_code_stored_but_not_in_the_edition_is_empty(client, edition):
    make("A", "999999999999")

    response = get(client, "999999999999")

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"count": 0, "synced_at": None, "results": []}


@pytest.mark.parametrize("code", ["abc", "0101.21", "01 01"])
def test_a_code_that_is_not_digits_is_empty(client, edition, code):
    make("A")

    response = get(client, code)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["count"] == 0


def test_with_no_current_edition_the_answer_is_empty_not_an_error(client):
    make("A")

    response = get(client)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["count"] == 0


def test_a_code_longer_than_twelve_is_refused(client, edition):
    assert get(client, "1" * 13).status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_synced_at_is_the_end_of_the_last_complete_walk(client, edition):
    now = timezone.now().replace(microsecond=0)
    SyncRun.objects.create(finished_at=now - timedelta(days=3), complete=True)
    last = SyncRun.objects.create(finished_at=now - timedelta(days=1), complete=True)
    SyncRun.objects.create(finished_at=now, complete=False)
    SyncRun.objects.create(complete=True)  # still open

    body = get(client).json()

    assert parse_datetime(body["synced_at"]) == last.finished_at


def test_cache_headers_and_conditional_request(client, edition):
    make("A")

    first = get(client)
    assert first["Cache-Control"] == "public, max-age=300"
    etag = first["ETag"]
    assert etag

    again = get(client, **{"If-None-Match": etag})
    assert again.status_code == HTTPStatus.NOT_MODIFIED

    make("B")
    changed = get(client, **{"If-None-Match": etag})
    assert changed.status_code == HTTPStatus.OK
    assert changed["ETag"] != etag


def test_no_account_is_needed(client, edition):
    assert get(client, **{"X-Session-Token": "x"}).status_code == HTTPStatus.OK


def test_switched_off_nothing_exists(client, settings, edition):
    make("A")
    settings.BTB_ENABLED = False

    for path in ("", f"kod/{HORSE}/", "kod/x/", "other/"):
        for variant in (f"{URL}{path}", f"{URL}{path}".rstrip("/")):
            response = client.get(variant)
            assert response.status_code == HTTPStatus.NOT_FOUND, variant
            assert response.json()["code"] == "not_found"


def test_switched_off_the_schema_does_not_mention_it(settings):
    settings.BTB_ENABLED = False
    off = str(api.get_openapi_schema()["paths"])
    settings.BTB_ENABLED = True
    on = str(api.get_openapi_schema()["paths"])

    assert "/api/v1/btb/" not in off
    assert "/api/v1/btb/kod/{code}/" in on
    assert "list_btb_for_code" in on
