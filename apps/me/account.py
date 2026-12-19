"""The Üye's right to take their data away, and to delete the Hesap (#70).

Both ask for the password again: an open Oturum alone is not enough.
"""

from http import HTTPStatus

from allauth.core import ratelimit
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from django.utils import timezone
from ninja import Router
from ninja import Status
from redis.exceptions import RedisError

from apps.members.deletion import delete_account
from apps.tariff.api import current_edition
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .auth import XSessionToken
from .models import CodeList
from .models import Favorite
from .models import RecentVisit
from .records import records_of
from .schemas import AccountExport
from .schemas import PasswordIn

router = Router(auth=XSessionToken(), tags=["me"])


def _confirm_password(request: HttpRequest, password: str) -> None:
    """Counted against the same limit as allauth's own reauthentication."""
    try:
        allowed = ratelimit.consume(request, action="reauthenticate", user=request.auth)
    except RedisError:
        allowed = False  # Without Redis there is no limit, so no password is tried.
    if not allowed:
        message = "Çok fazla deneme, lütfen biraz sonra tekrar deneyin."
        raise ApiError(HTTPStatus.TOO_MANY_REQUESTS, "rate_limited", message)
    if not request.auth.check_password(password):
        message = "Parola hatalı."
        raise ApiError(HTTPStatus.FORBIDDEN, "wrong_password", message)


_ERRORS = {
    HTTPStatus.UNAUTHORIZED: ErrorOut,
    HTTPStatus.FORBIDDEN: ErrorOut,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    HTTPStatus.TOO_MANY_REQUESTS: ErrorOut,
}


@router.post(
    "delete/",
    response={HTTPStatus.NO_CONTENT: None, **_ERRORS},
    operation_id="delete_account",
)
def delete(request: HttpRequest, body: PasswordIn):
    """The Hesap, everything saved in it and every Oturum, at once and for good."""
    _confirm_password(request, body.password)
    delete_account(request.auth)
    return Status(HTTPStatus.NO_CONTENT, None)


@router.post(
    "export/",
    response={
        HTTPStatus.OK: AccountExport,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
        **_ERRORS,
    },
    operation_id="export_account",
    exclude_unset=True,
)
def export(request: HttpRequest, body: PasswordIn):
    """Everything the Hesap holds, except its password hash and Oturum tokens."""
    _confirm_password(request, body.password)
    edition = current_edition()
    member = request.auth
    lists = CodeList.objects.filter(member=member).prefetch_related("entries")
    return {
        "exported_at": timezone.now(),
        "email": member.email,
        "joined_at": member.date_joined,
        "favorites": records_of(edition, Favorite.objects.filter(member=member)),
        "lists": [
            {
                "name": code_list.name,
                "created_at": code_list.created_at,
                "entries": records_of(edition, code_list.entries.all()),
            }
            for code_list in lists
        ],
        "recent": records_of(edition, RecentVisit.objects.filter(member=member)),
    }
