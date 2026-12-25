"""SyncRun in the Django Admin, to look at only (tariff-infra#149)."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.btb.admin import SyncRunAdmin
from apps.btb.models import SyncRun

pytestmark = pytest.mark.django_db


@pytest.fixture
def superuser(client, monkeypatch):
    # Getting in needs the authenticator code (tests/test_yonetim.py covers
    # that); here the admin is looked at by someone who is already in.
    monkeypatch.setattr("apps.yonetim.admin_site.is_yonetici", lambda *_: True)
    user = get_user_model().objects.create_superuser(
        username="root",
        email="root@example.com",
        password="not-used-elsewhere",  # noqa: S106
    )
    client.force_login(user)
    return user


def test_the_run_list_shows_the_newest_first_and_the_counts(client, superuser):
    old = SyncRun.objects.create(outcome="ok", complete=True, pages_read=7)
    SyncRun.objects.filter(pk=old.pk).update(
        started_at=timezone.now() - timedelta(days=1),
    )
    SyncRun.objects.create(outcome="failed", error="UnrecognisedPageError")

    response = client.get(reverse("admin:btb_syncrun_changelist"))

    assert response.status_code == HTTPStatus.OK
    shown = [run.outcome for run in response.context["cl"].result_list]
    assert shown == ["failed", "ok"]
    columns = SyncRunAdmin.list_display
    for name in (
        "started_at",
        "finished_at",
        "outcome",
        "complete",
        "pages_read",
        "rows_seen",
    ):
        assert name in columns
    assert "error" not in columns


def test_the_detail_page_shows_the_error(client, superuser):
    run = SyncRun.objects.create(outcome="failed", error="UnrecognisedPageError")

    response = client.get(reverse("admin:btb_syncrun_change", args=[run.pk]))

    assert response.status_code == HTTPStatus.OK
    assert b"UnrecognisedPageError" in response.content


def test_a_run_can_be_neither_added_changed_nor_deleted(client, superuser):
    run = SyncRun.objects.create(outcome="ok")
    model_admin = admin.site._registry[SyncRun]  # noqa: SLF001
    request = RequestFactory().get("/")
    request.user = superuser

    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request, run) is False
    assert model_admin.has_delete_permission(request, run) is False
    add = client.get(reverse("admin:btb_syncrun_add"))
    delete = client.post(
        reverse("admin:btb_syncrun_delete", args=[run.pk]),
        {"post": "yes"},
    )
    assert add.status_code == HTTPStatus.FORBIDDEN
    assert delete.status_code == HTTPStatus.FORBIDDEN
    assert SyncRun.objects.filter(pk=run.pk).exists()
