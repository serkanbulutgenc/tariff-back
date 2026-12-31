"""Yazılar in the panel. apps.yonetim.middleware decides who reaches these."""

from http import HTTPStatus

from django.db import IntegrityError
from django.db import transaction
from django.db.models import F
from django.db.models import Func
from django.db.models import Q
from django.db.models import QuerySet
from django.db.models import Value
from django.db.models.functions import Collate
from django.db.models.functions import Lower
from django.http import HttpRequest
from django.utils import timezone
from ninja import Path
from ninja import Query
from ninja import Router
from ninja import Status

from apps.me.auth import XSessionToken
from apps.tariff.api import current_edition
from apps.tariff.models import Edition
from apps.tariff.models import Node
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .models import CONTENT_FIELDS
from .models import PublishedYazi
from .models import Yazi
from .schemas import YaziCreateIn
from .schemas import YaziIn
from .schemas import YaziListIn
from .schemas import YaziOut
from .schemas import YaziPage
from .slugs import ascii_slug
from .slugs import follows
from .slugs import free_slug
from .slugs import is_taken

PAGE_SIZE = 20
# The title search takes İ, I and ı for i, on both sides. Turkish capitals are
# listed too: what lower() does to them depends on the database's collation.
FOLD_FROM = "İIıÇĞÖŞÜ"
FOLD_TO = "iiiçğöşü"
# Larger integers overflow the database column.
MAX_ID = 2**62

router = Router(auth=XSessionToken(), tags=["yonetim"])

YaziId = Path(..., ge=1, le=MAX_ID)
NOT_FOUND = {HTTPStatus.NOT_FOUND: ErrorOut}
WRITE_ERRORS = {
    **NOT_FOUND,
    HTTPStatus.CONFLICT: ErrorOut,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    HTTPStatus.SERVICE_UNAVAILABLE: ErrorOut,
}


def _find(yazi_id: int, *, lock: bool = False) -> Yazi:
    # Locked without the join: PostgreSQL cannot lock its nullable side.
    rows = Yazi.objects.select_for_update() if lock else Yazi.objects.all()
    yazi = rows.filter(pk=yazi_id).first()
    if yazi is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "yazi_not_found", "Yazı bulunamadı.")
    return yazi


def _published(yazi: Yazi) -> PublishedYazi | None:
    return PublishedYazi.objects.filter(yazi=yazi).first()


def _differs(yazi: Yazi, published: PublishedYazi) -> bool:
    return any(getattr(yazi, f) != getattr(published, f) for f in CONTENT_FIELDS)


def _summary(yazi: Yazi, published: PublishedYazi | None) -> dict:
    return {
        "id": yazi.pk,
        "title": yazi.title,
        "slug": yazi.slug,
        "published": published is not None,
        "has_changes": published is not None and _differs(yazi, published),
        "published_at": yazi.published_at,
        "updated_at": yazi.updated_at,
        "saved_at": yazi.saved_at,
        "gazette_date": yazi.gazette_date,
    }


def _names(codes: list[str]) -> dict[str, str]:
    """The current edition's names; none while there is no edition."""
    if not codes:
        return {}
    nodes = Node.objects.filter(edition__is_current=True, code__in=codes)
    return dict(nodes.values_list("code", "name"))


def _detail(yazi: Yazi, published: PublishedYazi | None) -> dict:
    names = _names(yazi.codes)
    return {
        **_summary(yazi, published),
        "summary": yazi.summary,
        "body": yazi.body,
        "cover_image": yazi.cover_image,
        "source_url": yazi.source_url,
        "codes": [{"code": code, "name": names.get(code)} for code in yazi.codes],
    }


def _codes(given: list[str], kept: list[str]) -> list[str]:
    """Digits, once each. A Kod that is new to the Yazı must exist now."""
    codes = list(dict.fromkeys(c.replace(".", "").replace(" ", "") for c in given))
    codes = [code for code in codes if code]
    new = [code for code in codes if code not in kept]
    if not new:
        return codes
    edition: Edition = current_edition()
    found = set(edition.nodes.filter(code__in=new).values_list("code", flat=True))
    if unknown := [code for code in new if code not in found]:
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "unknown_code",
            f"Kod bulunamadı: {', '.join(unknown)}",
        )
    return codes


def _slug(yazi: Yazi, wanted: str | None, title: str) -> str:
    """Call before the new title is set."""
    if yazi.published_at is not None:
        if wanted is not None and wanted != yazi.slug:
            raise ApiError(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                "slug_locked",
                "Yayınlanmış bir Yazı'nın adresi değiştirilemez.",
            )
        return yazi.slug
    if wanted is not None and wanted != yazi.slug:
        slug = ascii_slug(wanted)
        # Emptied: back to the title's.
        if not slug:
            return free_slug(title, yazi.pk)
        if is_taken(slug, yazi.pk):
            raise _slug_taken()
        return slug
    if title != yazi.title and follows(yazi.slug, yazi.title):
        return free_slug(title, yazi.pk)
    return yazi.slug


def _slug_taken() -> ApiError:
    return ApiError(
        HTTPStatus.CONFLICT,
        "slug_taken",
        "Bu adres başka bir Yazı'da kullanılıyor.",
    )


def _save(yazi: Yazi, payload: YaziIn) -> None:
    slug = _slug(yazi, payload.slug, payload.title)
    codes = _codes(payload.codes, yazi.codes)
    for name in CONTENT_FIELDS:
        setattr(yazi, name, getattr(payload, name))
    yazi.codes = codes
    yazi.slug = slug
    _write(yazi)


