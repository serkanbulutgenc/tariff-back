"""Account deletion, data export and the deletion ledger (tariff-infra#70)."""

import io
import json
import sys
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from redis.exceptions import RedisError

from apps.me.models import CodeList
from apps.me.models import Favorite
from apps.me.models import ListEntry
from apps.me.models import RecentVisit
from apps.members import ledger
from apps.members.deletion import delete_account
from tests.synthetic import publish_synthetic
from tests.test_auth import EMAIL
from tests.test_auth import PASSWORD
from tests.test_auth import login
from tests.test_auth import register
from tests.test_auth import session
from tests.test_favorites import HORSE

pytestmark = pytest.mark.django_db

DELETE = "/api/v1/me/delete/"
EXPORT = "/api/v1/me/export/"
WRONG = "yanlis-parola-123"


@pytest.fixture(autouse=True)
def _membership_on(settings):
    settings.MEMBERSHIP_ENABLED = True
    cache.clear()


@pytest.fixture
def token(client):
    publish_synthetic()
    return register(client)


def call(client, url, token=None, password=PASSWORD):
    extra = {"HTTP_X_SESSION_TOKEN": token} if token else {}
    return client.post(
        url,
        json.dumps({"password": password}),
        content_type="application/json",
        **extra,
    )


def member(email=EMAIL):
    return get_user_model().objects.get(email=email)


def save_something(user):
    Favorite.objects.create(member=user, code=HORSE, name="At")
    code_list = CodeList.objects.create(member=user, name="Atlar")
    for position, code, note in ((1, "9999", ""), (0, HORSE, "damızlık")):
        ListEntry.objects.create(
            code_list=code_list,
            code=code,
            name="Eski ad",
            note=note,
            position=position,
        )
    RecentVisit.objects.create(member=user, code="0101", name="Canlı atlar")


def numbers():
    return [number for number, _ in ledger.read()]


def test_delete_removes_everything_at_once(client, token, settings):
    user = member()
    save_something(user)
    other = login(client).json()["meta"]["session_token"]

    response = call(client, DELETE, token)

    assert response.status_code == HTTPStatus.NO_CONTENT, response.content
    assert not get_user_model().objects.filter(pk=user.pk).exists()
    for model in (Favorite, CodeList, ListEntry, RecentVisit):
        assert not model.objects.exists(), model
    assert not Session.objects.exists()
    for open_token in (token, other):
        assert session(client, open_token).status_code != HTTPStatus.OK
    assert login(client).status_code == HTTPStatus.BAD_REQUEST
    assert numbers() == [user.pk]
    assert EMAIL not in Path(settings.DELETION_LEDGER).read_text()


def test_others_keep_their_oturums(client, token):
    stays = register(client, "kalan@example.com")

    call(client, DELETE, token)

    assert session(client, stays).status_code == HTTPStatus.OK


@pytest.mark.parametrize("url", [DELETE, EXPORT])
def test_password_and_oturum_are_required(client, token, url):
    wrong = call(client, url, token, password=WRONG)
    anonymous = call(client, url)

    assert wrong.status_code == HTTPStatus.FORBIDDEN
    assert wrong.json()["code"] == "wrong_password"
    assert anonymous.status_code == HTTPStatus.UNAUTHORIZED
    assert get_user_model().objects.filter(email=EMAIL).exists()
    assert not numbers()


def test_password_tries_are_limited(client, token):
    codes = [call(client, EXPORT, token, password=WRONG).status_code for _ in range(11)]

    assert codes[-1] == HTTPStatus.TOO_MANY_REQUESTS
    assert call(client, DELETE, token).status_code == HTTPStatus.TOO_MANY_REQUESTS


def test_no_password_is_tried_without_redis(client, token, monkeypatch):
    def down(*args, **kwargs):
        raise RedisError

    monkeypatch.setattr("allauth.core.ratelimit.consume", down)

    assert call(client, DELETE, token).status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert get_user_model().objects.filter(email=EMAIL).exists()


@pytest.mark.parametrize("url", [DELETE, EXPORT])
def test_gone_while_membership_is_off(client, token, settings, url):
    settings.MEMBERSHIP_ENABLED = False

    assert call(client, url, token).status_code == HTTPStatus.NOT_FOUND


