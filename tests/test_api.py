import time
from http import HTTPStatus

import pytest
from allauth.mfa.totp.internal import auth as totp_auth
from django.urls import reverse

from tests.factories import UserFactory

SCHEMA_URL = "/api/v1/openapi.json"
DOCS_URL = "/api/v1/docs"


@pytest.mark.django_db  # ATOMIC_REQUESTS opens a transaction for every request
def test_openapi_schema_is_public(client):
    response = client.get(SCHEMA_URL)

    assert response.status_code == HTTPStatus.OK
    assert "openapi" in response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("logged_in", [False, True])
def test_docs_redirect_non_staff_to_admin_login(client, logged_in):
    if logged_in:
        client.force_login(UserFactory.create())

    response = client.get(DOCS_URL)

    assert response.status_code == HTTPStatus.FOUND
    assert response.url.startswith(reverse("admin:login"))


@pytest.mark.django_db
def test_staff_can_log_in_and_read_docs(client):
    user = UserFactory.create(staff=True)
    secret = totp_auth.generate_totp_secret()
    totp_auth.TOTP.activate(user, secret)
    counter = int(time.time()) // 30
    code = totp_auth.format_hotp_value(totp_auth.hotp_value(secret, counter))
    client.post(
        reverse("admin:login"),
        {"username": user.username, "password": "password", "code": code},
    )

    response = client.get(DOCS_URL)

    assert response.status_code == HTTPStatus.OK
    assert SCHEMA_URL in response.content.decode()
