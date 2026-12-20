"""The Yönetici, the authenticator code and what is 404 (tariff-infra#97)."""

import time
from http import HTTPStatus

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal import auth
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError
from django.core.management import call_command

from config.api import api

from .test_auth import API
from .test_auth import PASSWORD
from .test_auth import login
from .test_auth import post

pytestmark = pytest.mark.django_db

SESSION = "/api/v1/yonetim/oturum/"
TOTP = f"{API}/account/authenticators/totp"
EMAIL = "yonetici@example.com"


@pytest.fixture(autouse=True)
def _on(settings):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    # Rate limit counters, used codes and cached sessions.
    cache.clear()


def account(*, staff=True, email=EMAIL):
    user = get_user_model().objects.create_user(
        username=email.split("@")[0],
        email=email,
        password=PASSWORD,
        is_staff=staff,
    )
    EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def now_code(secret, step=0):
    return auth.format_hotp_value(
        auth.hotp_value(secret, int(time.time()) // 30 + step),
    )


def enrol(user):
    secret = auth.generate_totp_secret()
    auth.TOTP.activate(user, secret)
    return secret


def get(client, path, token=None):
    extra = {"HTTP_X_SESSION_TOKEN": token} if token else {}
    return client.get(path, **extra)


def token_of(response):
    return response.json()["meta"]["session_token"]


def enter_code(client, secret, email=EMAIL):
    """A whole login: password, then code."""
    response = login(client, email)
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    pending = [f for f in response.json()["data"]["flows"] if f.get("is_pending")]
    assert [f["id"] for f in pending] == ["mfa_authenticate"]
    token = token_of(response)
    response = post(client, "auth/2fa/authenticate", {"code": now_code(secret)}, token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()["meta"].get("session_token", token)


def admin_paths():
    """Every management operation, so that a new one is checked without asking."""
    schema = api.get_openapi_schema()
    return [
        (method, path)
        for path, operations in schema["paths"].items()
        if path.startswith("/api/v1/yonetim/")
        for method in operations
    ]


def assert_hidden(client, token=None):
    paths = admin_paths()
    assert paths
    extra = {"HTTP_X_SESSION_TOKEN": token} if token else {}
    for _, path in paths:
        for method in ("get", "post", "put", "patch", "delete"):
            response = getattr(client, method)(path, **extra)
            assert response.status_code == HTTPStatus.NOT_FOUND, (method, path)
            assert response.json()["code"] == "not_found"
            assert response["Cache-Control"] == "private, no-store"


def test_yonetici_logs_in_with_the_code(client):
    secret = enrol(account())

    token = enter_code(client, secret)
    response = get(client, SESSION, token)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"email": EMAIL}
    assert response["Cache-Control"] == "private, no-store"


def test_anonymous_uye_and_stale_token_see_nothing(client):
    account(staff=False, email="uye@example.com")
    token = token_of(login(client, "uye@example.com"))

    assert_hidden(client)
    assert_hidden(client, token)
    assert_hidden(client, "yok")


def test_staff_without_the_code_sees_nothing(client):
    account()
    token = token_of(login(client, EMAIL))

    assert_hidden(client, token)
    # Nor does an Oturum older than the authenticator gain anything by it.
    enrol(get_user_model().objects.get(email=EMAIL))
    assert_hidden(client, token)


def test_no_longer_staff_or_reset_sees_nothing(client):
    user = account()
    token = enter_code(client, enrol(user))

    user.is_staff = False
    user.save()
    assert_hidden(client, token)

    user.is_staff = True
    user.save()
    Authenticator.objects.all().delete()
    enrol(user)
    assert_hidden(client, token)


def test_panel_off_sees_nothing(client, settings):
    token = enter_code(client, enrol(account()))
    paths = admin_paths()
    settings.ADMIN_PANEL_ENABLED = False

    for _, path in paths:
        assert get(client, path, token).status_code == HTTPStatus.NOT_FOUND
    assert get(client, TOTP, token).status_code == HTTPStatus.NOT_FOUND
    assert "yonetim" not in client.get("/api/v1/openapi.json").content.decode()


def test_mfa_endpoints_do_not_exist_for_a_uye(client):
    account(staff=False, email="uye@example.com")
    token = token_of(login(client, "uye@example.com"))

    for path in (
        f"{API}/account/authenticators",
        TOTP,
        f"{API}/auth/2fa/authenticate",
        f"{API}/auth/2fa/reauthenticate",
    ):
        for method in ("get", "post", "delete"):
            for extra in ({"HTTP_X_SESSION_TOKEN": token},):
                response = getattr(client, method)(path, **extra)
                assert response.status_code == HTTPStatus.NOT_FOUND, (method, path)
    assert get(client, TOTP).status_code == HTTPStatus.NOT_FOUND
    assert not Authenticator.objects.exists()


def test_staff_sets_it_up_then_logs_in_with_it(client):
    account()
    token = token_of(login(client, EMAIL))

    offer = get(client, TOTP, token)
    assert offer.status_code == HTTPStatus.NOT_FOUND
    secret = offer.json()["meta"]["secret"]
    assert "otpauth://totp/" in offer.json()["meta"]["totp_url"]
    # A login is not yet the recent password check that allauth wants.
    response = post(client, "account/authenticators/totp", {"code": "0"}, token)
    assert response.status_code != HTTPStatus.OK
    post(client, "auth/reauthenticate", {"password": PASSWORD}, token)
    response = post(
        client,
        "account/authenticators/totp",
        {"code": now_code(secret, -1)},
        token,
    )
    assert response.status_code == HTTPStatus.OK, response.content

    # Setting it up is not entering it, and changing it now needs the code.
    assert_hidden(client, token)
    assert get(client, TOTP, token).status_code == HTTPStatus.NOT_FOUND
    assert get(client, SESSION, enter_code(client, secret)).status_code == 200
    assert not Authenticator.objects.filter(
        type=Authenticator.Type.RECOVERY_CODES,
    ).exists()


def admin_login(client, code, name=EMAIL, password=PASSWORD):
    body = {"username": name, "password": password, "code": code}
    return client.post("/admin/login/?next=/admin/", body)


def test_django_admin_needs_the_code(client):
    secret = enrol(account())

    assert client.get("/admin/login/").content.count(b'name="code"') == 1
    for body in ("", now_code(secret, 10)):
        response = admin_login(client, body)
        assert response.status_code == HTTPStatus.OK
    assert client.get("/admin/").status_code == HTTPStatus.FOUND

    response = admin_login(client, now_code(secret))
    assert response.status_code == HTTPStatus.FOUND, response.content
    assert client.get("/admin/").status_code == HTTPStatus.OK
    assert client.get("/api/v1/docs").status_code == HTTPStatus.OK


def test_django_admin_refuses_staff_without_an_authenticator(client):
    user = account()

    assert admin_login(client, "123456").status_code == HTTPStatus.OK
    # Nor does a session that was opened with the password alone.
    client.force_login(user)
    assert client.get("/admin/").status_code == HTTPStatus.FOUND
    assert client.get("/api/v1/docs").status_code == HTTPStatus.FOUND


def test_command_sets_up_and_resets(client, monkeypatch):
    account()
    secrets = []
    generate = auth.generate_totp_secret

    def remember():
        secrets.append(generate())
        return secrets[-1]

    monkeypatch.setattr(auth, "generate_totp_secret", remember)
    monkeypatch.setattr("builtins.input", lambda _: "000000x")
    with pytest.raises(CommandError):
        call_command("staff_totp", EMAIL)
    assert not Authenticator.objects.exists()

    monkeypatch.setattr("builtins.input", lambda _: now_code(secrets[-1]))
    call_command("staff_totp", EMAIL)
    token = enter_code(client, secrets[-1])
    assert get(client, SESSION, token).status_code == HTTPStatus.OK

    call_command("staff_totp", EMAIL, reset=True)
    assert not Authenticator.objects.exists()
    assert_hidden(client, token)


def test_command_is_for_staff_only():
    account(staff=False)

    with pytest.raises(CommandError):
        call_command("staff_totp", EMAIL)


def test_production_state_is_set_up_from_the_shell(client, settings, monkeypatch):
    """Membership and panel off: how /admin is got back into after the deploy."""
    settings.MEMBERSHIP_ENABLED = False
    settings.ADMIN_PANEL_ENABLED = False
    account()
    secret = auth.generate_totp_secret()
    monkeypatch.setattr(auth, "generate_totp_secret", lambda: secret)
    monkeypatch.setattr("builtins.input", lambda _: now_code(secret))

    assert admin_login(client, "").status_code == HTTPStatus.OK
    assert client.get("/admin/").status_code == HTTPStatus.FOUND
    call_command("staff_totp", EMAIL)
    response = admin_login(client, now_code(secret))

    assert response.status_code == HTTPStatus.FOUND, response.content
    assert client.get("/admin/").status_code == HTTPStatus.OK
    assert client.get("/api/v1/docs").status_code == HTTPStatus.OK
