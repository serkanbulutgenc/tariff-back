"""Hand-edited eşya names and rates (tariff-infra#172, ADR 0006)."""

import csv
from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.core.management import call_command

from apps.me.models import Favorite
from apps.search.client import get_client
from apps.search.index import alias_name
from apps.tariff.models import Edition
from apps.tariff.models import Rate
from apps.tariff.models import RateEdit
from apps.yonetim.tasks import rebuild_search
from tests.synthetic import GROUPS
from tests.synthetic import RATES
from tests.synthetic import TREE
from tests.synthetic import load_synthetic
from tests.synthetic import publish_synthetic

from .test_items import HORSE
from .test_items import edit
from .test_items import item_url
from .test_items import patch
from .test_items import read
from .test_yonetim import account
from .test_yonetim import enrol
from .test_yonetim import enter_code
from .test_yonetim import now_code

pytestmark = pytest.mark.django_db

NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def _on(settings, tmp_path):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    cache.clear()


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    """The authenticator's 30-second windows must not move during a test."""
    clock = SimpleNamespace(time=lambda: NOW)
    monkeypatch.setattr("allauth.mfa.totp.internal.auth.time", clock)
    monkeypatch.setattr("tests.test_yonetim.time", clock)


@pytest.fixture(autouse=True)
def rebuilds(monkeypatch):
    """Nothing goes to Redis; the calls are counted."""
    calls = []
    monkeypatch.setattr(rebuild_search, "apply_async", lambda *a, **k: calls.append(1))
    return calls


@pytest.fixture
def secret():
    return enrol(account())


@pytest.fixture
def admin(client, secret):
    # The login used the code of this window.
    return enter_code(client, secret)


def rate_of(body, group):
    row = next(r for r in body["rates"] if r["group"] == group)
    return row["calculable"], row["rate"], row["raw"], row["emy_rate"]


