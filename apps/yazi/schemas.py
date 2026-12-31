import re

# ninja reads these annotations at runtime.
from datetime import date  # noqa: TC003
from datetime import datetime  # noqa: TC003
from enum import IntEnum
from typing import Annotated
from typing import Literal

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from ninja import Schema
from pydantic import AfterValidator
from pydantic import Field
from pydantic import StringConstraints

from apps.dosya.files import IMAGE_NAME_PATTERN

MAX_CODES = 100
MAX_PAGE = 100_000
MAX_QUERY = 200
_WEB_URL = URLValidator(schemes=["http", "https"])
_MEDIA_PATH = re.compile(rf"/media/{IMAGE_NAME_PATTERN}")


def _no_nul(value: str) -> str:
    """PostgreSQL text cannot hold it."""
    return value.replace("\x00", "")


def _web_url(value: str) -> str:
    if not value:
        return value
    try:
        _WEB_URL(value)
    except ValidationError:
        message = "http:// ya da https:// ile başlayan bir adres girin."
        raise ValueError(message) from None
    return value


def _image_url(value: str) -> str:
    """An uploaded picture. The page's CSP only loads images from this site."""
    if not value or _MEDIA_PATH.fullmatch(value):
        return value
    message = "Yüklenmiş bir görselin /media/ adresini girin."
    raise ValueError(message)


def _text(max_length: int, *, min_length: int = 0, strip: bool = True):
    return Annotated[
        str,
        StringConstraints(
            strip_whitespace=strip,
            min_length=min_length,
            max_length=max_length,
        ),
        AfterValidator(_no_nul),
    ]


Title = _text(200, min_length=1)


class YaziCreateIn(Schema):
    title: Title


class PageSize(IntEnum):
    """An enum: a Literal of numbers would refuse the query string's text."""

    TEN = 10
    TWENTY = 20
    FIFTY = 50


class YaziListIn(Schema):
    """Which page of the panel's list, what is on it, and in which order."""

    page: int = Field(1, ge=1, le=MAX_PAGE)
    page_size: PageSize = PageSize.TWENTY
    source: Literal["gazette", "own"] | None = None
    status: Literal["published", "unpublished", "changed"] | None = None
    q: str = Field("", max_length=MAX_QUERY)
    sort: Literal[
        "saved_at",
        "title",
        "gazette_date",
        "published_at",
        "updated_at",
    ] = "saved_at"
    order: Literal["asc", "desc"] = "desc"


class YaziIn(Schema):
    """The whole working copy."""

    title: Title
    summary: _text(500) = ""
    body: _text(200_000, strip=False) = ""
    cover_image: Annotated[_text(500), AfterValidator(_image_url)] = ""
    source_url: Annotated[_text(1000), AfterValidator(_web_url)] = ""
    codes: Annotated[list[_text(20)], Field(max_length=MAX_CODES)] = []
    # Left out to keep it following the title. Only before the first publication.
    slug: _text(200) | None = None


class LinkedCode(Schema):
    code: str
    # Null if the current Cetvel Sürümü does not have the Kod.
    name: str | None


class YaziSummary(Schema):
    id: int
    title: str
    slug: str
    published: bool
    # Saved changes that the public does not see yet.
    has_changes: bool
    published_at: datetime | None
    updated_at: datetime | None
    saved_at: datetime
    # Set for a suggestion fetched from the Resmî Gazete.
    gazette_date: date | None


class YaziOut(YaziSummary):
    summary: str
    body: str
    cover_image: str
    source_url: str
    codes: list[LinkedCode]


class YaziPage(Schema):
    count: int
    page: int
    page_size: int
    results: list[YaziSummary]


class PublicYaziSummary(Schema):
    """What the list shows of a published Yazı."""

    slug: str
    title: str
    summary: str
    cover_image: str
    published_at: datetime
    updated_at: datetime | None


class PublicYaziOut(PublicYaziSummary):
    # Markdown.
    body: str
    source_url: str
    codes: list[LinkedCode]


class PublicYaziPage(Schema):
    count: int
    page: int
    page_size: int
    results: list[PublicYaziSummary]


class PublicYaziList(Schema):
    results: list[PublicYaziSummary]
