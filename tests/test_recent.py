"""Son Ziyaretler on the server (tariff-infra#68)."""

import json
from http import HTTPStatus

import pytest
from django.core.cache import cache
from django.core.management import call_command

from apps.me.models import RecentVisit
from config.api import api
from tests.synthetic import publish_synthetic
from tests.test_auth import register
from tests.test_auth import signup
from tests.test_favorites import HORSE
from tests.test_favorites import assert_private
from tests.test_favorites import load_next_year
from tests.test_favorites import member

pytestmark = pytest.mark.django_db

URL = "/api/v1/me/recent/"


@pytest.fixture(autouse=True)
def _membership_on(settings):
    settings.MEMBERSHIP_ENABLED = True
    cache.clear()


@pytest.fixture
def published():
    publish_synthetic()


@pytest.fixture
def token(client, published):
    return register(client)


def call(client, method, token=None, **extra):
    if token:
        extra["HTTP_X_SESSION_TOKEN"] = token
    return getattr(client, method)(URL, **extra)


def record(client, token, *codes):
    return call(
        client,
        "post",
        token,
        data={"codes": list(codes)},
        content_type="application/json",
    )


def listed(client, token, **extra):
    response = call(client, "get", token, **extra)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def codes(client, token):
    return [r["code"] for r in listed(client, token)["results"]]


def fill(count):
    """Visits of codes that no edition has."""
    RecentVisit.objects.bulk_create(
        RecentVisit(member=member(), code=f"{9_000_000 + i}", name=f"Eski {i}")
        for i in range(count)
    )


def test_record_list_and_clear(client, token):
    recorded = record(client, token, HORSE, "0101")
    body = listed(client, token)

    assert recorded.status_code == HTTPStatus.NO_CONTENT, recorded.content
    assert_private(recorded)
    assert [r["code"] for r in body["results"]] == [HORSE, "0101"]
    assert body["results"][1] == {
        "code": "0101",
        "saved_at": body["results"][1]["saved_at"],
        "name": "Canlı atlar, eşekler:",
        "level": "heading",
        "found": True,
    }
    assert {k: v for k, v in body.items() if k != "results"} == {
        "edition": 2026,
        "count": 2,
        "page": 1,
        "page_size": 20,
        "missing_count": 0,
    }

    cleared = call(client, "delete", token)
    again = call(client, "delete", token)

    assert cleared.status_code == again.status_code == HTTPStatus.NO_CONTENT
    assert_private(cleared)
    assert codes(client, token) == []


def test_a_kod_opened_again_moves_to_the_front(client, token):
    record(client, token, "01")
    record(client, token, "0101")

    record(client, token, "01")

    assert codes(client, token) == ["01", "0101"]
    assert RecentVisit.objects.count() == 2


def test_only_the_newest_50_are_kept(client, token):
    fill(49)
    record(client, token, "0101")
    assert RecentVisit.objects.count() == 50

    response = record(client, token, "01", HORSE)

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert RecentVisit.objects.count() == 50
    assert codes(client, token)[:3] == ["01", HORSE, "0101"]
    # The two oldest went.
    assert not RecentVisit.objects.filter(code__in=["9000000", "9000001"])


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"codes": []},
        {"codes": ["01", "01"]},
        {"codes": [str(1000 + i) for i in range(51)]},
        {"codes": ["abc"]},
        {"codes": ["0101210000001"]},
        {"codes": "01"},
    ],
)
def test_what_is_not_a_list_of_kods_is_refused(client, token, payload):
    response = call(
        client,
        "post",
        token,
        data=payload,
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content
    assert response.json()["code"] == "validation_error"
    assert_private(response)
    assert not RecentVisit.objects.exists()


@pytest.mark.parametrize("code", ["999999", "1"])
def test_only_a_coded_node_is_recorded(client, token, code):
    response = record(client, token, code)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "node_not_found"
    assert_private(response)
    assert not RecentVisit.objects.exists()


def test_a_merged_list_passes_over_kods_that_are_gone(client, token):
    response = record(client, token, "999999999999", "0101", "1")

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert codes(client, token) == ["0101"]


def test_visits_are_private_to_their_member(client, token):
    record(client, token, "0101")
    other = register(client, "baska@example.com")

    assert listed(client, other)["count"] == 0
    record(client, other, "01")
    call(client, "delete", other)

    assert codes(client, token) == ["0101"]


@pytest.mark.parametrize("method", ["get", "post", "delete"])
def test_a_missing_or_wrong_token_is_401(client, published, method):
    unverified = signup(client).json()["meta"]["session_token"]
    extra = {}
    if method == "post":
        extra = {"data": {"codes": ["01"]}, "content_type": "application/json"}

    for token in (None, "yanlis", unverified):
        response = call(client, method, token, **extra)
        assert response.status_code == HTTPStatus.UNAUTHORIZED
        assert response.json()["code"] == "not_authenticated"
        assert_private(response)


def test_pages_of_20(client, token):
    fill(21)

    second = listed(client, token, data={"page": 2})

    assert (second["count"], len(second["results"])) == (21, 1)
    assert second["missing_count"] == 21


def test_publishing_a_new_edition_refreshes_the_snapshots(client, token, tmp_path):
    record(client, token, "0101", HORSE)
    load_next_year(tmp_path)

    call_command("publish_edition", 2027)

    body = listed(client, token)
    assert body["missing_count"] == 1
    kept, gone = body["results"]
    assert (kept["name"], kept["found"]) == ("Atlar ve eşekler:", True)
    assert (gone["name"], gone["found"]) == ("Damızlıklar", False)
    assert RecentVisit.objects.get(code="0101").name == "Atlar ve eşekler:"


def test_deleting_the_account_deletes_its_visits(client, token):
    record(client, token, "0101")

    member().delete()

    assert not RecentVisit.objects.exists()


def test_the_schema_tells_how_to_authenticate():
    schema = json.loads(json.dumps(api.get_openapi_schema()))

    operations = schema["paths"][URL]
    assert set(operations) == {"get", "post", "delete"}
    for operation in operations.values():
        assert operation["security"]
        assert operation["tags"] == ["me"]


def test_nothing_of_it_exists_while_membership_is_off(client, settings, published):
    settings.MEMBERSHIP_ENABLED = False

    for method in ("get", "post", "delete"):
        assert call(client, method).status_code == HTTPStatus.NOT_FOUND
    text = json.dumps(client.get("/api/v1/openapi.json").json())
    assert "Recent" not in text
    assert "recent" not in text