def history(client, token, key, year=2026):
    response = client.get(f"{item_url(key, year)}gecmis/", HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()["results"]


def changes(client, token, key, year=2026):
    rows = history(client, token, key, year)
    return [(r["field"], r["group"], r["old"], r["new"]) for r in reversed(rows)]


def refused(client, token, key, body, year=2026):
    response = patch(client, token, key, body, year)
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.content
    return response.json()["code"]


def reload_rates(year=2026, *, dry_run=False, rates=RATES, groups=GROUPS):
    from io import StringIO  # noqa: PLC0415

    out = StringIO()
    call_command(
        "import_rates",
        str(rates),
        groups=groups,
        edition=year,
        dry_run=dry_run,
        stdout=out,
    )
    return out.getvalue()


def test_a_draft_is_edited_without_a_code(client, admin, rebuilds):
    load_synthetic()

    body = edit(
        client,
        admin,
        HORSE,
        name="Damızlık atlar",
        rates=[
            {"group": "DU", "rate": "7.5", "emy_rate": "2"},
            {"group": "AB", "raw": "T1 + 3"},
            {"group": "EAGU"},
        ],
    )

    assert body["name"] == "Damızlık atlar"
    assert body["is_current"] is False
    assert body["by_hand"]["name"] is True
    assert rate_of(body, "DU") == (True, "7.5", None, "2")
    assert rate_of(body, "AB") == (False, None, "T1 + 3", None)
    assert rate_of(body, "EAGU") == (None, None, None, None)
    assert sorted(changes(client, admin, HORSE), key=str) == sorted(
        [
            ("name", None, "Damızlıklar", "Damızlık atlar"),
            ("rate", "DU", "%10", "%7.5, EMY %2"),
            ("rate", "AB", "%0", "T1 + 3"),
            ("rate", "EAGU", "%0", ""),
        ],
        key=str,
    )
    assert history(client, admin, HORSE)[0]["by"] == "yonetici@example.com"
    assert rebuilds == []


def test_the_current_edition_asks_for_a_code(
    client,
    admin,
    secret,
    rebuilds,
    django_capture_on_commit_callbacks,
):
    publish_synthetic()
    new = {"name": "Damızlık atlar", "rates": [{"group": "DU", "rate": "7"}]}
    tag = client.get(f"/api/v1/nodes/{HORSE}/")["ETag"]

    assert refused(client, admin, HORSE, new) == "code_required"
    assert refused(client, admin, HORSE, {**new, "totp": "000000"}) == "bad_code"
    assert history(client, admin, HORSE) == []
    # A refused value does not spend the code.
    bad = {"rates": [{"group": "DU", "rate": "101"}], "totp": now_code(secret, 1)}
    assert patch(client, admin, HORSE, bad).status_code == 422

    with django_capture_on_commit_callbacks(execute=True):
        edit(client, admin, HORSE, **new, totp=now_code(secret, 1))

    assert rebuilds == [1]
    response = client.get(f"/api/v1/nodes/{HORSE}/")
    assert response["ETag"] != tag
    assert response.json()["name"] == "Damızlık atlar"
    total = client.post(
        "/api/v1/calculate/",
        {"code": HORSE, "group": "DU", "cif": "1000", "kdv_rate": "20"},
        content_type="application/json",
    ).json()
    gv = next(line for line in total["lines"] if line["key"] == "gv")
    assert (gv["rate"], gv["amount"]) == ("7", "70.00")


def test_what_did_not_change_is_neither_a_hand_edit_nor_needs_a_code(client, admin):
    publish_synthetic()
    body = read(client, admin, HORSE)
    same = [
        {
            "group": r["group"],
            "rate": r["rate"] or "",
            "raw": r["raw"] or "",
            "emy_rate": r["emy_rate"] or "",
        }
        for r in body["rates"]
    ]

    body = edit(client, admin, HORSE, name=f" {body['name']} ", rates=same)

    assert body["by_hand"]["name"] is False
    assert not any(row["by_hand"] for row in body["rates"])
    assert history(client, admin, HORSE) == []


def test_item_fields_of_the_current_edition_need_no_code(client, admin, rebuilds):
    publish_synthetic()

    edit(client, admin, HORSE, unit="Baş")

    assert changes(client, admin, HORSE) == [("unit", None, "", "Baş")]
    assert rebuilds == []


def test_values_are_checked_as_the_importer_checks_them(client, admin):
    load_synthetic()

    def code(rates, key=HORSE):
        return refused(client, admin, key, {"rates": rates})

    assert code([{"group": "DU"}]) == "general_rate_required"
    assert code([{"group": "DU", "rate": "1", "raw": "x"}]) == "rate_and_text"
    assert code([{"group": "AB", "emy_rate": "1"}]) == "emy_without_rate"
    assert code([{"group": "YOK", "rate": "1"}]) == "unknown_group"
    assert code([{"group": "AB"}, {"group": "AB"}]) == "duplicate_group"
    assert code([{"group": "DU", "rate": "1"}], "0101") == "field_not_for_level"
    for rate in ("101", "1,5", "1.2345", "-1"):
        assert (
            patch(
                client,
                admin,
                HORSE,
                {"rates": [{"group": "DU", "rate": rate}]},
            ).status_code
            == HTTPStatus.UNPROCESSABLE_ENTITY
        )
    assert patch(client, admin, HORSE, {"name": "  "}).status_code == 422
    assert refused(client, admin, HORSE, {"name": None}) == "name_required"


def test_a_published_edition_that_is_not_current_is_read_only(client, admin):
    publish_synthetic(2026)
    publish_synthetic(2027)

    response = patch(client, admin, HORSE, {"name": "x"}, 2026)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "edition_read_only"


def test_a_re_import_keeps_hand_edits_and_the_dry_run_lists_them(client, admin):
    load_synthetic()
    edit(
        client,
        admin,
        HORSE,
        name="Damızlık atlar",
        rates=[{"group": "DU", "rate": "7"}, {"group": "AB"}],
    )

    dry = reload_rates(dry_run=True)
    assert f"{HORSE} DU: dosyada %10, elle %7" in dry
    assert f"{HORSE} AB: dosyada %0, elle kaldırılmış" in dry
    out = call_command_output("import_tariff", str(TREE), edition=2026, dry_run=True)
    assert "elle 'Damızlık atlar'" in out

    call_command("import_tariff", str(TREE), edition=2026)
    reload_rates()

    body = read(client, admin, HORSE)
    assert body["name"] == "Damızlık atlar"
    assert rate_of(body, "DU") == (True, "7", None, None)
    assert rate_of(body, "AB") == (None, None, None, None)
    assert len(history(client, admin, HORSE)) == 3


def call_command_output(*args, **kwargs):
    from io import StringIO  # noqa: PLC0415

    out = StringIO()
    call_command(*args, stdout=out, **kwargs)
    return out.getvalue()


def test_an_edit_that_lost_its_place_is_reported(client, admin, tmp_path):
    load_synthetic()
    edit(client, admin, HORSE, rates=[{"group": "AB", "rate": "3"}])
    groups = tmp_path / "groups.csv"
    rates = tmp_path / "rates.csv"
    groups.write_text(
        "".join(
            line
            for line in GROUPS.read_text(encoding="utf-8").splitlines(keepends=True)
            if not line.startswith("AB,")
        ),
        encoding="utf-8",
    )
    with RATES.open(encoding="utf-8") as source:
        rows = [row for row in csv.reader(source) if row[1] != "AB"]
    with rates.open("w", encoding="utf-8", newline="") as target:
        csv.writer(target).writerows(rows)

    out = reload_rates(dry_run=True, rates=rates, groups=groups)

    assert f"{HORSE} AB" in out
    reload_rates(rates=rates, groups=groups)
    assert not Rate.objects.filter(group__code="AB").exists()
    assert RateEdit.objects.exists()


def test_a_new_year_takes_names_and_rates_from_its_files(client, admin, secret):
    publish_synthetic(2026)
    edit(
        client,
        admin,
        HORSE,
        name="Damızlık atlar",
        rates=[{"group": "DU", "rate": "7"}],
        totp=now_code(secret, 1),
    )

    load_synthetic(2027)

    body = read(client, admin, HORSE, 2027)
    assert body["name"] == "Damızlıklar"
    assert rate_of(body, "DU") == (True, "10", None, None)
    assert body["by_hand"]["name"] is False
    assert history(client, admin, HORSE, 2027) == []


def test_a_renamed_fasil_is_renamed_in_the_path_below_it(client, admin, secret, es):
    publish_synthetic()
    Favorite.objects.create(
        member=account(email="uye@example.com", staff=False),
        code="01",
        name="Eski",
    )

    edit(client, admin, "01", name="Yeni fasıl adı", totp=now_code(secret, 1))
    rebuild_search()

    with get_client() as search:
        search.indices.refresh(index=alias_name())
        found = search.search(
            index=alias_name(),
            query={"term": {"code": HORSE}},
        )
    assert "Yeni fasıl adı" in found["hits"]["hits"][0]["_source"]["path"]
    assert Favorite.objects.get(code="01").name == "Yeni fasıl adı"


def test_a_bolum_name_is_edited_too(client, admin, secret):
    publish_synthetic()

    body = edit(client, admin, 10, name="Yeni bölüm adı", totp=now_code(secret, 1))

    assert body["name"] == "Yeni bölüm adı"
    assert body["rates"] is None
    assert Edition.objects.get(year=2026).items_revision == 1
    assert [row[0] for row in changes(client, admin, 10)] == ["name"]
    assert changes(client, admin, "10") == []
