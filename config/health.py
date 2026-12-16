from http import HTTPStatus

from django.db import DatabaseError
from django.db import connection
from django.db import transaction
from django.http import HttpRequest
from django.http import JsonResponse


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
