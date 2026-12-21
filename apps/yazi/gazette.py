"""Suggestions from the Resmî Gazete's daily index (tariff-infra#103).

Only a title, a date and a link are taken; the Yönetici writes the body.
"""

from __future__ import annotations

import re
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from dataclasses import field
from datetime import date
from datetime import timedelta
from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.parse import urljoin
from urllib.parse import urlsplit

from django.db import IntegrityError
from django.db import transaction

from .models import GazetteLink
from .models import Yazi
from .slugs import free_slug

if TYPE_CHECKING:
    from collections.abc import Callable

BASE = "https://www.resmigazete.gov.tr"
HOST = "www.resmigazete.gov.tr"
KEYWORDS = (
    "gümrük",
    "ithalat",
    "ilave gümrük vergisi",
    "tarife",
    "damping",
    "korunma önlemi",
    "korunma önlemleri",
)
# Fewer is polite; a missed run is made up for by the days before.
DEFAULT_DAYS = 3
MAX_DAYS = 14
# Most days have no more than a few mükerrer issues.
MAX_DUPLICATES = 5
DELAY_SECONDS = 3.0
TIMEOUT_SECONDS = 20
USER_AGENT = "tariff-gazette-reader/1.0 (once a day, index pages only)"
TITLE_MAX = 200

# 20240501-4.htm, 20240501M1-2.pdf
_ENTRY = re.compile(r"(\d{8})(M\d+)?-\d+\.(?:htm|pdf)", re.IGNORECASE)
_SPACE = re.compile(r"\s+")
_LEADING_NOISE = re.compile(r"^[^\w]+", re.UNICODE)


class UnrecognisedPageError(Exception):
    """The page does not look like an index we know."""


def fold(text: str) -> str:
    """Lower case the Turkish way, then treat ı and i alike.

    İ→i and I→ı first, so that "İTHALAT" and "ITHALAT" both end as "ithalat".
    """
    text = unicodedata.normalize("NFC", text)
    text = text.replace("İ", "i").replace("I", "ı").lower()
    # A decomposed İ left a combining dot behind.
    text = text.replace("\u0307", "").replace("ı", "i")
    return _SPACE.sub(" ", text).strip()


_FOLDED_KEYWORDS = tuple(fold(k) for k in KEYWORDS)


def matches(title: str) -> bool:
    folded = fold(title)
    return any(keyword in folded for keyword in _FOLDED_KEYWORDS)


@dataclass(frozen=True)
class Entry:
    title: str
    url: str
    day: date


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._finish()
            self._href = dict(attrs).get("href") or ""

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a":
            self._finish()

    def _finish(self):
        if self._href is not None:
            self.links.append((self._href, "".join(self._text)))
        self._href = None
        self._text = []

    def close(self):
        super().close()
        self._finish()


def decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1254", errors="replace")


def clean_title(text: str) -> str:
    text = _SPACE.sub(" ", text.replace("\xa0", " ")).strip()
    # The icon before a title, a leading dash.
    return _LEADING_NOISE.sub("", text).strip()[:TITLE_MAX].strip()


def parse_index(html: str, page_url: str, day: date) -> list[Entry]:
    """The entries of one issue's index.

    Raises UnrecognisedPageError if there is not one entry of that issue.
    """
    parser = _Links()
    parser.feed(html)
    parser.close()
    stamp = day.strftime("%Y%m%d")
    entries: dict[str, Entry] = {}
    for href, text in parser.links:
        url = urljoin(page_url, href.strip()).split("#")[0]
        parts = urlsplit(url)
        match = _ENTRY.fullmatch(parts.path.rsplit("/", 1)[-1])
        if parts.hostname != HOST or match is None or match.group(1) != stamp:
            continue
        title = clean_title(text)
        # A link around an image has no title; the same entry may link twice.
        if title and url not in entries:
            entries[url] = Entry(title=title, url=url, day=day)
    if not entries:
        msg = f"{page_url}: no index entries of {stamp} found; the page changed?"
        raise UnrecognisedPageError(msg)
    return list(entries.values())


def index_url(day: date, duplicate: int = 0) -> str:
    suffix = f"M{duplicate}" if duplicate else ""
    return f"{BASE}/eskiler/{day:%Y/%m}/{day:%Y%m%d}{suffix}.htm"


def http_fetch(url: str) -> bytes | None:
    """None for a page that does not exist."""
    if urlsplit(url).hostname != HOST:
        msg = "only the Resmî Gazete is fetched"
        raise ValueError(msg)
    request = urllib.request.Request(  # noqa: S310
        url,
        headers={"User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return response.read(5_000_000)
    except urllib.error.HTTPError as error:
        if error.code == 404:  # noqa: PLR2004
            return None
        raise


@dataclass
class Result:
    pages: int = 0
    candidates: int = 0
    created: int = 0
    # Pages that were there but not recognised.
    broken: list[str] = field(default_factory=list)


def _issues(day: date, fetch, pause) -> list[tuple[str, bytes]]:
    """The day's pages: the issue, then the mükerrer ones until one is missing."""
    pages = []
    for duplicate in range(MAX_DUPLICATES + 1):
        url = index_url(day, duplicate)
        pause()
        raw = fetch(url)
        if raw is None:
            break
        pages.append((url, raw))
    return pages


def open_suggestion(entry: Entry) -> bool:
    """False if the link has been seen: a deleted suggestion stays deleted."""
    try:
        with transaction.atomic():
            _, new = GazetteLink.objects.get_or_create(url=entry.url)
            if not new:
                return False
            if Yazi.objects.filter(source_url=entry.url).exists():
                return False
            Yazi.objects.create(
                title=entry.title,
                slug=free_slug(entry.title),
                source_url=entry.url,
                gazette_date=entry.day,
            )
    except IntegrityError:
        return False
    return True


def fetch_drafts(
    today: date,
    days: int = DEFAULT_DAYS,
    fetch: Callable[[str], bytes | None] = http_fetch,
    delay: float = DELAY_SECONDS,
) -> Result:
    """Open a suggestion for each new matching entry of the last days.

    A page that is not recognised is noted in Result.broken; the others go on.
    """
    result = Result()
    first = True

    def pause():
        nonlocal first
        if not first and delay:
            time.sleep(delay)
        first = False

    for back in range(days - 1, -1, -1):
        day = today - timedelta(days=back)
        pages = _issues(day, fetch, pause)
        for url, raw in pages:
            result.pages += 1
            try:
                entries = parse_index(decode(raw), url, day)
            except UnrecognisedPageError as error:
                result.broken.append(str(error))
                continue
            for entry in entries:
                if matches(entry.title):
                    result.candidates += 1
                    result.created += open_suggestion(entry)
    return result
