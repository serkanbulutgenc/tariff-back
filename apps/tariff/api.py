import hashlib
from http import HTTPStatus

from django.conf import settings
from django.http import HttpRequest
from django.http import HttpResponse
from django.utils.cache import get_conditional_response
from ninja import Router

from config.errors import ApiError

from .models import Edition
from .models import Level
from .queries import ancestors_of
from .queries import children_of
from .queries import rates_of
from .schemas import ErrorOut
from .schemas import Meta
from .schemas import NodeDetail
from .schemas import SectionDetail
from .schemas import SectionList

CACHE_CONTROL = "public, max-age=300"
# Bounds the lookup: larger integers overflow the database column.
MAX_SECTION_NO = 99

router = Router()


def _current_edition() -> Edition:
    edition = Edition.objects.filter(is_current=True).first()
    if edition is None:
        raise ApiError(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "data_unavailable",
            "Tarife verisi henüz yayınlanmadı.",
        )
    return edition


def _not_modified(
    request: HttpRequest,
    response: HttpResponse,
    edition: Edition,
    variant: str = "",
) -> HttpResponse | None:
    """Set the cache headers; return a 304 if the client is up to date."""
    # Publishing time is part of the tag so that a rollback changes it too.
    etag = f'"{edition.year}-{edition.published_at.timestamp()}{variant}"'
    response["ETag"] = etag
    response["Cache-Control"] = CACHE_CONTROL
    result = get_conditional_response(request, etag=etag, response=response)
    return None if result is response else result


@router.get(
    "sections/",
    response={HTTPStatus.OK: SectionList, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="list_sections",
)
def list_sections(request: HttpRequest, response: HttpResponse):
    edition = _current_edition()
    cached = _not_modified(request, response, edition)
    if cached:
        return cached
    sections = edition.nodes.filter(level=Level.SECTION).order_by("section_no")
    return {
        "edition": edition.year,
        "sections": [{"no": s.section_no, "name": s.name} for s in sections],
    }


@router.get(
    "sections/{no}/",
    response={
        HTTPStatus.OK: SectionDetail,
        HTTPStatus.NOT_FOUND: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="get_section",
)
def get_section(request: HttpRequest, response: HttpResponse, no: int):
    edition = _current_edition()
    section = (
        edition.nodes.filter(section_no=no).first()
        if 0 < no <= MAX_SECTION_NO
        else None
    )
    if section is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Bölüm bulunamadı.")
    cached = _not_modified(request, response, edition)
    if cached:
        return cached
    return {
        "edition": edition.year,
        "no": section.section_no,
        "name": section.name,
        "children": children_of(section),
    }


@router.get(
    "nodes/{code}/",
    response={
        HTTPStatus.OK: NodeDetail,
        HTTPStatus.NOT_FOUND: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="get_node",
    # Leaves "rates" out of every response that does not set it.
    exclude_unset=True,
)
def get_node(request: HttpRequest, response: HttpResponse, code: str):
    edition = _current_edition()
    node = edition.nodes.filter(code=code).first() if code.isdigit() else None
    if node is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Kod bulunamadı.")
    cached = _not_modified(request, response, edition)
    if cached:
        return cached
    body = {
        "edition": edition.year,
        "code": node.code,
        "level": node.level,
        "name": node.name,
        "is_leaf": node.leaf,
        "ancestors": ancestors_of(node),
        "children": children_of(node),
    }
    if node.level == Level.GTIP:
        body["rates"] = rates_of(node)
    return body


@router.get(
    "meta/",
    response={HTTPStatus.OK: Meta, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="get_meta",
)
def get_meta(request: HttpRequest, response: HttpResponse):
    edition = _current_edition()
    body = {
        "edition": edition.year,
        "disclaimer": settings.DISCLAIMER,
        "kdv_rates": settings.KDV_RATES,
        "default_kdv_rate": settings.DEFAULT_KDV_RATE,
    }
    # The configured values can change with a deploy, without a new publish.
    digest = hashlib.sha256(repr(body).encode()).hexdigest()[:12]
    cached = _not_modified(request, response, edition, variant=f"-{digest}")
    return cached or body
