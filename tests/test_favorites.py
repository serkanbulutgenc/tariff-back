"""Favoriler, and the /api/v1/me/ foundation under them (tariff-infra#66)."""

import json
import shutil
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command

from apps.me.models import Favorite
from config.api import api
from tests.synthetic import GROUPS
from tests.synthetic import RATES
from tests.synthetic import TREE
from tests.synthetic import publish_synthetic
from tests.test_auth import register
from tests.test_auth import signup

pytestmark = pytest.mark.django_db

URL = "/api/v1/me/favorites/"
HORSE = "010121000000"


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


def call(client, method, path="", token=None, **extra):
    if token:
        extra["HTTP_X_SESSION_TOKEN"] = token
    return getattr(client, method)(f"{URL}{path}", **extra)


def add(client, token, code):
    return call(client, "put", f"{code}/", token)


def listed(client, token, **extra):
    response = call(client, "get", token=token, **extra)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def member():
    return get_user_model().objects.get()


def fill(count):
    """Favorites of codes that no edition has."""
    Favorite.objects.bulk_create(
        Favorite(member=member(), code=f"{9_000_000 + i}", name=f"Eski {i}")
        for i in range(count)
    )


def assert_private(response):
    assert response["Cache-Control"] == "private, no-store"
    assert not response.has_header("ETag")


def test_add_list_and_remove(client, token):
    added = add(client, token, "0101")
    add(client, token, HORSE)
    body = listed(client, token)

    assert added.status_code == HTTPStatus.OK, added.content
    assert_private(added)
    record = added.json()
    assert record == {
        "code": "0101",
        "saved_at": record["saved_at"],
        "name": "Canlı atlar, eşekler:",
        "level": "heading",
        "found": True,
    }
    assert [r["code"] for r in body["results"]] == [HORSE, "0101"]
    assert body["results"][1] == record
    assert {k: v for k, v in body.items() if k != "results"} == {
        "edition": 2026,
        "count": 2,
        "page": 1,
        "page_size": 20,
        "missing_count": 0,
    }

    removed = call(client, "delete", "0101/", token)
    again = call(client, "delete", "0101/", token)

    assert removed.status_code == again.status_code == HTTPStatus.NO_CONTENT
    assert_private(removed)
    assert [r["code"] for r in listed(client, token)["results"]] == [HORSE]


def test_put_is_idempotent(client, token):
    first = add(client, token, "01").json()
    add(client, token, "0101")

    second = add(client, token, "01")

    assert second.status_code == HTTPStatus.OK
    assert second.json() == first
    assert [r["code"] for r in listed(client, token)["results"]] == ["0101", "01"]


@pytest.mark.parametrize("code", ["999999", "1", "abc", "0101210000001"])
def test_only_a_coded_node_can_be_saved(client, token, code):
    # "1" is the Bölüm No of the first section, which has no Kod.
    response = add(client, token, code)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "node_not_found"
    assert_private(response)
    assert not Favorite.objects.exists()


def test_favorites_are_private_to_their_member(client, token):
    add(client, token, "0101")
    other = register(client, "baska@example.com")

    assert listed(client, other)["count"] == 0
    call(client, "delete", "0101/", other)
    assert listed(client, token)["count"] == 1


@pytest.mark.parametrize("method", ["get", "put", "delete"])
def test_a_missing_or_wrong_token_is_401(client, published, method):
    path = "" if method == "get" else "0101/"
    unverified = signup(client).json()["meta"]["session_token"]

    for token in (None, "yanlis", unverified):
        response = call(client, method, path, token)
        assert response.status_code == HTTPStatus.UNAUTHORIZED
        assert response.json()["code"] == "not_authenticated"
        assert_private(response)


def test_a_django_session_cookie_is_not_enough(client, token):
    client.force_login(member())

    assert call(client, "get").status_code == HTTPStatus.UNAUTHORIZED


def test_pages_of_20_newest_first(client, token):
    fill(21)

    first = listed(client, token)
    second = listed(client, token, data={"page": 2})

    assert (first["count"], len(first["results"])) == (21, 20)
    assert [r["code"] for r in second["results"]] == ["9000000"]
    assert first["results"][0]["code"] == "9000020"
    # Over the whole collection, not only this page.
    assert second["missing_count"] == 21
    assert listed(client, token, data={"page": 3})["results"] == []
    response = call(client, "get", token=token, data={"page": 10**20})
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "validation_error"
    assert_private(response)


