"""Listeler (tariff-infra#67)."""

import json
from http import HTTPStatus

import pytest
from django.core.cache import cache
from django.core.management import call_command

from apps.me.models import CodeList
from apps.me.models import ListEntry
from config.api import api
from tests.synthetic import publish_synthetic
from tests.test_auth import register
from tests.test_auth import signup
from tests.test_favorites import HORSE
from tests.test_favorites import assert_private
from tests.test_favorites import load_next_year
from tests.test_favorites import member

pytestmark = pytest.mark.django_db

URL = "/api/v1/me/lists/"
NOBODY = "00000000-0000-4000-8000-000000000000"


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


def call(client, method, path="", token=None, body=None, **extra):
    if token:
        extra["HTTP_X_SESSION_TOKEN"] = token
    if body is not None:
        extra["data"] = json.dumps(body)
        extra["content_type"] = "application/json"
    response = getattr(client, method)(f"{URL}{path}", **extra)
    assert_private(response)
    return response


def create(client, token, name="İthalat"):
    response = call(client, "post", token=token, body={"name": name})
    assert response.status_code == HTTPStatus.CREATED, response.content
    return response.json()["id"]


def lists(client, token, **extra):
    response = call(client, "get", token=token, **extra)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def entries(client, token, list_id, **extra):
    response = call(client, "get", f"{list_id}/entries/", token, **extra)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def codes(client, token, list_id):
    return [r["code"] for r in entries(client, token, list_id)["results"]]


def put(client, token, list_id, code, body=None):
    return call(client, "put", f"{list_id}/entries/{code}/", token, body)


def patch(client, token, list_id, code, body):
    return call(client, "patch", f"{list_id}/entries/{code}/", token, body)


def drop(client, token, list_id, code):
    return call(client, "delete", f"{list_id}/entries/{code}/", token)


def assert_limit(response, kind, limit):
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content
    body = response.json()
    assert body["code"] == "limit_reached"
    assert body["details"] == [{"kind": kind, "limit": limit}]
    assert str(limit) in body["message"]


def assert_invalid(response):
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content
    assert response.json()["code"] == "validation_error"


def test_create_rename_and_delete(client, token):
    response = call(client, "post", token=token, body={"name": "  Atlar  "})
    assert response.status_code == HTTPStatus.CREATED, response.content
    first = response.json()
    second = create(client, token, "Eşekler")

    assert first == {
        "id": first["id"],
        "name": "Atlar",
        "created_at": first["created_at"],
        "entry_count": 0,
    }
    body = lists(client, token)
    # Newest first.
    assert [row["id"] for row in body["results"]] == [second, first["id"]]
    assert {k: v for k, v in body.items() if k != "results"} == {
        "edition": 2026,
        "count": 2,
        "page": 1,
        "page_size": 20,
        "missing_count": 0,
    }

    put(client, token, first["id"], "0101")
    renamed = call(client, "patch", f"{first['id']}/", token, {"name": "Tay"})

    assert renamed.status_code == HTTPStatus.OK, renamed.content
    assert renamed.json() == first | {"name": "Tay", "entry_count": 1}

    removed = call(client, "delete", f"{first['id']}/", token)
    again = call(client, "delete", f"{first['id']}/", token)

    assert removed.status_code == HTTPStatus.NO_CONTENT
    assert again.status_code == HTTPStatus.NOT_FOUND
    assert again.json()["code"] == "list_not_found"
    assert [row["id"] for row in lists(client, token)["results"]] == [second]
    assert not ListEntry.objects.exists()


@pytest.mark.parametrize("name", ["", "   ", "a" * 101, "a\x00b", None])
def test_a_list_needs_a_short_name(client, token, name):
    list_id = create(client, token)

    assert_invalid(call(client, "post", token=token, body={"name": name}))
    assert_invalid(call(client, "patch", f"{list_id}/", token, {"name": name}))
    assert CodeList.objects.get().name == "İthalat"


def test_at_most_20_lists(client, token):
    for i in range(20):
        create(client, token, f"Liste {i}")

    assert_limit(call(client, "post", token=token, body={"name": "x"}), "lists", 20)
    assert CodeList.objects.count() == 20


def test_entries_keep_the_order_they_are_added_in(client, token):
    list_id = create(client, token)

    added = put(client, token, list_id, "0101", {"note": " ilk parti "})
    put(client, token, list_id, HORSE)

    assert added.status_code == HTTPStatus.OK, added.content
    record = added.json()
    assert record == {
        "code": "0101",
        "saved_at": record["saved_at"],
        "note": "ilk parti",
        "name": "Canlı atlar, eşekler:",
        "level": "heading",
        "found": True,
    }
    body = entries(client, token, list_id)
    assert body["results"][0] == record
    assert "note" not in body["results"][1]
    assert [r["code"] for r in body["results"]] == ["0101", HORSE]
    assert (body["count"], body["missing_count"], body["edition"]) == (2, 0, 2026)


