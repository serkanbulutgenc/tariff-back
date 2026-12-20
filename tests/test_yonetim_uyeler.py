"""The Yönetici's Üye management (tariff-infra#105)."""

import logging
from http import HTTPStatus

import pytest
from django.contrib.auth import SESSION_KEY
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.utils import timezone

from apps.members import ledger
from apps.members.models import InactivityWarning

from .test_auth import login
from .test_auth import session
from .test_yonetim import account
from .test_yonetim import enrol
from .test_yonetim import enter_code

pytestmark = pytest.mark.django_db

BASE = "/api/v1/yonetim/uyeler/"
UYE = "uye@example.com"


@pytest.fixture(autouse=True)
def _on(settings, tmp_path):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    settings.DELETION_LEDGER = str(tmp_path / "deletions.log")
    cache.clear()


@pytest.fixture
def admin(client):
    """The Yönetici's token."""
    return enter_code(client, enrol(account()))


def call(client, token, method, path, body=None):
    extra = {"HTTP_X_SESSION_TOKEN": token}
    if body is not None:
        extra |= {"data": body, "content_type": "application/json"}
    return getattr(client, method)(f"{BASE}{path}", **extra)


def search(client, token, **body):
    response = call(client, token, "post", "search/", body)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def emails(page):
    return [uye["email"] for uye in page["results"]]


def oturum_of(user):
    return [
        s
        for s in Session.objects.all()
        if s.get_decoded().get(SESSION_KEY) == str(user.pk)
    ]


def log_in(client, email=UYE):
    response = login(client, email)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()["meta"]["session_token"]


def is_open(client, token):
    return session(client, token).status_code == HTTPStatus.OK


def test_search_lists_uyeler_and_never_staff(client, admin):
    first = account(staff=False, email="ayse@example.com")
    account(staff=False, email="mehmet@example.org")
    root = account(staff=False, email="root@example.com")
    root.is_superuser = True
    root.save()
    account(staff=True, email="personel@example.com")
    unverified = account(staff=False, email="yeni@example.com")
    unverified.emailaddress_set.update(verified=False)
    # Not a Hesap: nobody signed up with it.
    get_user_model().objects.create_user(username="eski", email="eski@example.com")

    page = search(client, admin)

    assert page["count"] == 3
    assert page["page_size"] == 20
    assert emails(page) == [
        "yeni@example.com",
        "mehmet@example.org",
        "ayse@example.com",
    ]
    assert page["results"][0]["status"] == "unverified"
    assert page["results"][2] == {
        "id": first.pk,
        "email": "ayse@example.com",
        "joined_at": page["results"][2]["joined_at"],
        "last_login": None,
        "status": "active",
    }
    assert emails(search(client, admin, q=" AYSE ")) == ["ayse@example.com"]
    assert emails(search(client, admin, q="example.org")) == ["mehmet@example.org"]
    assert search(client, admin, q="personel")["count"] == 0


def test_search_is_paged(client, admin):
    for number in range(21):
        account(staff=False, email=f"uye{number:02}@example.com")

    assert len(search(client, admin)["results"]) == 20
    last = search(client, admin, page=2)
    assert last["count"] == 21
    assert emails(last) == ["uye00@example.com"]
    assert search(client, admin, page=3)["results"] == []
    response = call(client, admin, "post", "search/", {"page": 0})
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def test_disabling_ends_every_oturum_for_good(client, admin):
    user = account(staff=False, email=UYE)
    first, second = log_in(client), log_in(client)
    assert is_open(client, first)
    assert is_open(client, second)
    assert len(oturum_of(user)) == 2

    response = call(client, admin, "post", f"{user.pk}/disable/")

    assert response.status_code == HTTPStatus.OK, response.content
    assert response.json()["status"] == "disabled"
    assert oturum_of(user) == []
    for token in (first, second):
        assert not is_open(client, token)
        response = client.get("/api/v1/me/favorites/", HTTP_X_SESSION_TOKEN=token)
        assert response.status_code == HTTPStatus.UNAUTHORIZED
    refused = login(client, UYE)
    assert refused.status_code != HTTPStatus.OK
    assert "session_token" not in refused.json().get("meta", {})
    assert oturum_of(user) == []

    response = call(client, admin, "post", f"{user.pk}/enable/")

    assert response.json()["status"] == "active"
    # Only now does this prove it: an inactive Üye is refused anyway.
    assert not is_open(client, first)
    assert not is_open(client, second)
    assert is_open(client, log_in(client))


def test_enabling_voids_a_warning_of_deletion_for_disuse(client, admin):
    user = account(staff=False, email=UYE)
    InactivityWarning.objects.create(user=user, sent_at=timezone.now())

    call(client, admin, "post", f"{user.pk}/enable/")
    assert InactivityWarning.objects.exists()

    call(client, admin, "post", f"{user.pk}/disable/")
    call(client, admin, "post", f"{user.pk}/enable/")
    assert not InactivityWarning.objects.exists()


def test_deleting_goes_through_the_ledger(client, admin):
    user = account(staff=False, email=UYE)
    number = user.pk
    token = log_in(client)

    response = call(client, admin, "delete", f"{number}/")

    assert response.status_code == HTTPStatus.NO_CONTENT, response.content
    assert not get_user_model().objects.filter(pk=number).exists()
    assert [entry[0] for entry in ledger.read()] == [number]
    assert not is_open(client, token)
    assert call(client, admin, "delete", f"{number}/").status_code == 404


@pytest.mark.parametrize("flag", ["is_staff", "is_superuser"])
def test_staff_cannot_be_touched(client, admin, flag):
    other = account(staff=False, email="personel@example.com")
    setattr(other, flag, True)
    other.save()
    own = get_user_model().objects.get(email="yonetici@example.com")

    for number in (other.pk, own.pk, 999_999):
        for method, path in (
            ("post", "disable/"),
            ("post", "enable/"),
            ("delete", ""),
        ):
            response = call(client, admin, method, f"{number}/{path}")
            assert response.status_code == HTTPStatus.NOT_FOUND
            assert response.json()["code"] == "uye_not_found"

    other.refresh_from_db()
    assert other.is_active
    assert ledger.read() == []
    assert call(client, admin, "post", "search/", {}).status_code == HTTPStatus.OK


def test_addresses_are_not_logged(client, admin, caplog):
    user = account(staff=False, email=UYE)

    with caplog.at_level(logging.DEBUG):
        search(client, admin, q=UYE)
        call(client, admin, "post", f"{user.pk}/disable/")
        call(client, admin, "post", f"{user.pk}/enable/")
        call(client, admin, "delete", f"{user.pk}/")

    assert UYE not in caplog.text
