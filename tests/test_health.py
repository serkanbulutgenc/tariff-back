from http import HTTPStatus

import pytest
from django.db import OperationalError

URL = "/api/health/"


@pytest.mark.django_db
def test_healthy(client):
    response = client.get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"status": "ok"}


def test_redis_healthy(client):
    # The test settings name no cache, so this is Django's in-memory one.
    response = client.get("/api/health/redis/")

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"status": "ok"}


def test_database_down(client, monkeypatch):
    def fail():
        raise OperationalError

    monkeypatch.setattr("config.health.connection.cursor", fail)

    response = client.get(URL)

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json() == {"status": "error"}
