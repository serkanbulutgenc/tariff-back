"""Publishing and going back to an earlier edition in the panel (tariff-infra#109)."""

import logging
from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.core.management import call_command

from apps.jobs.models import Job
from apps.tariff.models import Edition
from apps.yonetim import publish as publishing
from apps.yonetim.models import TariffJob
from apps.yonetim.tasks import run_publish_job
from tests.synthetic import TREE
from tests.synthetic import load_synthetic
from tests.synthetic import publish_synthetic

from .test_yonetim import EMAIL
from .test_yonetim import account
from .test_yonetim import enrol
from .test_yonetim import enter_code
from .test_yonetim import get
from .test_yonetim import now_code

pytestmark = pytest.mark.django_db

BASE = "/api/v1/yonetim/tarife/"
NOW = 1_800_000_000.0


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
    monkeypatch.setattr(run_publish_job, "apply_async", lambda *a, **k: None)


@pytest.fixture
def secret():
    return enrol(account())


@pytest.fixture
def admin(client, secret):
    # The login used the code of this window.
    return enter_code(client, secret)


def ask(client, token, year, code, typed=None):
    return client.post(
        f"{BASE}yayinlar/",
        {
            "year": year,
            "confirm_year": str(year if typed is None else typed),
            "code": code,
        },
        content_type="application/json",
        HTTP_X_SESSION_TOKEN=token,
    )


def work(client, token, secret, year, step=1):
    """Ask with a fresh code, let the worker take the job; return it."""
    response = ask(client, token, year, now_code(secret, step))
    assert response.status_code == HTTPStatus.CREATED, response.content
    job_id = response.json()["id"]
    run_publish_job.apply(args=[job_id])
    return get(client, f"{BASE}isler/{job_id}/", token).json()


def current():
    return Edition.objects.get(is_current=True).year


def test_a_draft_is_published_and_visitors_see_it(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)

    job = work(client, admin, secret, 2027)

    assert job["state"] == "succeeded"
    assert job["kind"] == "publish"
    assert job["report"] == "2027 Cetvel Sürümü yayında."
    assert current() == 2027
    assert client.get("/api/v1/sections/").json()["edition"] == 2027
    assert Edition.objects.get(year=2027).published_at is not None


def test_an_earlier_edition_is_made_current_again(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)
    work(client, admin, secret, 2027)

    job = work(client, admin, secret, 2026, step=-1)

    assert job["state"] == "succeeded"
    assert job["kind"] == "rollback"
    assert current() == 2026
    assert client.get("/api/v1/sections/").json()["edition"] == 2026
    assert Edition.objects.filter(is_current=True).count() == 1


def test_it_is_the_commands_code_that_runs(client, admin, secret, monkeypatch):
    publish_synthetic(2026)
    load_synthetic(2027)
    years = []
    monkeypatch.setattr(
        publishing,
        "publish_edition",
        lambda year: years.append(year) or Edition.objects.get(year=year),
    )

    work(client, admin, secret, 2027)

    assert years == [2027]


def test_the_year_must_be_typed_right_and_the_code_is_not_spent(
    client,
    admin,
    secret,
):
    publish_synthetic(2026)
    load_synthetic(2027)
    code = now_code(secret, 1)

    wrong = ask(client, admin, 2027, code, typed=2026)

    assert wrong.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert wrong.json()["code"] == "year_mismatch"
    assert Job.objects.count() == 0
    assert ask(client, admin, 2027, code).status_code == HTTPStatus.CREATED


def test_a_wrong_code_starts_nothing(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)

    for code in ("000000", "", "abc"):
        response = ask(client, admin, 2027, code)
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert response.json()["code"] == "bad_code"

    assert Job.objects.count() == 0
    assert current() == 2026


def test_the_code_of_the_login_is_not_taken_again(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)

    response = ask(client, admin, 2027, now_code(secret, 0))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "bad_code"
    assert Job.objects.count() == 0


def test_a_code_works_once(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)
    code = now_code(secret, 1)
    first = ask(client, admin, 2027, code)
    run_publish_job.apply(args=[first.json()["id"]])
    assert current() == 2027

    again = ask(client, admin, 2026, code)

    assert again.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert current() == 2027


def test_guessing_is_limited(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)
    for _ in range(publishing.MAX_WRONG):
        assert ask(client, admin, 2027, "000000").status_code == 422

    response = ask(client, admin, 2027, now_code(secret, 1))

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.json()["code"] == "too_many_codes"
    assert Job.objects.count() == 0


def test_the_current_and_a_missing_edition_are_refused(client, admin, secret):
    publish_synthetic(2026)

    current_one = ask(client, admin, 2026, now_code(secret, 1))
    missing = ask(client, admin, 2030, now_code(secret, 1))

    assert current_one.status_code == HTTPStatus.CONFLICT
    assert current_one.json()["code"] == "edition_current"
    assert missing.status_code == HTTPStatus.NOT_FOUND
    assert Job.objects.count() == 0


def test_not_while_another_tariff_job_runs(client, admin, secret):
    publish_synthetic(2026)
    load_synthetic(2027)
    first = ask(client, admin, 2027, now_code(secret, 1))
    assert first.status_code == HTTPStatus.CREATED

    second = ask(client, admin, 2027, now_code(secret, -1))

    assert second.status_code == HTTPStatus.CONFLICT
    assert second.json()["code"] == "tariff_job_running"


def test_a_draft_without_rates_is_refused_and_nothing_changes(
    client,
    admin,
    secret,
):
    publish_synthetic(2026)
    call_command("import_tariff", str(TREE), edition=2027)

    job = work(client, admin, secret, 2027)

    assert job["state"] == "failed"
    assert "oranları yüklenmemiş" in job["error"]
    assert current() == 2026
    assert Edition.objects.get(year=2027).published_at is None


def test_who_is_recorded_without_the_email(client, admin, secret, caplog):
    publish_synthetic(2026)
    load_synthetic(2027)
    caplog.set_level(logging.INFO)

    job = work(client, admin, secret, 2027)

    tariff = TariffJob.objects.get(job_id=job["id"])
    assert tariff.actor_id is not None
    assert tariff.job.finished_at is not None
    assert f"account {tariff.actor_id}" in caplog.text
    assert EMAIL not in caplog.text
    assert EMAIL.split("@")[0] not in caplog.text


def test_nobody_but_a_yonetici_reaches_it(client):
    response = client.post(
        f"{BASE}yayinlar/",
        {"year": 2027, "confirm_year": "2027", "code": "123456"},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.NOT_FOUND
