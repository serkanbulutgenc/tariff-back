"""The Yönetici finds Üyeler, switches them off and on, and deletes them (#105).

An Üye is a Hesap that signed up: staff and superusers are never among them, and
asking for one by number answers like a number nobody has. Nothing of an Üye's
data is read or changed here, and there is no logging in as one.

Nothing here logs: an address must never end up in a log.
"""

from datetime import datetime  # noqa: TC003 -- ninja reads it at runtime
from http import HTTPStatus
from typing import Literal

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import QuerySet
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from ninja import Field
from ninja import Path
from ninja import Router
from ninja import Schema
from ninja import Status

from apps.me.auth import XSessionToken
from apps.members.deletion import delete_account
from apps.members.deletion import end_sessions
from apps.members.models import InactivityWarning
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

PAGE_SIZE = 20
# Far more pages than there are; keeps the offset in the database's range.
MAX_PAGE = 100_000
# The column's range.
MAX_ID = 2**63 - 1

router = Router(auth=XSessionToken(), tags=["yonetim"])


class UyeSearch(Schema):
    """In a body, not the URL: an address must not end up in an access log."""

    # Part of an e-mail address; empty finds everyone. PostgreSQL takes no NUL.
    q: str = Field("", max_length=254, pattern=r"^[^\x00]*$")
    page: int = Field(1, ge=1, le=MAX_PAGE)


class Uye(Schema):
    id: int
    email: str
    joined_at: datetime
    last_login: datetime | None
    # "unverified": signed up, but the code was never entered.
    status: Literal["active", "unverified", "disabled"]


class UyePage(Schema):
    count: int
    page: int
    page_size: int
    results: list[Uye]


def _uyeler() -> QuerySet:
    addresses = EmailAddress.objects.filter(user=OuterRef("pk"))
    return (
        get_user_model()
        .objects.filter(Exists(addresses), is_staff=False, is_superuser=False)
        .annotate(verified=Exists(addresses.filter(verified=True)))
    )


def _shown(user) -> dict:
    status = "active" if user.verified else "unverified"
    return {
        "id": user.pk,
        "email": user.email,
        "joined_at": user.date_joined,
        "last_login": user.last_login,
        "status": status if user.is_active else "disabled",
    }


def _locked(uye_id: int):
    """The Üye, locked until the request ends."""
    user = _uyeler().select_for_update(of=("self",)).filter(pk=uye_id).first()
    if user is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "uye_not_found", "Üye bulunamadı.")
    return user


_ERRORS = {HTTPStatus.NOT_FOUND: ErrorOut, HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut}
_ID = Path(..., ge=1, le=MAX_ID)


@router.post(
    "search/",
    response={HTTPStatus.OK: UyePage, **_ERRORS},
    operation_id="search_uyeler",
)
def search(request: HttpRequest, body: UyeSearch):
    """Newest sign-up first. A page past the end is empty."""
    found = _uyeler()
    if term := body.q.strip():
        found = found.filter(email__icontains=term)
    start = (body.page - 1) * PAGE_SIZE
    rows = found.order_by("-date_joined", "-pk")[start : start + PAGE_SIZE]
    return {
        "count": found.count(),
        "page": body.page,
        "page_size": PAGE_SIZE,
        "results": [_shown(user) for user in rows],
    }


@router.post(
    "{uye_id}/disable/",
    response={HTTPStatus.OK: Uye, **_ERRORS},
    operation_id="disable_uye",
)
def disable(request: HttpRequest, uye_id: int = _ID):
    """Ends every Oturum; the Üye cannot log in until switched on again."""
    user = _locked(uye_id)
    user.is_active = False
    user.save(update_fields=["is_active"])
    end_sessions(user.pk)
    return _shown(user)


@router.post(
    "{uye_id}/enable/",
    response={HTTPStatus.OK: Uye, **_ERRORS},
    operation_id="enable_uye",
)
def enable(request: HttpRequest, uye_id: int = _ID):
    """The ended Oturumlar stay ended."""
    user = _locked(uye_id)
    if not user.is_active:
        user.is_active = True
        user.save(update_fields=["is_active"])
        # A warning of deletion for disuse, sent while logging in was impossible,
        # gave no notice: the clean-up starts over.
        InactivityWarning.objects.filter(user=user).delete()
    return _shown(user)


@router.delete(
    "{uye_id}/",
    response={HTTPStatus.NO_CONTENT: None, **_ERRORS},
    operation_id="delete_uye",
)
def delete(request: HttpRequest, uye_id: int = _ID):
    """For good, as the Üye's own deletion: into the deletion ledger."""
    delete_account(_locked(uye_id))
    return Status(HTTPStatus.NO_CONTENT, None)
