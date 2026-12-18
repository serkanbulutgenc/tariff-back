"""The Üye's own data. Authenticated by X-Session-Token only, never by cookie."""

from http import HTTPStatus

from django.http import HttpRequest
from ninja import Query
from ninja import Router
from ninja import Status

from apps.tariff.api import current_edition
from apps.tariff.schemas import ErrorOut

from .auth import XSessionToken
from .models import Favorite
from .recent import router as recent_router
from .records import MAX_PAGE
from .records import coded_node
from .records import limit_reached
from .records import lock_member
from .records import missing_count
from .records import page_of
from .records import records_of
from .schemas import Record
from .schemas import RecordPage

FAVORITE_LIMIT = 200
# Names the collection in limit_reached.
FAVORITES = "favorites"

router = Router(auth=XSessionToken(), tags=["me"])
router.add_router("recent/", recent_router)


@router.get(
    "favorites/",
    response={
        HTTPStatus.OK: RecordPage,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="list_favorites",
    exclude_unset=True,
)
def list_favorites(request: HttpRequest, page: int = Query(1, ge=1, le=MAX_PAGE)):
    """Newest first. A page past the end is empty."""
    edition = current_edition()
    favorites = Favorite.objects.filter(member=request.auth)
    body = page_of(edition, favorites, page)
    body["missing_count"] = missing_count(edition, favorites)
    return body


@router.put(
    "favorites/{code}/",
    response={
        HTTPStatus.OK: Record,
        HTTPStatus.UNAUTHORIZED: ErrorOut,
        HTTPStatus.NOT_FOUND: ErrorOut,
        HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="add_favorite",
    exclude_unset=True,
)
def add_favorite(request: HttpRequest, code: str):
    """Idempotent: a Kod that is already a Favori keeps its place."""
    edition = current_edition()
    lock_member(request.auth)
    favorites = Favorite.objects.filter(member=request.auth)
    favorite = favorites.filter(code=code).first()
    if favorite is None:
        node = coded_node(edition, code)
        if favorites.count() >= FAVORITE_LIMIT:
            message = f"En çok {FAVORITE_LIMIT} Favori kaydedebilirsiniz."
            raise limit_reached(FAVORITES, FAVORITE_LIMIT, message)
        favorite = Favorite.objects.create(
            member=request.auth,
            code=node.code,
            name=node.name,
        )
    (record,) = records_of(edition, [favorite])
    return record


@router.delete(
    "favorites/{code}/",
    response={HTTPStatus.NO_CONTENT: None, HTTPStatus.UNAUTHORIZED: ErrorOut},
    operation_id="remove_favorite",
)
def remove_favorite(request: HttpRequest, code: str):
    """Also for a Kod no edition has any more. Removing twice is fine."""
    Favorite.objects.filter(member=request.auth, code=code).delete()
    return Status(HTTPStatus.NO_CONTENT, None)