def test_export(client, token):
    user = member()
    save_something(user)

    response = call(client, EXPORT, token)

    assert response.status_code == HTTPStatus.OK, response.content
    assert response["Cache-Control"] == "private, no-store"
    body = response.json()
    assert body["email"] == EMAIL
    assert body["joined_at"][:10] == user.date_joined.date().isoformat()
    assert [r["code"] for r in body["favorites"]] == [HORSE]
    (code_list,) = body["lists"]
    assert code_list["name"] == "Atlar"
    first, second = code_list["entries"]
    assert (first["code"], first["note"]) == (HORSE, "damızlık")
    # A Kod the edition no longer has, with the name it was saved under.
    assert (second["code"], second["name"]) == ("9999", "Eski ad")
    assert [r["code"] for r in body["recent"]] == ["0101"]
    assert all(r["name"] for r in body["recent"] + body["favorites"])
    text = response.content.decode()
    assert user.password not in text
    assert token not in text


def user_named(name, **fields):
    return get_user_model().objects.create_user(
        username=name,
        email=f"{name}@example.com",
        **fields,
    )


def test_every_way_of_deleting_is_recorded():
    by_api, by_admin = user_named("a"), user_named("b")
    pks = [by_api.pk, by_admin.pk]

    delete_account(by_api)
    get_user_model().objects.filter(pk=by_admin.pk).delete()

    assert numbers() == pks


def test_nothing_is_deleted_if_the_ledger_cannot_be_written(settings, tmp_path):
    (tmp_path / "file").write_text("")
    settings.DELETION_LEDGER = str(tmp_path / "file" / "deletions.log")
    user = user_named("a")

    with pytest.raises(OSError):  # noqa: PT011
        delete_account(user)

    assert get_user_model().objects.filter(username="a").exists()


def replay(stdin=None):
    out = io.StringIO()
    if stdin is None:
        call_command("deletion_ledger", "replay", stdout=out)
        return out.getvalue()
    original, sys.stdin = sys.stdin, io.StringIO(stdin)
    try:
        call_command("deletion_ledger", "replay", "--stdin", stdout=out)
    finally:
        sys.stdin = original
    return out.getvalue()


def test_replay_deletes_again_what_a_restore_brought_back():
    deleted_at = timezone.now()
    back, stays = user_named("a"), user_named("b")
    get_user_model().objects.update(date_joined=deleted_at - timedelta(days=1))
    ledger.append((back.pk, deleted_at))

    assert replay() == "Deleted again: 1.\n"
    assert list(get_user_model().objects.values_list("pk", flat=True)) == [stays.pk]
    # Not written twice, so that it is still pruned in time.
    assert numbers() == [back.pk]
    assert replay() == "Deleted again: 0.\n"


def test_replay_takes_a_ledger_from_a_backup():
    deleted_at = timezone.now()
    user = user_named("a", date_joined=deleted_at - timedelta(days=1))
    number = user.pk

    replay(f"{number} {deleted_at.isoformat()}\n")

    assert not get_user_model().objects.filter(pk=number).exists()
    assert numbers() == [number]


def test_a_number_in_the_ledger_is_never_given_out_again():
    highest = user_named("a").pk + 1000
    ledger.append((highest, timezone.now()))

    replay()

    assert user_named("b").pk > highest


def test_a_newcomer_under_a_reused_number_is_left_alone():
    newcomer = user_named("a")
    ledger.append((newcomer.pk, newcomer.date_joined - timedelta(days=1)))

    replay()

    assert get_user_model().objects.filter(pk=newcomer.pk).exists()


def test_prune_drops_lines_older_than_31_days():
    now = timezone.now()
    ledger.append((1, now - timedelta(days=32)), (2, now - timedelta(days=30)))
    out = io.StringIO()

    call_command("deletion_ledger", "prune", stdout=out)

    assert out.getvalue() == "Pruned: 1.\n"
    assert numbers() == [2]


def test_show_and_a_cut_off_line(settings):
    now = timezone.now()
    ledger.append((1, now))
    with Path(settings.DELETION_LEDGER).open("a") as file:
        file.write("2 2026-")
    ledger.append((3, now))
    out = io.StringIO()

    call_command("deletion_ledger", "show", stdout=out)

    assert out.getvalue() == f"1 {now.isoformat()}\n3 {now.isoformat()}\n"
