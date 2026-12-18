"""Password reset and change, and e-mail change (tariff-infra#65).

Which Oturumlar end:

- password reset: all of them, and nobody is logged in by it;
- password change while logged in: all but the one that changed it;
- e-mail change: none.
"""

import logging
import re
import time
from http import HTTPStatus

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache

from tests.test_auth import API
from tests.test_auth import EMAIL
from tests.test_auth import PASSWORD
from tests.test_auth import error_codes
from tests.test_auth import login
from tests.test_auth import post
from tests.test_auth import register
from tests.test_auth import sent_code
from tests.test_auth import session
from tests.test_auth import verify
from tests.test_auth import wrong

pytestmark = pytest.mark.django_db

NEW_PASSWORD = "bambaska-ve-uzun-parola-7"  # noqa: S105
NEW_EMAIL = "yeni@example.com"


@pytest.fixture(autouse=True)
def _membership_on(settings):
    settings.MEMBERSHIP_ENABLED = True
    cache.clear()


def second_device(client, email=EMAIL):
    response = login(client, email=email)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()["meta"]["session_token"]


def is_open(client, token):
    return session(client, token).status_code == HTTPStatus.OK


def request_reset(client, email=EMAIL):
    return post(client, "auth/password/request", {"email": email})


def reset(client, token, code, password=NEW_PASSWORD):
    return post(
        client,
        "auth/password/reset",
        {"key": code, "password": password},
        token,
    )


def change_password(client, token, current=PASSWORD, new=NEW_PASSWORD):
    body = {"current_password": current, "new_password": new}
    return post(client, "account/password/change", body, token)


def reauthenticate(client, token, password=PASSWORD):
    return post(client, "auth/reauthenticate", {"password": password}, token)


def change_email(client, token, email=NEW_EMAIL):
    return post(client, "account/email", {"email": email}, token)