def test_at_most_200(client, token):
    fill(199)
    assert add(client, token, "0101").status_code == HTTPStatus.OK

    response = add(client, token, "01")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "limit_reached"
    assert body["details"] == [{"kind": "favorites", "limit": 200}]
    assert "200" in body["message"]
    assert Favorite.objects.count() == 200
    # What is already saved can be put again.
    assert add(client, token, "0101").status_code == HTTPStatus.OK


def renamed_and_removed(tmp_path):
    """The next year's package: 0101 renamed, the horse gone."""
    document = json.loads(TREE.read_text())

    def change(rows):
        for row in list(rows):
            if row["data"]["code"] == HORSE:
                rows.remove(row)
                continue
            if row["data"]["code"] == "0101":
                row["data"]["name"] = "Atlar ve eşekler:"
            change(row.get("children", []))

    change(document["tariffs"])
    path = tmp_path / "tree.json"
    path.write_text(json.dumps(document))
    rates = RATES.read_text(encoding="utf-8").splitlines(keepends=True)
    (tmp_path / "rates.csv").write_text(
        "".join(line for line in rates if not line.startswith(HORSE)),
        encoding="utf-8",
    )
    shutil.copy(GROUPS, tmp_path / "groups.csv")
    return path


def load_next_year(tmp_path):
    tree = renamed_and_removed(tmp_path)
    call_command("import_tariff", str(tree), edition=2027)
    call_command("import_rates", str(tmp_path / "rates.csv"), edition=2027)


def test_publishing_a_new_edition_refreshes_the_snapshots(client, token, tmp_path):
    add(client, token, HORSE)
    add(client, token, "0101")
    load_next_year(tmp_path)
    # A draft changes nothing.
    assert listed(client, token)["missing_count"] == 0

    call_command("publish_edition", 2027)

    body = listed(client, token)
    assert (body["edition"], body["missing_count"]) == (2027, 1)
    kept, gone = body["results"]
    assert (kept["name"], kept["found"]) == ("Atlar ve eşekler:", True)
    assert gone == {
        "code": HORSE,
        "saved_at": gone["saved_at"],
        "name": "Damızlıklar",
        "found": False,
    }
    assert Favorite.objects.get(code="0101").name == "Atlar ve eşekler:"
    # A vanished Kod can still be removed, and putting it again keeps it.
    assert add(client, token, HORSE).json() == gone
    assert call(client, "delete", f"{HORSE}/", token).status_code == (
        HTTPStatus.NO_CONTENT
    )
    assert listed(client, token)["missing_count"] == 0


def test_get_writes_nothing(client, token):
    add(client, token, "0101")
    Favorite.objects.update(name="Eski ad")

    assert listed(client, token)["results"][0]["name"] == "Canlı atlar, eşekler:"
    assert Favorite.objects.get().name == "Eski ad"


def test_without_a_published_edition(client):
    token = register(client)

    response = call(client, "get", token=token)

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json()["code"] == "data_unavailable"
    assert_private(response)


def test_deleting_the_account_deletes_its_favorites(client, token):
    add(client, token, "0101")

    member().delete()

    assert not Favorite.objects.exists()


def test_the_schema_tells_how_to_authenticate():
    schema = json.loads(json.dumps(api.get_openapi_schema()))

    operation = schema["paths"]["/api/v1/me/favorites/{code}/"]["put"]
    (name,) = operation["security"][0]
    scheme = schema["components"]["securitySchemes"][name]
    assert (scheme["in"], scheme["name"]) == ("header", "X-Session-Token")
    assert operation["tags"] == ["me"]


def test_the_schema_says_nothing_of_membership_while_off(client, settings):
    settings.MEMBERSHIP_ENABLED = False

    schema = client.get("/api/v1/openapi.json").json()

    assert not [path for path in schema["paths"] if "/me/" in path]
    assert "securitySchemes" not in schema["components"]
    text = json.dumps(schema)
    assert "Favorite" not in text
    assert "Session" not in text
    assert "/api/v1/nodes/{code}/" in schema["paths"]