def test_the_same_kod_once_in_a_list_and_in_many_lists(client, token):
    first = create(client, token, "A")
    second = create(client, token, "B")
    put(client, token, first, "0101", {"note": "n"})
    put(client, token, first, "01")

    again = put(client, token, first, "0101")

    assert again.json()["note"] == "n"
    assert codes(client, token, first) == ["0101", "01"]
    assert put(client, token, first, "0101", {"note": "m"}).json()["note"] == "m"
    assert put(client, token, second, "0101").status_code == HTTPStatus.OK
    assert codes(client, token, second) == ["0101"]


@pytest.mark.parametrize("code", ["999999", "1", "abc"])
def test_only_a_coded_node_can_be_listed(client, token, code):
    list_id = create(client, token)

    response = put(client, token, list_id, code)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "node_not_found"
    assert not ListEntry.objects.exists()


def test_reorder_and_remove(client, token):
    list_id = create(client, token)
    for code in ["01", "0101", HORSE]:
        put(client, token, list_id, code)

    assert patch(client, token, list_id, HORSE, {"position": 0}).status_code == (
        HTTPStatus.OK
    )
    assert codes(client, token, list_id) == [HORSE, "01", "0101"]
    patch(client, token, list_id, HORSE, {"position": 1})
    assert codes(client, token, list_id) == ["01", HORSE, "0101"]
    # Past the end is the end.
    patch(client, token, list_id, "01", {"position": 10**30})
    assert codes(client, token, list_id) == [HORSE, "0101", "01"]
    assert_invalid(patch(client, token, list_id, "01", {"position": -1}))

    assert drop(client, token, list_id, "0101").status_code == HTTPStatus.NO_CONTENT
    assert drop(client, token, list_id, "0101").status_code == HTTPStatus.NO_CONTENT

    assert codes(client, token, list_id) == [HORSE, "01"]
    assert list(ListEntry.objects.values_list("position", flat=True)) == [0, 1]
    put(client, token, list_id, "0101")
    assert codes(client, token, list_id) == [HORSE, "01", "0101"]


def test_change_and_clear_a_note(client, token):
    list_id = create(client, token)
    put(client, token, list_id, "0101", {"note": "n"})
    put(client, token, list_id, "01")

    changed = patch(client, token, list_id, "0101", {"note": "yeni"})

    assert changed.json()["note"] == "yeni"
    # A move alone leaves the note.
    assert patch(client, token, list_id, "0101", {"position": 1}).json()["note"] == (
        "yeni"
    )
    assert codes(client, token, list_id) == ["01", "0101"]
    for empty in ["", None]:
        patch(client, token, list_id, "0101", {"note": "x"})
        cleared = patch(client, token, list_id, "0101", {"note": empty})
        assert "note" not in cleared.json()
    assert_invalid(patch(client, token, list_id, "0101", {"note": "a" * 201}))
    assert_invalid(put(client, token, list_id, "010121", {"note": "a\x00"}))


def test_an_entry_that_is_not_there(client, token):
    list_id = create(client, token)

    response = patch(client, token, list_id, "0101", {"note": "n"})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "not_found"


def test_an_entry_holds_only_a_kod_and_a_note(client, token):
    list_id = create(client, token)

    put(client, token, list_id, "0101", {"cif": "100", "kdv_rate": "20"})

    assert {field.name for field in ListEntry._meta.get_fields()} == {  # noqa: SLF001
        "id",
        "code_list",
        "code",
        "name",
        "saved_at",
        "note",
        "position",
    }


def operations(list_id):
    """Every operation on one list, as (method, path, body)."""
    return [
        ("patch", f"{list_id}/", {"name": "ele geçti"}),
        ("delete", f"{list_id}/", None),
        ("get", f"{list_id}/entries/", None),
        ("put", f"{list_id}/entries/0101/", {"note": "x"}),
        ("put", f"{list_id}/entries/01/", None),
        ("patch", f"{list_id}/entries/0101/", {"position": 1, "note": "x"}),
        ("delete", f"{list_id}/entries/0101/", None),
    ]


@pytest.mark.parametrize("list_id", [NOBODY, "yok"])
def test_a_list_that_is_not_there(client, token, list_id):
    for method, path, body in operations(list_id):
        response = call(client, method, path, token, body)
        assert response.status_code == HTTPStatus.NOT_FOUND, (method, path)
        assert response.json()["code"] == "list_not_found", (method, path)


def test_another_member_cannot_reach_a_list(client, token):
    list_id = create(client, token)
    put(client, token, list_id, "0101", {"note": "gizli"})
    put(client, token, list_id, HORSE)
    before = entries(client, token, list_id)
    other = register(client, "baska@example.com")

    for method, path, body in operations(list_id):
        response = call(client, method, path, other, body)
        assert response.status_code == HTTPStatus.NOT_FOUND, (method, path)
        assert response.json()["code"] == "list_not_found", (method, path)

    assert lists(client, other)["count"] == 0
    assert entries(client, token, list_id) == before
    assert lists(client, token)["results"][0]["name"] == "İthalat"
    # One Üye's lists do not count against another's limit.
    for i in range(20):
        create(client, other, f"Liste {i}")


