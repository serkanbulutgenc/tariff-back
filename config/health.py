from http import HTTPStatus

from django.core.cache import cache
from django.db import DatabaseError
from django.db import connection
from django.db import transaction
from django.http import HttpRequest
from django.http import JsonResponse
from redis.exceptions import RedisError


# ATOMIC_REQUESTS would fail before the view when the database is down.
@transaction.non_atomic_requests
def health(request: HttpRequest) -> JsonResponse:
    """Liveness for containers and deploys. Checks the database only."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "error"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
    return JsonResponse({"status": "ok"})


@transaction.non_atomic_requests
def redis_health(request: HttpRequest) -> JsonResponse:
    """For the uptime monitor only: without Redis, reading still works.

    Containers and deploys must not ask for it (tariff-infra#55).
    """
    try:
        # A write: rate limits need one, and a full Redis can still answer reads.
        cache.set("health", 1, timeout=60)
    except RedisError:
        return JsonResponse({"status": "error"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
    return JsonResponse({"status": "ok"})
