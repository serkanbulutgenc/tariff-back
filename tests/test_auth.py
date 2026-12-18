"""Sign-up, code verification, login and logout (tariff-infra#64)."""

import json
import logging
import os
import re
import subprocess
import sys
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.utils import timezone

pytestmark = pytest.mark.django_db

API = "/api/auth/app/v1"
EMAIL = "uye@example.com"
PASSWORD = "uzun-ve-ozgun-parola-42"  # noqa: S105


@pytest.fixture(autouse=True)
def _membership_on(settings):
    settings.MEMBERSHIP_ENABLED = True
    # Rate limit counters and cached sessions.
    cache.clear()


def post(client, path, body=None, token=None, **extra):
    if token:
        extra["HTTP_X_SESSION_TOKEN"] = token
    return client.post(
        f"{API}/{path}",
        json.dumps(body or {}),
        content_type="application/json",
        **extra,
    )


def session(client, token, method="get"):
    send = getattr(client, method)
    return send(f"{API}/auth/session", HTTP_X_SESSION_TOKEN=token)


def signup(client, email=EMAIL, password=PASSWORD, **extra):
    return post(client, "auth/signup", {"email": email, "password": password}, **extra)


def login(client, email=EMAIL, password=PASSWORD):
    return post(client, "auth/login", {"email": email, "password": password})


def sent_code(message=None):
    body = str((message or mail.outbox[-1]).body)
    (code,) = re.findall(r"(?<!\d)\d{6}(?!\d)", body)
    return code


def wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


def verify(client, token, code):
    return post(client, "auth/email/verify", {"key": code}, token)


def pending_verification(response):
    return any(
        flow["id"] == "verify_email" and flow.get("is_pending")
        for flow in response.json()["data"]["flows"]
    )


def register(client, email=EMAIL):
    """A verified Üye with an open Oturum; returns its token."""
    token = signup(client, email).json()["meta"]["session_token"]
    response = verify(client, token, sent_code())
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()["meta"].get("session_token", token)


def error_codes(response):
    return {error["code"] for error in response.json()["errors"]}


@pytest.mark.parametrize(
    "path",
    [
        "/api/auth",
        "/api/auth/",
        f"{API}/config",
        f"{API}/auth/session",
        f"{API}/auth/signup",
        f"{API}/auth/login",
        f"{API}/auth/password/request",
        f"{API}/auth/password/reset",
        f"{API}/auth/reauthenticate",
        f"{API}/account/password/change",
        f"{API}/account/email",
        "/api/v1/me",
        "/api/v1/me/",
        "/api/v1/me/favorites/",
        "/api/v1/me/favorites/0101/",
    ],
)
def test_membership_off_answers_404(client, settings, path):
    settings.MEMBERSHIP_ENABLED = False

    for method in ("get", "post", "put", "delete"):
        response = getattr(client, method)(path)
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert response.json()["code"] == "not_found"
    assert not mail.outbox


PRODUCTION_PROBE = """
import json, django
django.setup()
from django.conf import settings
from django.test import Client

client = Client()
print(json.dumps([
    settings.MEMBERSHIP_ENABLED,
    client.get("/api/auth/app/v1/config", secure=True).status_code,
    client.post("/api/auth/app/v1/auth/signup", secure=True).status_code,
    client.get("/api/v1/me/", secure=True).status_code,
]))
"""


def test_production_has_membership_off_by_default():
    env = os.environ | {
        "DJANGO_SETTINGS_MODULE": "config.settings.production",
        "DJANGO_SECRET_KEY": "x" * 50,
        "DJANGO_ADMIN_URL": "admin/",
        "DJANGO_ALLOWED_HOSTS": "testserver",
        "DATABASE_URL": "postgres://u:p@localhost/x",
        "SENTRY_DSN": "",
    }
    env.pop("MEMBERSHIP_ENABLED", None)

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", PRODUCTION_PROBE],
        cwd=Path(__file__).parent.parent,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    assert json.loads(result.stdout.splitlines()[-1]) == [False, 404, 404, 404]


def test_only_the_app_client_is_mounted(client):
    assert client.get(f"{API}/config").status_code == HTTPStatus.OK
    browser = client.get("/api/auth/browser/v1/config")
    assert browser.status_code == HTTPStatus.NOT_FOUND


def test_no_mfa_social_or_device_list_apps():
    for name in ("allauth.mfa", "allauth.socialaccount", "allauth.usersessions"):
        assert not apps.is_installed(name)


def test_signup_code_login_logout(client):
    response = signup(client)
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert pending_verification(response)
    token = response.json()["meta"]["session_token"]
    (message,) = mail.outbox
    assert message.to == [EMAIL]

    response = verify(client, token, sent_code())
    assert response.status_code == HTTPStatus.OK, response.content
    token = response.json()["meta"].get("session_token", token)
    assert session(client, token).json()["data"]["user"]["email"] == EMAIL

    response = session(client, token, "delete")
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert not Session.objects.filter(session_key=token).exists()
    assert session(client, token).status_code == HTTPStatus.GONE

    response = login(client, email=EMAIL.upper())
    assert response.status_code == HTTPStatus.OK, response.content
    assert response.json()["meta"]["session_token"] != token


def test_the_account_holds_no_username_of_its_owner(client):
    register(client)

    user = get_user_model().objects.get()
    assert "uye" not in user.username
    assert (user.first_name, user.last_name) == ("", "")


def test_an_unverified_account_cannot_log_in_until_the_code(client):
    signup(client)
    cache.clear()  # the resend cooldown

    response = login(client)
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert pending_verification(response)
    token = response.json()["meta"]["session_token"]
    assert session(client, token).status_code == HTTPStatus.UNAUTHORIZED

    assert verify(client, token, sent_code()).status_code == HTTPStatus.OK


