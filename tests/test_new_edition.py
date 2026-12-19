"""Saved Kods of every kind across Cetvel Sürümleri (tariff-infra#69).

The 2027 package renames 0101 and no longer has the horse GTİP.
"""

from http import HTTPStatus

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.me.models import CodeList
from apps.me.models import Favorite
from apps.me.models import ListEntry
from apps.me.models import RecentVisit
from apps.tariff.models import Edition
from tests.synthetic import publish_synthetic
from tests.test_auth import register
from tests.test_favorites import HORSE
from tests.test_favorites import load_next_year
from tests.test_favorites import member

pytestmark = pytest.mark.django_db

MODELS = (Favorite, ListEntry, RecentVisit)
OLD_NAMES = {HORSE: "Damızlıklar", "0101": "Canlı atlar, eşekler:"}
NEW_NAME = "Atlar ve eşekler:"


@pytest.fixture(autouse=True)
def _membership_on(settings):
    settings.MEMBERSHIP_ENABLED = True
    cache.clear()


@pytest.fixture
def token(client):
    publish_synthetic()
    return register(client)


def keep(model, code, name):
    """One saved Kod of this kind, written as odd data could be."""
    row = {"code": code, "name": name}
    if model is ListEntry:
        code_list, _ = CodeList.objects.get_or_create(member=member(), name="Liste")
        row |= {"code_list": code_list, "position": code_list.entries.count()}
    else:
        row["member"] = member()
    return model.objects.create(**row)


def url_of(model):
    if model is ListEntry:
        return f"/api/v1/me/lists/{CodeList.objects.get().public_id}/entries/"
    return "/api/v1/me/favorites/" if model is Favorite else "/api/v1/me/recent/"


def shown(client, token, model):
    response = client.get(url_of(model), HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def stored(model):
    return dict(model.objects.values_list("code", "name"))


@pytest.mark.parametrize("model", MODELS)
def test_a_draft_a_publish_and_a_rollback(client, token, tmp_path, model):
    for code, name in OLD_NAMES.items():
        keep(model, code, name)
    load_next_year(tmp_path)
    assert stored(model) == OLD_NAMES

    call_command("publish_edition", 2027)

    assert stored(model) == {HORSE: "Damızlıklar", "0101": NEW_NAME}
    assert shown(client, token, model)["missing_count"] == 1

    call_command("publish_edition", 2026)

    assert stored(model) == OLD_NAMES
    body = shown(client, token, model)
    assert (body["edition"], body["missing_count"]) == (2026, 0)
    assert all(record["found"] for record in body["results"])


@pytest.mark.parametrize("model", MODELS)
def test_get_writes_nothing_after_a_publish(client, token, tmp_path, model):
    keep(model, HORSE, "Eski at")
    keep(model, "0101", "Eski ad")
    load_next_year(tmp_path)
    call_command("publish_edition", 2027)
    model.objects.filter(code="0101").update(name="Eski ad")

    with CaptureQueriesContext(connection) as queries:
        body = shown(client, token, model)
        if model is ListEntry:
            client.get("/api/v1/me/lists/", HTTP_X_SESSION_TOKEN=token)

    writes = [
        q["sql"]
        for q in queries.captured_queries
        if q["sql"].startswith(("INSERT", "UPDATE", "DELETE")) and '"me_' in q["sql"]
    ]
    assert writes == []
    assert {r["name"] for r in body["results"]} == {"Eski at", NEW_NAME}
    assert stored(model)["0101"] == "Eski ad"


@pytest.mark.parametrize("model", MODELS)
def test_publishing_and_showing_survive_odd_rows(client, token, tmp_path, model):
    # A blank Kod is every Bölüm's and Gruplama Satırı's; the API never saves it.
    keep(model, "", "Boş")
    keep(model, "abc", "Harfli")
    load_next_year(tmp_path)

    call_command("publish_edition", 2027)

    assert Edition.objects.get(is_current=True).year == 2027
    assert stored(model) == {"": "Boş", "abc": "Harfli"}
    body = shown(client, token, model)
    assert body["missing_count"] == 2
    assert {(r["name"], r["found"]) for r in body["results"]} == {
        ("Boş", False),
        ("Harfli", False),
    }
