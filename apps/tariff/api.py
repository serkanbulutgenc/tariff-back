import hashlib
from http import HTTPStatus

from django.conf import settings
from django.http import HttpRequest
from django.http import HttpResponse
from django.utils.cache import get_conditional_response
from ninja import Query
from ninja import Router

from config.errors import ApiError

from . import atiflar
from .calculator import calculate
from .calculator import offered_rate
from .calculator import parse_cif
from .calculator import parse_igv_rate
from .calculator import parse_kdv_rate
from .calculator import reject
from .models import Country
from .models import Edition
from .models import Level
from .queries import ancestors_of
from .queries import children_of
from .queries import decimal_text
from .queries import rates_of
from .schemas import AtifList
from .schemas import Calculation
from .schemas import CalculationIn
from .schemas import CountryList
from .schemas import ErrorOut
from .schemas import Meta
from .schemas import NodeDetail
from .schemas import NodeIndex
from .schemas import SectionDetail
from .schemas import SectionList

CACHE_CONTROL = "public, max-age=300"
# Bounds the lookup: larger integers overflow the database column.
MAX_SECTION_NO = 99
# Mentions resolved by one request; the front end asks in chunks of this size.
MAX_ATIF_CODES = 100
# Comma-joined: that many Kods of 12 digits, or all the Bölüm numbers.
ATIF_CODES = rf"^(\d{{1,12}}(,\d{{1,12}}){{0,{MAX_ATIF_CODES - 1}}})?$"
ATIF_SECTIONS = r"^(\d{1,2}(,\d{1,2}){0,20})?$"
# The largest page of the node index: one sitemap file of the front end.
INDEX_PAGE_SIZE = 5000
# Far more pages than there are nodes; keeps the offset within the database's range.
MAX_INDEX_PAGE = 100_000

router = Router()


def current_edition() -> Edition:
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
    # The revision, so that an edit or import of the item fields changes it.
    published = edition.published_at.timestamp()
    etag = f'"{edition.year}-{published}-{edition.items_revision}{variant}"'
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
    edition = current_edition()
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
    edition = current_edition()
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
        "description": section.description_detail or None,
        "children": children_of(section),
    }


@router.get(
    "atiflar/",
    response={HTTPStatus.OK: AtifList, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="resolve_atiflar",
)
def resolve_atiflar(
    request: HttpRequest,
    response: HttpResponse,
    codes: str = Query("", pattern=ATIF_CODES),
    sections: str = Query("", pattern=ATIF_SECTIONS),
):
    """Where the mentions of a text lead in the Geçerli Sürüm."""
    edition = current_edition()
    cached = _not_modified(request, response, edition)
    if cached:
        return cached
    asked = list(dict.fromkeys(filter(None, codes.split(","))))
    numbers = sorted({int(no) for no in filter(None, sections.split(","))})
    targets = atiflar.resolve_codes(edition, asked)
    names = atiflar.resolve_sections(edition, numbers)
    return {
        "edition": edition.year,
        "codes": [
            {"asked": code, **targets[code]._asdict()}
            for code in asked
            if code in targets
        ],
        "sections": [{"no": no, "name": names[no]} for no in numbers if no in names],
    }


# Declared before "nodes/{code}/", which would otherwise capture "index".
@router.get(
    "nodes/index/",
    response={HTTPStatus.OK: NodeIndex, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="list_node_index",
)
def list_node_index(
    request: HttpRequest,
    response: HttpResponse,
    page: int = Query(1, ge=1, le=MAX_INDEX_PAGE),
    page_size: int = Query(INDEX_PAGE_SIZE, ge=1, le=INDEX_PAGE_SIZE),
):
    """Every coded node, in code order. A page past the end is empty."""
    edition = current_edition()
    cached = _not_modified(request, response, edition)
    if cached:
        return cached
    codes = edition.nodes.exclude(code="").order_by("code")
    codes = codes.values_list("code", flat=True)
    start = (page - 1) * page_size
    return {
        "edition": edition.year,
        "count": codes.count(),
        "page": page,
        "page_size": page_size,
        "results": [{"code": code} for code in codes[start : start + page_size]],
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
    edition = current_edition()
    node = edition.nodes.filter(code=code).first() if code.isdigit() else None
    if node is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Kod bulunamadı.")
    # The body gained the Ülke fields with a deploy: older tags must not match.
    cached = _not_modified(request, response, edition, variant="-members")
    if cached:
        return cached
    body = {
        "edition": edition.year,
        "code": node.code,
        "level": node.level,
        "name": node.name,
        "description": node.description_detail or None,
        "is_leaf": node.leaf,
        "ancestors": ancestors_of(node),
        "children": children_of(node),
    }
    if node.level == Level.GTIP:
        body["rates"] = rates_of(node)
        body["has_membership"] = edition.memberships.exists()
        body["unit"] = node.unit or None
        body["legal_limit"] = decimal_text(node.legal_limit)
    return body


@router.get(
    "countries/",
    response={HTTPStatus.OK: CountryList, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="list_countries",
)
def list_countries(request: HttpRequest, response: HttpResponse):
    """Every Ülke. Which Menşe Grubu holds it is on the GTİP."""
    edition = current_edition()
    countries = list(Country.objects.order_by("code").values("code", "name"))
    # The list changes with a deploy, without a new publish.
    digest = hashlib.sha256(repr(countries).encode()).hexdigest()[:12]
    cached = _not_modified(request, response, edition, variant=f"-{digest}")
    return cached or {"edition": edition.year, "countries": countries}


@router.get(
    "meta/",
    response={HTTPStatus.OK: Meta, HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut},
    operation_id="get_meta",
)
def get_meta(request: HttpRequest, response: HttpResponse):
    edition = current_edition()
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


@router.post(
    "calculate/",
    response={
        HTTPStatus.OK: Calculation,
        HTTPStatus.NOT_FOUND: ErrorOut,
        HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
        HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
    },
    operation_id="calculate_taxes",
)
def calculate_taxes(request: HttpRequest, payload: CalculationIn):
    edition = current_edition()
    cif = parse_cif(payload.cif)
    kdv_rate = parse_kdv_rate(payload.kdv_rate)
    igv_rate = parse_igv_rate(payload.igv_rate)
    code = payload.code
    node = edition.nodes.filter(code=code).first() if code.isdigit() else None
    if node is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "node_not_found", "Kod bulunamadı.")
    if node.level != Level.GTIP:
        message = "Hesap yalnızca GTİP düzeyinde yapılır."
        reject("code", message)
    rate = offered_rate(node, payload.group)
    lines, warnings = (
        calculate(rate, cif, kdv_rate, igv_rate) if rate.calculable else ([], [])
    )
    return {
        "edition": edition.year,
        "disclaimer": settings.DISCLAIMER,
        "calculable": rate.calculable,
        "raw": None if rate.calculable else rate.raw,
        "lines": lines,
        "warnings": warnings,
    }