def test_every_operation_needs_a_token(client, published):
    unverified = signup(client).json()["meta"]["session_token"]
    every = [
        ("get", "", None),
        ("post", "", {"name": "a"}),
        *operations(NOBODY),
    ]

    for method, path, body in every:
        for token in (None, "yanlis", unverified):
            response = call(client, method, path, token, body)
            assert response.status_code == HTTPStatus.UNAUTHORIZED, (method, path)
            assert response.json()["code"] == "not_authenticated"


def test_at_most_200_entries_in_pages_of_20(client, token):
    list_id = create(client, token)
    ListEntry.objects.bulk_create(
        ListEntry(
            code_list=CodeList.objects.get(),
            code=f"{9_000_000 + i}",
            name=f"Eski {i}",
            position=i,
        )
        for i in range(199)
    )
    assert put(client, token, list_id, "0101").status_code == HTTPStatus.OK

    assert_limit(put(client, token, list_id, "01"), "list_entries", 200)

    # What is already there can be put again.
    assert put(client, token, list_id, "0101").status_code == HTTPStatus.OK
    second = entries(client, token, list_id, data={"page": 2})
    assert (second["count"], len(second["results"])) == (200, 20)
    assert second["results"][0]["code"] == "9000020"
    assert second["missing_count"] == 199
    assert lists(client, token)["missing_count"] == 199
    assert lists(client, token)["results"][0]["entry_count"] == 200
    # A limit per list, not per Üye.
    assert put(client, token, create(client, token), "01").status_code == HTTPStatus.OK


def test_a_new_edition_refreshes_names_and_marks_the_vanished(client, token, tmp_path):
    list_id = create(client, token)
    put(client, token, list_id, HORSE, {"note": "n"})
    put(client, token, list_id, "0101")
    load_next_year(tmp_path)
    call_command("publish_edition", 2027)

    body = entries(client, token, list_id)

    gone, kept = body["results"]
    assert (body["edition"], body["missing_count"]) == (2027, 1)
    assert gone == {
        "code": HORSE,
        "saved_at": gone["saved_at"],
        "note": "n",
        "name": "Damızlıklar",
        "found": False,
    }
    assert kept["name"] == "Atlar ve eşekler:"
    assert ListEntry.objects.get(code="0101").name == "Atlar ve eşekler:"
    # A vanished Kod can still be changed, moved and removed.
    assert patch(client, token, list_id, HORSE, {"position": 1}).status_code == (
        HTTPStatus.OK
    )
    assert drop(client, token, list_id, HORSE).status_code == HTTPStatus.NO_CONTENT
    assert lists(client, token)["missing_count"] == 0


def test_deleting_the_account_deletes_its_lists(client, token):
    put(client, token, create(client, token), "0101")

    member().delete()

    assert not CodeList.objects.exists()
    assert not ListEntry.objects.exists()


def test_nothing_of_it_while_membership_is_off(client, token, settings):
    list_id = create(client, token)
    settings.MEMBERSHIP_ENABLED = False

    every = [("get", "", None), ("post", "", {"name": "a"}), *operations(list_id)]
    for method, path, body in every:
        extra = {"HTTP_X_SESSION_TOKEN": token}
        if body is not None:
            extra["data"] = json.dumps(body)
            extra["content_type"] = "application/json"
        response = getattr(client, method)(f"{URL}{path}", **extra)
        assert response.status_code == HTTPStatus.NOT_FOUND, (method, path)
        assert response.json()["code"] == "not_found"

    assert CodeList.objects.count() == 1
    schema = client.get("/api/v1/openapi.json").json()
    assert not [path for path in schema["paths"] if "/me/" in path]
    assert not [n for n in schema["components"]["schemas"] if "SavedList" in n]
    assert not [n for n in schema["components"]["schemas"] if n.startswith("Entry")]


def test_the_schema_describes_every_operation():
    schema = json.loads(json.dumps(api.get_openapi_schema()))

    found = {
        (method, path.removeprefix(URL))
        for path, item in schema["paths"].items()
        if path.startswith(URL)
        for method in item
        if item[method]["security"] and item[method]["tags"] == ["me"]
    }
    assert found == {
        ("get", ""),
        ("post", ""),
        ("patch", "{list_id}/"),
        ("delete", "{list_id}/"),
        ("get", "{list_id}/entries/"),
        ("put", "{list_id}/entries/{code}/"),
        ("patch", "{list_id}/entries/{code}/"),
        ("delete", "{list_id}/entries/{code}/"),
    }