def _write(yazi: Yazi) -> None:
    try:
        # A savepoint: two requests can pick the same slug at once.
        with transaction.atomic():
            yazi.save()
    except IntegrityError:
        raise _slug_taken() from None


def _changed() -> Q:
    """What _differs says, as a filter on published Yazılar."""
    same = Q()
    for name in CONTENT_FIELDS:
        same &= Q(**{name: F(f"published__{name}")})
    return Q(published__isnull=False) & ~same


def _titled(yazilar: QuerySet[Yazi], text: str) -> QuerySet[Yazi]:
    folded = Lower(
        Func(F("title"), Value(FOLD_FROM), Value(FOLD_TO), function="TRANSLATE"),
    )
    wanted = text.translate(str.maketrans(FOLD_FROM, FOLD_TO)).lower()
    return yazilar.alias(folded=folded).filter(folded__contains=wanted)


@router.get("", response={HTTPStatus.OK: YaziPage}, operation_id="list_yazilar")
def list_yazilar(request: HttpRequest, asked: Query[YaziListIn]):
    """Last saved first unless sorted otherwise. A page past the end is empty.

    source=gazette: only the suggestions fetched from the Resmî Gazete;
    source=own: all the others.
    status=published includes those with changes; status=changed is only those.
    q: part of the title, ignoring case. Yazılar without the sorted date are last.
    """
    start = (asked.page - 1) * asked.page_size
    yazilar = Yazi.objects.all()
    if asked.source == "gazette":
        yazilar = yazilar.filter(gazette_date__isnull=False)
    elif asked.source == "own":
        yazilar = yazilar.filter(gazette_date__isnull=True)
    if asked.status == "published":
        yazilar = yazilar.filter(published__isnull=False)
    elif asked.status == "unpublished":
        yazilar = yazilar.filter(published__isnull=True)
    elif asked.status == "changed":
        yazilar = yazilar.filter(_changed())
    if text := asked.q.replace("\x00", "").strip():
        yazilar = _titled(yazilar, text)
    key = Collate(F("title"), "tr-x-icu") if asked.sort == "title" else F(asked.sort)
    ordered = (
        key.asc(nulls_last=True) if asked.order == "asc" else key.desc(nulls_last=True)
    )
    rows = yazilar.select_related("published").order_by(ordered, "-id")
    return {
        "count": yazilar.count(),
        "page": asked.page,
        "page_size": asked.page_size,
        "results": [
            _summary(y, getattr(y, "published", None))
            for y in rows[start : start + asked.page_size]
        ],
    }


@router.post(
    "",
    response={HTTPStatus.CREATED: YaziOut, **WRITE_ERRORS},
    operation_id="create_yazi",
)
def create_yazi(request: HttpRequest, payload: YaziCreateIn):
    yazi = Yazi(title=payload.title, slug=free_slug(payload.title))
    _write(yazi)
    return Status(HTTPStatus.CREATED, _detail(yazi, None))


@router.get(
    "{yazi_id}/",
    response={HTTPStatus.OK: YaziOut, **NOT_FOUND},
    operation_id="get_yazi",
)
def get_yazi(request: HttpRequest, yazi_id: int = YaziId):
    yazi = _find(yazi_id)
    return _detail(yazi, _published(yazi))


@router.put(
    "{yazi_id}/",
    response={HTTPStatus.OK: YaziOut, **WRITE_ERRORS},
    operation_id="save_yazi",
)
def save_yazi(request: HttpRequest, payload: YaziIn, yazi_id: int = YaziId):
    """Autosave: the public sees nothing of it until the Yazı is published."""
    yazi = _find(yazi_id, lock=True)
    _save(yazi, payload)
    return _detail(yazi, _published(yazi))


@router.post(
    "{yazi_id}/publish/",
    response={HTTPStatus.OK: YaziOut, **WRITE_ERRORS},
    operation_id="publish_yazi",
)
def publish_yazi(request: HttpRequest, payload: YaziIn, yazi_id: int = YaziId):
    """Save, then show it to the public: the first time, or as an update."""
    yazi = _find(yazi_id, lock=True)
    _save(yazi, payload)
    published = _published(yazi)
    if published is None or _differs(yazi, published):
        now = timezone.now()
        if yazi.published_at is None:
            yazi.published_at = now
        else:
            yazi.updated_at = now
        _write(yazi)
        copy = {name: getattr(yazi, name) for name in CONTENT_FIELDS}
        published, _ = PublishedYazi.objects.update_or_create(
            yazi=yazi,
            defaults=copy,
        )
    return _detail(yazi, published)


@router.post(
    "{yazi_id}/unpublish/",
    response={HTTPStatus.OK: YaziOut, **NOT_FOUND},
    operation_id="unpublish_yazi",
)
def unpublish_yazi(request: HttpRequest, yazi_id: int = YaziId):
    """Idempotent. The working copy and the slug stay."""
    yazi = _find(yazi_id, lock=True)
    PublishedYazi.objects.filter(yazi=yazi).delete()
    return _detail(yazi, None)


@router.delete(
    "{yazi_id}/",
    response={HTTPStatus.NO_CONTENT: None, **NOT_FOUND},
    operation_id="delete_yazi",
)
def delete_yazi(request: HttpRequest, yazi_id: int = YaziId):
    _find(yazi_id, lock=True).delete()
    return Status(HTTPStatus.NO_CONTENT, None)