def test_three_wrong_codes_void_the_code(client):
    token = signup(client).json()["meta"]["session_token"]
    code = sent_code()

    for _ in range(3):
        response = verify(client, token, wrong(code))
        assert error_codes(response) == {"incorrect_code"}

    assert verify(client, token, code).status_code == HTTPStatus.CONFLICT


def test_the_code_expires_after_15_minutes(client, monkeypatch):
    token = signup(client).json()["meta"]["session_token"]
    code = sent_code()
    later = timezone.now().timestamp() + 15 * 60 + 1
    monkeypatch.setattr("time.time", lambda: later)

    assert verify(client, token, code).status_code != HTTPStatus.OK


def test_resend_sends_a_new_code(client):
    token = signup(client).json()["meta"]["session_token"]
    assert post(client, "auth/email/verify/resend", token=token).status_code == (
        HTTPStatus.TOO_MANY_REQUESTS
    )
    cache.clear()  # the 10 second cooldown

    response = post(client, "auth/email/verify/resend", token=token)

    assert response.status_code == HTTPStatus.OK, response.content
    assert len(mail.outbox) == 2
    assert verify(client, token, sent_code()).status_code == HTTPStatus.OK


def test_signing_up_again_looks_the_same_and_tells_the_owner(client):
    register(client)
    cache.clear()
    mail.outbox.clear()

    again = signup(client, email=EMAIL.upper())
    fresh = signup(client, email="baska@example.com")

    def shape(response):
        body = response.json()
        return response.status_code, body["data"], body["meta"]["is_authenticated"]

    assert shape(again) == shape(fresh)
    told, _ = mail.outbox
    assert told.to == [EMAIL]
    assert "zaten" in told.body
    assert not re.search(r"\d{6}", str(told.body))
    assert get_user_model().objects.count() == 2


def test_login_errors_do_not_say_which_part_was_wrong(client):
    register(client)

    wrong_password = login(client, password="yanlis-parola-123")  # noqa: S106
    unknown = login(client, email="yok@example.com")

    assert wrong_password.status_code == HTTPStatus.BAD_REQUEST
    assert wrong_password.json() == unknown.json()
    assert error_codes(unknown) == {"email_password_mismatch"}


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("k7#pQz!m2", "password_too_short"),
        ("k7#pQz!m2x" * 13, "password_too_long"),
        ("password123", "password_too_common"),
        ("uye@example.com", "password_too_similar"),
    ],
)
def test_weak_passwords_are_refused(client, password, code):
    response = signup(client, password=password)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert code in error_codes(response)
    assert not mail.outbox


@pytest.mark.parametrize("password", ["1739465028", "k7#pQz!m2x" * 12 + "abcdefgh"])
def test_there_are_no_composition_rules(client, password):
    assert signup(client, password=password).status_code == HTTPStatus.UNAUTHORIZED


def test_the_mails_are_plain_turkish_text_without_links(client):
    register(client)
    cache.clear()
    signup(client)

    assert len(mail.outbox) == 2
    for message in mail.outbox:
        assert message.subject.startswith("GTİP Tarife Bilgi: ")
        assert message.content_subtype == "plain"
        assert not getattr(message, "alternatives", [])
        assert not re.search(r"https?://|<img|<a |example\.com/", str(message.body))
        assert "GTİP Tarife Bilgi" in message.body


def test_an_oturum_lasts_30_days_from_its_last_use(client):
    token = register(client)
    Session.objects.filter(session_key=token).update(
        expire_date=timezone.now() + timedelta(days=1),
    )

    assert session(client, token).status_code == HTTPStatus.OK

    left = Session.objects.get(session_key=token).expire_date - timezone.now()
    assert timedelta(days=29, hours=23) < left <= timedelta(days=30)


def test_oturumlar_survive_an_empty_cache(client):
    token = register(client)
    cache.clear()

    assert session(client, token).status_code == HTTPStatus.OK


def test_an_expired_oturum_is_not_authenticated(client):
    token = register(client)
    Session.objects.filter(session_key=token).update(expire_date=timezone.now())
    cache.clear()

    assert session(client, token).status_code == HTTPStatus.UNAUTHORIZED


def test_signup_is_limited_to_5_an_hour_per_ip_behind_caddy(client, caplog):
    def attempt(number, ip):
        return signup(
            client,
            email=f"uye{number}@example.com",
            HTTP_X_FORWARDED_FOR=f"10.9.9.9, {ip}",
        )

    for number in range(5):
        assert attempt(number, "203.0.113.7").status_code == HTTPStatus.UNAUTHORIZED
    with caplog.at_level(logging.DEBUG):
        limited = attempt(5, "203.0.113.7")

    assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert attempt(6, "203.0.113.8").status_code == HTTPStatus.UNAUTHORIZED
    assert f"Rate limited: POST {API}/auth/signup" in caplog.messages
    assert "203.0.113" not in caplog.text
    assert "@example.com" not in caplog.text


def test_neither_codes_nor_addresses_are_logged(client, caplog):
    with caplog.at_level(logging.DEBUG):
        token = signup(client).json()["meta"]["session_token"]
        code = sent_code()
        verify(client, token, wrong(code))
        response = verify(client, token, code)
        token = response.json()["meta"].get("session_token", token)
        session(client, token, "delete")

    for secret in (code, EMAIL, token, PASSWORD):
        assert secret not in caplog.text


def test_without_redis_authentication_is_refused_with_429(client, settings):
    token = register(client)
    settings.CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": "redis://127.0.0.1:1/0",
        },
    }

    responses = [
        signup(client, email="baska@example.com"),
        login(client),
        session(client, token),
        session(client, token, "delete"),
    ]

    for response in responses:
        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS, response.content
