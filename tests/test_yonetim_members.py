"""Uploading members.csv from the panel (tariff-infra#183)."""

from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.core.management import call_command

from apps.jobs.models import Job
from apps.tariff.models import Edition
from apps.tariff.models import Membership
from apps.yonetim.models import TariffUpload
from apps.yonetim.tasks import NO_FILES
from apps.yonetim.tasks import REJECTED
from apps.yonetim.tasks import run_tariff_job
from tests.synthetic import GROUPS
from tests.synthetic import RATES
from tests.synthetic import TREE

from .test_yonetim import account
from .test_yonetim import enrol
from .test_yonetim import enter_code
from .test_yonetim import now_code
from .test_yonetim_tarife import BASE
from .test_yonetim_tarife import run
from .test_yonetim_tarife import upload

pytestmark = pytest.mark.django_db

NOW = 1_800_000_000.0
MEMBERS = b"group,country,note\nAB,DE,\nAB,FR,\n"
OTHER = b"group,country,note\nAB,IT,\n"
DUMPS = "apps.yonetim.tasks.dump_database"


@pytest.fixture(autouse=True)
def _on(settings, tmp_path):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    settings.TARIFF_SOURCES = str(tmp_path / "sources")
    cache.clear()


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    """The authenticator's 30-second windows must not move during a test."""
    clock = SimpleNamespace(time=lambda: NOW)
    monkeypatch.setattr("allauth.mfa.totp.internal.auth.time", clock)
    monkeypatch.setattr("tests.test_yonetim.time", clock)


@pytest.fixture(autouse=True)
def _no_queue(monkeypatch):
    monkeypatch.setattr(run_tariff_job, "apply_async", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_dump(monkeypatch):
    monkeypatch.setattr(DUMPS, lambda label: f"before-{label}.dump")


@pytest.fixture
def secret():
    return enrol(account())


@pytest.fixture
def admin(client, secret):
    # The login used the code of this window.
    return enter_code(client, secret)


def draft(year=2026):
    call_command("import_tariff", str(TREE), edition=year)
    call_command("import_rates", str(RATES), edition=year)


def current(year=2026):
    draft(year)
    call_command("publish_edition", year)


def sent(client, token, **files):
    response = upload(client, token, **files)
    assert response.status_code == HTTPStatus.CREATED, response.content
    return response.json()["id"]


def apply(client, token, upload_id, year=2026, **extra):
    return client.post(
        f"{BASE}isler/",
        {
            "upload_id": upload_id,
            "kind": "members",
            "year": year,
            "dry_run": False,
            **extra,
        },
        content_type="application/json",
        HTTP_X_SESSION_TOKEN=token,
    )


def members(year=2026):
    rows = Membership.objects.filter(edition__year=year)
    return sorted(rows.values_list("group_code", "country_id"))


def with_rates(client, token, **extra):
    return sent(
        client,
        token,
        rates=RATES.read_bytes(),
        groups=GROUPS.read_bytes(),
        **extra,
    )


def test_members_are_loaded_with_the_rates_and_kept_without_them(client, admin):
    call_command("import_tariff", str(TREE), edition=2026)
    full = with_rates(client, admin, members=MEMBERS)

    tried = run(client, admin, full, "rates", dry_run=True)
    assert "AB: 2" in tried["report"]
    assert members() == []
    run(client, admin, full, "rates", dry_run=False)
    assert members() == [("AB", "DE"), ("AB", "FR")]

    bare = with_rates(client, admin)
    run(client, admin, bare, "rates", dry_run=True)
    done = run(client, admin, bare, "rates", dry_run=False)

    assert done["state"] == "succeeded"
    assert members() == [("AB", "DE"), ("AB", "FR")]


def test_a_bad_members_file_rejects_the_rates_too(client, admin):
    call_command("import_tariff", str(TREE), edition=2026)
    bad = with_rates(client, admin, members=b"group,country,note\nDU,DE,\n")

    failed = run(client, admin, bad, "rates", dry_run=True)

    assert (failed["state"], failed["error"]) == ("failed", REJECTED)
    assert "üye listesi yoktur" in failed["report"]
    assert not Edition.objects.get(year=2026).origin_groups.exists()


def test_a_members_file_lost_before_the_worker_is_not_skipped(client, admin):
    call_command("import_tariff", str(TREE), edition=2026)
    full = with_rates(client, admin, members=MEMBERS)
    TariffUpload.objects.get(pk=full).path("members").unlink()

    failed = run(client, admin, full, "rates", dry_run=True)

    assert failed["error"] == NO_FILES


def test_members_alone_into_a_draft_need_no_code(client, admin):
    draft()
    only = sent(client, admin, members=MEMBERS)

    tried = run(client, admin, only, "members", dry_run=True)
    assert "hiçbir şey yazılmadı" in tried["report"]
    assert members() == []
    done = run(client, admin, only, "members", dry_run=False)

    assert done["state"] == "succeeded"
    assert done["dump"] == "before-2026-members.dump"
    assert members() == [("AB", "DE"), ("AB", "FR")]


def test_members_into_the_current_edition_ask_for_a_code(client, admin, secret):
    current()
    only = sent(client, admin, members=OTHER)
    # The dry run writes nothing and asks for nothing.
    assert run(client, admin, only, "members", dry_run=True)["state"] == "succeeded"
    queued = Job.objects.count()

    missing = apply(client, admin, only)
    wrong = apply(client, admin, only, code="000000")

    assert missing.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert missing.json()["code"] == "code_required"
    assert wrong.json()["code"] == "bad_code"
    assert Job.objects.count() == queued
    assert members() == []

    good = apply(client, admin, only, code=now_code(secret, 1))
    assert good.status_code == HTTPStatus.CREATED, good.content
    run_tariff_job.apply(args=[good.json()["id"]])

    assert members() == [("AB", "IT")]


def test_applying_needs_the_dry_run_before_the_code(client, admin, secret):
    current()
    only = sent(client, admin, members=OTHER)

    refused = apply(client, admin, only, code=now_code(secret, 1))

    assert refused.json()["code"] == "dry_run_required"


def test_an_earlier_published_edition_rejects_the_file(client, admin):
    current(2025)
    current(2026)
    only = sent(client, admin, members=OTHER)

    failed = run(client, admin, only, "members", 2025, dry_run=True)

    assert failed["error"] == REJECTED
    assert "salt okunurdur" in failed["report"]


def test_the_members_file_is_kept_under_its_fixed_name_and_not_served(client, admin):
    only = sent(client, admin, members=MEMBERS)
    kept = TariffUpload.objects.get(pk=only)

    assert [p.name for p in kept.directory.iterdir()] == ["members.csv"]
    for path in (
        f"{BASE}yuklemeler/{only}/members.csv/",
        f"/media/uploads/{only}/members.csv",
    ):
        assert client.get(path, HTTP_X_SESSION_TOKEN=admin).status_code in {
            HTTPStatus.NOT_FOUND,
            HTTPStatus.METHOD_NOT_ALLOWED,
        }