def addresses(client, token):
    response = client.get(f"{API}/account/email", HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return {entry["email"]: entry["verified"] for entry in response.json()["data"]}


def start_email_change(client, token, email=NEW_EMAIL):
    assert reauthenticate(client, token).status_code == HTTPStatus.OK
    mail.outbox.clear()
    response = change_email(client, token, email)
    assert response.status_code == HTTPStatus.OK, response.content
    return response


# Password reset


def test_reset_by_code_ends_every_oturum_and_logs_nobody_in(client):
    first = register(client)
    other = second_device(client)
    cache.clear()
    mail.outbox.clear()

    response = request_reset(client)
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    flow = {"id": "password_reset_by_code", "is_pending": True}
    assert flow in response.json()["data"]["flows"]
    process = response.json()["meta"]["session_token"]
    (message,) = mail.outbox
    assert message.to == [EMAIL]

    response = reset(client, process, sent_code())

    assert response.status_code == HTTPStatus.UNAUTHORIZED, response.content
    assert response.json()["meta"]["is_authenticated"] is False
    token = response.json()["meta"].get("session_token", process)
    for ended in (first, other, process, token):
        assert not is_open(client, ended)
    assert login(client).status_code == HTTPStatus.BAD_REQUEST
    assert login(client, password=NEW_PASSWORD).status_code == HTTPStatus.OK
    # Only the code: no "your password was changed" mail.
    assert len(mail.outbox) == 1


def test_reset_from_a_logged_in_device_ends_that_oturum_too(client):
    token = register(client)
    cache.clear()
    response = post(client, "auth/password/request", {"email": EMAIL}, token)
    process = response.json()["meta"].get("session_token", token)

    assert reset(client, process, sent_code()).status_code in (
        HTTPStatus.OK,
        HTTPStatus.UNAUTHORIZED,
    )

    assert not is_open(client, token)
    assert not is_open(client, process)


def test_the_reset_code_dies_after_three_wrong_tries(client):
    register(client)
    cache.clear()
    process = request_reset(client).json()["meta"]["session_token"]
    code = sent_code()

    for _ in range(3):
        assert error_codes(reset(client, process, wrong(code))) == {"incorrect_code"}

    assert reset(client, process, code).status_code == HTTPStatus.CONFLICT
    assert login(client).status_code == HTTPStatus.OK


@pytest.mark.parametrize(
    ("age", "status"),
    [(14 * 60, HTTPStatus.UNAUTHORIZED), (15 * 60 + 1, HTTPStatus.CONFLICT)],
)
def test_the_reset_code_lives_15_minutes(client, monkeypatch, age, status):
    register(client)
    cache.clear()
    process = request_reset(client).json()["meta"]["session_token"]
    code = sent_code()
    later = time.time() + age
    monkeypatch.setattr("time.time", lambda: later)

    assert reset(client, process, code).status_code == status


def test_reset_does_not_say_whether_the_address_is_registered(client):
    register(client)
    cache.clear()
    mail.outbox.clear()

    def walk(email):
        response = request_reset(client, email)
        body = response.json()
        process = body["meta"]["session_token"]
        code = "000000"
        if mail.outbox[-1].to == [EMAIL] and sent_code() == code:
            code = "000001"
        seen = [(response.status_code, body["data"], body["meta"]["is_authenticated"])]
        # A weak password with a wrong code must not be judged against a Hesap.
        for _ in range(4):
            answer = reset(client, process, code, password="kisa")  # noqa: S106
            body = answer.json()
            seen.append((answer.status_code, body.get("errors")))
        answer = client.get(
            f"{API}/auth/password/reset",
            HTTP_X_SESSION_TOKEN=process,
            HTTP_X_PASSWORD_RESET_KEY=code,
        )
        seen.append(answer.status_code)
        return seen

    assert walk(EMAIL) == walk("yok@example.com")


def test_an_unknown_address_gets_a_mail_without_a_code(client):
    request_reset(client, "yok@example.com")

    (message,) = mail.outbox
    assert message.to == ["yok@example.com"]
    assert "hesap bulunmuyor" in message.body
    assert not re.search(r"\d{6}", str(message.body))


def test_a_weak_password_is_refused_and_the_code_stays(client):
    register(client)
    cache.clear()
    process = request_reset(client).json()["meta"]["session_token"]
    code = sent_code()

    for _ in range(4):
        response = reset(client, process, code, password=EMAIL)
        assert error_codes(response) == {"password_too_similar"}

    assert reset(client, process, code).status_code == HTTPStatus.UNAUTHORIZED
    assert login(client, password=NEW_PASSWORD).status_code == HTTPStatus.OK


# Password change while logged in


def test_changing_the_password_ends_the_other_oturumlar(client):
    token = register(client)
    other = second_device(client)

    response = change_password(client, token)

    assert response.status_code == HTTPStatus.OK, response.content
    # This Oturum stays open, under a new token.
    renewed = response.json()["meta"]["session_token"]
    assert renewed != token
    assert is_open(client, renewed)
    assert not is_open(client, token)
    assert not is_open(client, other)
    assert login(client).status_code == HTTPStatus.BAD_REQUEST
    assert login(client, password=NEW_PASSWORD).status_code == HTTPStatus.OK


@pytest.mark.parametrize(
    ("current", "code"),
    [("", "required"), ("yanlis-parola-123", "enter_current_password")],
)
def test_changing_the_password_needs_the_current_one(client, current, code):
    token = register(client)
    other = second_device(client)

    response = change_password(client, token, current=current)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert code in error_codes(response)
    assert is_open(client, token)
    assert is_open(client, other)


def test_a_ziyaretci_cannot_change_a_password_or_an_address(client):
    for response in (
        post(client, "account/password/change", {"new_password": NEW_PASSWORD}),
        reauthenticate(client, None),
    ):
        assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert change_email(client, None).status_code == HTTPStatus.CONFLICT


# E-mail change


def test_changing_the_address_ends_no_oturum(client):
    token = register(client)
    other = second_device(client)

    start_email_change(client, token)

    # The code goes to the new address; until it is entered the old one holds.
    (message,) = mail.outbox
    assert message.to == [NEW_EMAIL]
    code = sent_code()
    assert addresses(client, token) == {EMAIL: True, NEW_EMAIL: False}
    assert login(client, email=NEW_EMAIL).status_code == HTTPStatus.BAD_REQUEST
    assert login(client).status_code == HTTPStatus.OK
    assert session(client, token).json()["data"]["user"]["email"] == EMAIL
    mail.outbox.clear()

    response = verify(client, token, code)

    assert response.status_code == HTTPStatus.OK, response.content
    assert "session_token" not in response.json()["meta"]
    for still_open in (token, other):
        body = session(client, still_open).json()
        assert body["data"]["user"]["email"] == NEW_EMAIL
    # One Hesap, one address.
    assert [(a.email, a.verified, a.primary) for a in EmailAddress.objects.all()] == [
        (NEW_EMAIL, True, True),
    ]
    assert get_user_model().objects.get().email == NEW_EMAIL
    (notice,) = mail.outbox
    assert notice.to == [EMAIL]
    assert NEW_EMAIL in notice.body
    assert login(client).status_code == HTTPStatus.BAD_REQUEST
    assert login(client, email=NEW_EMAIL).status_code == HTTPStatus.OK


def test_changing_the_address_needs_the_password(client):
    token = register(client)
    mail.outbox.clear()

    response = change_email(client, token)
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    # Only by password: allauth's mailed code is not an option.
    offered = {flow["id"] for flow in response.json()["data"]["flows"]}
    assert "reauthenticate" in offered
    assert "reauthenticate_by_code" not in offered
    response = reauthenticate(client, token, "yanlis-parola-123")
    assert error_codes(response) == {"incorrect_password"}
    by_code = post(
        client,
        "auth/reauthenticate/code/request",
        {"email": EMAIL},
        token,
    )
    assert by_code.status_code == HTTPStatus.FORBIDDEN
    assert change_email(client, token).status_code == HTTPStatus.UNAUTHORIZED
    assert not mail.outbox


def test_three_wrong_codes_void_the_address_change(client):
    token = register(client)
    start_email_change(client, token)
    code = sent_code()

    for _ in range(3):
        assert error_codes(verify(client, token, wrong(code))) == {"incorrect_code"}

    assert verify(client, token, code).status_code == HTTPStatus.CONFLICT
    assert addresses(client, token) == {EMAIL: True}
    assert is_open(client, token)


def test_the_address_change_code_is_resent_and_the_change_dropped(client):
    token = register(client)
    start_email_change(client, token)
    cache.clear()  # the 10 second cooldown

    response = post(client, "auth/email/verify/resend", token=token)
    assert response.status_code == HTTPStatus.OK, response.content
    assert mail.outbox[-1].to == [NEW_EMAIL]
    assert len(mail.outbox) == 2

    response = client.delete(
        f"{API}/account/email",
        {"email": NEW_EMAIL},
        content_type="application/json",
        HTTP_X_SESSION_TOKEN=token,
    )
    assert response.status_code == HTTPStatus.OK, response.content
    assert addresses(client, token) == {EMAIL: True}
    assert verify(client, token, sent_code()).status_code == HTTPStatus.CONFLICT


def test_another_hesaps_address_looks_the_same_and_cannot_be_taken(client):
    register(client, "baska@example.com")
    cache.clear()
    token = register(client)
    cache.clear()

    response = start_email_change(client, token, "baska@example.com")

    assert [entry["email"] for entry in response.json()["data"]] == [
        EMAIL,
        "baska@example.com",
    ]
    response = verify(client, token, sent_code())
    assert error_codes(response) == {"email_taken"}
    assert addresses(client, token)[EMAIL] is True


def test_the_current_address_is_not_a_change(client):
    token = register(client)
    assert reauthenticate(client, token).status_code == HTTPStatus.OK

    response = change_email(client, token, EMAIL.upper())

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert error_codes(response) == {"duplicate_email"}


# The mails


def test_the_new_mails_are_plain_turkish_text_without_links(client, caplog):
    token = register(client)
    cache.clear()
    with caplog.at_level(logging.DEBUG):
        start_email_change(client, token)
        notice_and_code = [mail.outbox[-1]]
        code = sent_code()
        mail.outbox.clear()
        verify(client, token, code)
        notice_and_code += mail.outbox
        mail.outbox.clear()
        cache.clear()
        process = request_reset(client, NEW_EMAIL).json()["meta"]["session_token"]
        reset_code = sent_code()
        request_reset(client, "yok@example.com")
        reset(client, process, reset_code)
    messages = notice_and_code + mail.outbox

    assert len(messages) == 4
    for message in messages:
        assert message.subject.startswith("GTİP Tarife Bilgi: ")
        assert message.content_subtype == "plain"
        assert not getattr(message, "alternatives", [])
        assert not re.search(r"https?://|<img|<a |example\.com/", str(message.body))
        assert "GTİP Tarife Bilgi" in message.body
    for secret in (code, reset_code, EMAIL, NEW_EMAIL, token, NEW_PASSWORD):
        assert secret not in caplog.text
