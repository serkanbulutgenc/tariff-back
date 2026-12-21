"""Yazılar for everyone. Only the published copy is read: not the working copy,
and not a Yazı that is not published. apps.yazi.middleware answers 404 for all of
it while YAZI_ENABLED is off.
"""

from http import HTTPStatus

from django.http import HttpRequest  # noqa: TC002 (ninja reads annotations)
from ninja import Path
from ninja import Query
from ninja import Router

from apps.tariff.models import Node
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .models import PublishedYazi
from .schemas import PublicYaziList
from .schemas import PublicYaziOut
from .schemas import PublicYaziPage

PAGE_SIZE = 20
# One sitemap file of the front end.
MAX_PAGE_SIZE = 5000
MAX_PAGE = 100_000
# What a Kod page lists.
MAX_FOR_CODE = 20

router = Router(auth=None, tags=["yazilar"])

NOT_FOUND = {HTTPStatus.NOT_FOUND: ErrorOut}


def _published():
    """Newest publication first."""
    return PublishedYazi.objects.select_related("yazi").order_by(
        "-yazi__published_at",
        "-yazi_id",
    )


def _summary(published: PublishedYazi) -> dict:
    yazi = published.yazi
    return {
        "slug": yazi.slug,
        "title": published.title,
        "summary": published.summary,
        "cover_image": published.cover_image,
        "published_at": yazi.published_at,
        "updated_at": yazi.updated_at,
    }


@router.get("", response={HTTPStatus.OK: PublicYaziPage}, operation_id="list_public")
def list_public(
    request: HttpRequest,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    page_size: int = Query(PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
):
    """Newest first. A page past the end is empty."""
    start = (page - 1) * page_size
    rows = _published()
    return {
        "count": rows.count(),
        "page": page,
        "page_size": page_size,
        "results": [_summary(p) for p in rows[start : start + page_size]],
    }


@router.get(
    "kod/{code}/",
    response={HTTPStatus.OK: PublicYaziList},
    operation_id="list_public_for_code",
)
def list_public_for_code(request: HttpRequest, code: str = Path(..., max_length=12)):
    """Linked to the Kod, or to a Kod above it: a Pozisyon's is on every item below."""
    codes = [code]
    node = Node.objects.filter(edition__is_current=True, code=code).first()
    if node is not None and code.isdigit():
        above = Node.objects.get_ancestors(node).exclude(code="")
        codes += list(above.values_list("code", flat=True))
    rows = _published().filter(codes__overlap=codes)[:MAX_FOR_CODE]
    return {"results": [_summary(p) for p in rows]}


@router.get(
    "{slug}/",
    response={HTTPStatus.OK: PublicYaziOut, **NOT_FOUND},
    operation_id="get_public",
)
def get_public(request: HttpRequest, slug: str = Path(..., max_length=220)):
    published = _published().filter(yazi__slug=slug).first()
    if published is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "yazi_not_found", "Yazı bulunamadı.")
    names = dict(
        Node.objects.filter(
            edition__is_current=True,
            code__in=published.codes,
        ).values_list("code", "name"),
    )
    return {
        **_summary(published),
        "body": published.body,
        "source_url": published.source_url,
        "codes": [{"code": c, "name": names.get(c)} for c in published.codes],
    }
