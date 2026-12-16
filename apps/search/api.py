from http import HTTPStatus

from django.http import HttpRequest
from ninja import Query
from ninja import Router

from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .index import MAX_RESULT_WINDOW
from .query import PAGE_SIZE
from .query import SearchUnavailableError
from .query import search
from .schemas import SearchOut

MAX_QUERY_LENGTH = 200
MAX_PAGE = MAX_RESULT_WINDOW // PAGE_SIZE

router = Router()


@router.get(
    "search/",
    response={HTTPStatus.OK: SearchOut, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="search",
)
def search_nodes(
    request: HttpRequest,
    q: str = Query("", max_length=MAX_QUERY_LENGTH),
    page: int = Query(1, ge=1, le=MAX_PAGE),
):
    try:
        return search(q, page)
    except SearchUnavailableError as exc:
        raise ApiError(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "search_unavailable",
            "Arama şu anda kullanılamıyor.",
        ) from exc
