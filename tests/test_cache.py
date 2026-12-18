from http import HTTPStatus

import pytest
from django.core.cache import cache
from redis.exceptions import ConnectionError as RedisConnectionError

from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db


@pytest.fixture
def redis_down(settings):
    """Production's kind of cache, pointed at a port nothing listens on."""
    settings.CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": "redis://127.0.0.1:1/0",
        },
    }


def test_public_reads_do_not_need_redis(client, redis_down):
    publish_synthetic()
    with pytest.raises(RedisConnectionError):
        cache.get("any")

    for url in [
        "/api/health/",
        "/api/v1/meta/",
        "/api/v1/sections/",
        "/api/v1/sections/10/",
        "/api/v1/nodes/index/",
        "/api/v1/nodes/0101/",
        "/api/v1/search/?q=at",
    ]:
        assert client.get(url).status_code == HTTPStatus.OK, url
    calculation = client.post(
        "/api/v1/calculate/",
        {
            "code": "010129100000",
            "group": "DU",
            "cif": "1000",
            "kdv_rate": "20",
            "igv_rate": "0",
        },
        content_type="application/json",
    )
    assert calculation.status_code == HTTPStatus.OK, calculation.content


def test_redis_health_reports_an_outage(client, redis_down):
    response = client.get("/api/health/redis/")

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json() == {"status": "error"}
