"""Reading GTB's public BTB pages (tariff-infra#140).

The site is ASP.NET WebForms. The list (/BTBBasvuru/Btbler) is a grid whose
paging and "detail" links are UpdatePanel postbacks: every request carries the
hidden fields (__VIEWSTATE, __EVENTVALIDATION, ...) of the previous response,
and every answer but the first is a pipe-delimited "delta" instead of a page.

Nothing here touches a database. The one place that reaches the network is
http_fetch; everything else takes a `fetch` function, so tests use saved pages.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from datetime import datetime
from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.robotparser import RobotFileParser

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

HOST = "uygulama.gtb.gov.tr"
BASE = f"https://{HOST}"
LIST_URL = f"{BASE}/BTBBasvuru/Btbler"
ROBOTS_URL = f"{BASE}/robots.txt"

DELAY_SECONDS = 3.0
RETRY_PAUSE_SECONDS = 5.0
TIMEOUT_SECONDS = 20
# Our own name: the one robots.txt is asked about.
BOT_NAME = "tariff-btb-reader"
# The "Mozilla/5.0 (compatible; ...)" shape is how a bot names itself and is still
# a browser to ASP.NET. Without it GTB's UpdatePanel refuses the page-2 postback
# ("ScriptManager.SupportsPartialRendering ... false": the capabilities come from
# the User-Agent). Seen on the real site, not in the saved pages.
USER_AGENT = (
    f"Mozilla/5.0 (compatible; {BOT_NAME}/1.0; once a day, public BTB list only)"
)
MAX_BYTES = 5_000_000
# What the list shows per page; a full page with no pager is not believed.
PAGE_SIZE = 20
# A guard against a pager that never ends.
MAX_PAGES = 5000

PANEL_ID = "ctl00_ContentPlaceHolder1_up"
PANEL_NAME = "ctl00$ContentPlaceHolder1$up"
SCRIPT_MANAGER = "ctl00$ContentPlaceHolder1$sm"
GRID = "ctl00$ContentPlaceHolder1$GridView1"
# The "Liste Görünümü" radio the page is posted with.
VIEW_FIELD = "ctl00$ContentPlaceHolder1$RadioButtonList2"
VIEW_VALUE = "0"

DATE_FORMAT = "%d/%m/%Y"

_SPACE = re.compile(r"\s+")
_POSTBACK = re.compile(r"__doPostBack\('([^']*)','([^']*)'\)")
_PAGE_ARGUMENT = re.compile(r"Page\$(\d+)")
_GTIP_SEPARATORS = re.compile(r"[,;/|\s]+")
_DIGITS = re.compile(r"\d+")


class UnrecognisedPageError(Exception):
    """The response does not look like a page we know."""


class RobotsDisallowedError(Exception):
    """The site's robots.txt asks us to stay away."""


def fold(text: str) -> str:
    """Lower case the Turkish way, ı and i alike, the whitespace squeezed."""
    text = text.replace("İ", "i").replace("I", "ı").lower()
    text = text.replace("\u0307", "").replace("ı", "i")
    return _SPACE.sub(" ", text).strip()


COLUMNS = tuple(
    fold(c) for c in ("DETAY", "GTIP", "EŞYANIN TANIMI", "GEÇERLİLİK BAŞLAMA TARİHİ")
)


# ---- Parsing ---------------------------------------------------------------


@dataclass(frozen=True)
class Delta:
    """A Microsoft AJAX partial response."""

    panel: str
    hidden: dict[str, str]


def _sections(text: str) -> Iterator[tuple[str, str, str]]:
    """The (type, id, content) of each section of a partial response."""
    units = text.encode("utf-16-le")
    total = len(units) // 2
    pipe = "|".encode("utf-16-le")
    position = 0

    def header_word() -> str:
        nonlocal position
        # Header words are short; the content is cut by its length alone.
        window = units[position * 2 : min(total, position + 64) * 2]
        word, found, _ = window.decode("utf-16-le", errors="ignore").partition("|")
        if not found:
            msg = "a section of the response is cut short"
            raise UnrecognisedPageError(msg)
        position += len(word) + 1
        return word

    while position < total:
        if (
            not units[position * 2 : position * 2 + 128]
            .decode(
                "utf-16-le",
                errors="ignore",
            )
            .strip()
        ):
            break  # a line break after the last section
        length = header_word()
        kind = header_word()
        name = header_word()
        if not length.isdigit():
            msg = "the response is not a partial response"
            raise UnrecognisedPageError(msg)
        end = position + int(length)
        if end >= total or units[end * 2 : end * 2 + 2] != pipe:
            msg = f"a {kind} section of the response is cut short"
            raise UnrecognisedPageError(msg)
        yield kind, name, units[position * 2 : end * 2].decode("utf-16-le")
        position = end + 1


def parse_delta(text: str) -> Delta:
    """Sections are `length|type|id|content|`, the length in UTF-16 units."""
    panel: str | None = None
    hidden: dict[str, str] = {}
    for kind, name, content in _sections(text):
        if kind == "updatePanel" and name == PANEL_ID:
            panel = content
        elif kind == "hiddenField":
            hidden[name] = content
        elif kind in {"error", "pageRedirect"}:
            msg = f"the server answered with {kind} {name}"
            raise UnrecognisedPageError(msg)
    if panel is None:
        msg = "the response has no list panel"
        raise UnrecognisedPageError(msg)
    return Delta(panel=panel, hidden=hidden)


class _Hidden(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag != "input":
            return
        attributes = dict(attrs)
        name = attributes.get("name")
        if (attributes.get("type") or "").lower() == "hidden" and name:
            self.fields[name] = attributes.get("value") or ""


def parse_hidden(html: str) -> dict[str, str]:
    """The hidden form fields of a full page."""
    parser = _Hidden()
    parser.feed(html)
    parser.close()
    return parser.fields


def parse_date(text: str) -> date:
    try:
        return datetime.strptime(text.strip(), DATE_FORMAT).date()  # noqa: DTZ007
    except ValueError:
        msg = f"not a GG/AA/YYYY date: {text.strip()[:20]!r}"
        raise UnrecognisedPageError(msg) from None


def split_gtips(text: str) -> tuple[str, ...]:
    """The codes of a GTİP cell: digit strings split at commas and spaces.

    Only a single 12-digit code has been seen. Anything else is still returned
    (dots inside a code are dropped) and noted in the log.
    """
    codes = []
    for chunk in _GTIP_SEPARATORS.split(text.strip()):
        digits = chunk.replace(".", "")
        if digits.isdigit():
            codes.append(digits)
        elif chunk:
            codes.extend(_DIGITS.findall(chunk))
    if len(codes) != 1 or len(codes[0]) != 12:  # noqa: PLR2004
        logger.warning("GTİP in an unexpected format: %r", text.strip()[:60])
    return tuple(codes)


@dataclass(frozen=True)
class Row:
    """One line of the list. The description is cut off by the site."""

    btb_no: str
    gtips: tuple[str, ...]
    description: str
    valid_from: date
    # The postback target, ctl00$...$GridView1$ctlNN$btn.
    target: str


@dataclass(frozen=True)
class Pager:
    current: int
    # The lowest page the pager links to above the current one: the next number
    # or the "..." that leads to the next group. None on the last page.
    next_page: int | None


@dataclass(frozen=True)
class ListPage:
    rows: list[Row]
    pager: Pager | None


class _Grid(HTMLParser):
    """Walks the GridView, whose pager is a table inside its last row."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = False
        self.headers: list[str] = []
        self.rows: list[list[str]] = []
        self.targets: list[str] = []
        self.current: int | None = None
        self.links: list[int] = []
        self._depth = 0  # table depth, once inside the grid
        self._cells: list[str] | None = None
        self._text: list[str] | None = None
        self._cell_link: str | None = None
        self._target: str | None = None
        self._is_header = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "table":
            self._open_table(attributes)
        elif not self._depth:
            return
        elif tag == "tr" and self._depth == 1:
            self._cells = []
            self._target = None
            self._is_header = False
        elif tag in {"td", "th"}:
            self._text = []
            self._cell_link = None
            self._is_header = self._is_header or (tag == "th" and self._depth == 1)
        elif tag == "a":
            self._open_link(attributes.get("href") or "")

    def _open_table(self, attributes):
        if self._depth:
            self._depth += 1
        elif (attributes.get("id") or "").endswith("GridView1"):
            self.found = True
            self._depth = 1

    def _open_link(self, href):
        match = _POSTBACK.search(href)
        if match:
            self._cell_link = match.group(2)
            if self._depth == 1 and not match.group(2):
                self._target = match.group(1)

    def handle_data(self, data):
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if not self._depth:
            return
        if tag == "table":
            self._depth -= 1
        elif tag in {"td", "th"} and self._text is not None:
            text = "".join(self._text).strip()
            if self._depth == 1 and self._cells is not None:
                self._cells.append(text)
            elif self._depth >= 2:  # noqa: PLR2004
                self._pager_cell(text)
            self._text = None
        elif tag == "tr" and self._depth == 1 and self._cells is not None:
            if self._is_header:
                self.headers = self._cells
            elif len(self._cells) == len(COLUMNS):
                self.rows.append(self._cells)
                self.targets.append(self._target or "")
            self._cells = None

    def _pager_cell(self, text):
        argument = _PAGE_ARGUMENT.fullmatch(self._cell_link or "")
        if argument:
            self.links.append(int(argument.group(1)))
        elif self._cell_link is None and text.isdigit():
            self.current = int(text)


def parse_list(html: str) -> ListPage:
    """The rows and pager of the list, from a full page or a panel's HTML.

    Raises UnrecognisedPageError for anything that is not the list: no table,
    other columns, no rows, a date or a link that cannot be read.
    """
    parser = _Grid()
    parser.feed(html)
    parser.close()
    if not parser.found:
        msg = "no list table in the page"
        raise UnrecognisedPageError(msg)
    if tuple(fold(h) for h in parser.headers) != COLUMNS:
        msg = f"the columns are not the known ones: {parser.headers!r}"
        raise UnrecognisedPageError(msg)
    if not parser.rows:
        msg = "the list table has no rows"
        raise UnrecognisedPageError(msg)
    rows = []
    for cells, target in zip(parser.rows, parser.targets, strict=True):
        btb_no, gtip, description, valid_from = cells
        gtips = split_gtips(gtip)
        if not btb_no or not gtips or not target:
            msg = "a row of the list has no BTB number, GTİP or link"
            raise UnrecognisedPageError(msg)
        rows.append(
            Row(
                btb_no=btb_no,
                gtips=gtips,
                description=description,
                valid_from=parse_date(valid_from),
                target=target,
            ),
        )
    return ListPage(rows=rows, pager=_pager(parser, len(rows)))


def _pager(parser: _Grid, row_count: int) -> Pager | None:
    if parser.current is None:
        if parser.links:
            msg = "the pager does not say which page this is"
            raise UnrecognisedPageError(msg)
        if row_count >= PAGE_SIZE:
            msg = "a full page without a pager; the page changed?"
            raise UnrecognisedPageError(msg)
        return None
    later = [n for n in parser.links if n > parser.current]
    return Pager(current=parser.current, next_page=min(later, default=None))


@dataclass(frozen=True)
class Detail:
    """What a record's own page says, texts as published."""

    btb_no: str
    gtips: tuple[str, ...]
    valid_from: date
    rationale: str
    description: str


# The label spans of the detail panel, by the end of their id.
_DETAIL_FIELDS = {
    "_lblBtbNo": "btb_no",
    "_lblGtip": "gtip",
    "_lblGbastar": "valid_from",
    "_lblSinger": "rationale",
    "_lblEstanim": "description",
}


class _Spans(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values: dict[str, str] = {}
        self._name: str | None = None
        self._depth = 0
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "span":
            return
        if self._name is not None:
            self._depth += 1
            return
        element_id = dict(attrs).get("id") or ""
        for suffix, name in _DETAIL_FIELDS.items():
            if element_id.endswith(suffix) and name not in self.values:
                self._name = name
                self._depth = 1
                self._text = []

    def handle_data(self, data):
        if self._name is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "span" and self._name is not None:
            self._depth -= 1
            if not self._depth:
                self.values[self._name] = "".join(self._text).strip()
                self._name = None


def parse_detail(html: str) -> Detail:
    """A record's detail, from the panel's HTML.

    The rationale may be empty; anything else missing is an error. The photo
    is not read, and never asked for (tariff-infra#134).
    """
    parser = _Spans()
    parser.feed(html)
    parser.close()
    values = parser.values
    for name in ("btb_no", "gtip", "valid_from", "description"):
        if not values.get(name):
            msg = f"the detail has no {name}"
            raise UnrecognisedPageError(msg)
    gtips = split_gtips(values["gtip"])
    if not gtips:
        msg = "the detail has no GTİP"
        raise UnrecognisedPageError(msg)
    return Detail(
        btb_no=values["btb_no"],
        gtips=gtips,
        valid_from=parse_date(values["valid_from"]),
        rationale=values.get("rationale", ""),
        description=values["description"],
    )


# ---- The client ------------------------------------------------------------


def decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1254", errors="replace")


def http_fetch(
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> bytes | None:
    """GET, or POST with a body. None for a page that does not exist (404)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname != HOST:
        msg = "only the GTB BTB site is fetched"
        raise ValueError(msg)
    request = urllib.request.Request(  # noqa: S310
        url,
        data=body,
        headers={"User-Agent": USER_AGENT, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return response.read(MAX_BYTES)
    except urllib.error.HTTPError as error:
        if error.code == 404:  # noqa: PLR2004
            return None
        raise


class GtbClient:
    """Reads the list and the details, one request at a time.

    Walk the list with walk(); while a page of it is the latest one, a row of
    that page can be opened with fetch_detail(). The site only opens a record
    against the state of the page that shows it.
    """

    def __init__(
        self,
        fetch: Callable[..., bytes | None] = http_fetch,
        *,
        delay: float = DELAY_SECONDS,
        retry_pause: float = RETRY_PAUSE_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._fetch = fetch
        self._delay = delay
        self._retry_pause = retry_pause
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        self._robots_read = False
        self._state: dict[str, str] = {}
        self._page: ListPage | None = None

    # -- requests

    def _request(
        self,
        url: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> bytes | None:
        """Paced, and tried once more after a pause if it fails."""
        headers = {"User-Agent": USER_AGENT, **(headers or {})}
        for attempt in (1, 2):
            if self._last is not None:
                wait = self._delay - (self._clock() - self._last)
                if wait > 0:
                    self._sleep(wait)
            try:
                return self._fetch(url, body, headers)
            except OSError:
                if attempt == 2:  # noqa: PLR2004
                    raise
                logger.warning("GTB request failed, trying once more")
                self._sleep(self._retry_pause)
            finally:
                self._last = self._clock()
        return None  # pragma: no cover

    def _check_robots(self) -> None:
        if self._robots_read:
            return
        raw = self._request(ROBOTS_URL)
        self._robots_read = True
        if raw is None:
            return
        robots = RobotFileParser()
        robots.parse(decode(raw).splitlines())
        if not robots.can_fetch(BOT_NAME, LIST_URL):
            msg = "robots.txt does not allow reading the list"
            raise RobotsDisallowedError(msg)

    def first_page(self) -> ListPage:
        """Page 1, the full HTML; starts the state a walk carries on."""
        self._check_robots()
        raw = self._request(LIST_URL, headers={"Referer": LIST_URL})
        if raw is None:
            msg = "the list page does not exist"
            raise UnrecognisedPageError(msg)
        html = decode(raw)
        state = parse_hidden(html)
        self._need_state(state)
        page = parse_list(html)
        self._state = state
        self._page = page
        return page

    def _need_state(self, state: dict[str, str]) -> None:
        for name in ("__VIEWSTATE", "__EVENTVALIDATION"):
            if name not in state:
                msg = f"the page has no {name}"
                raise UnrecognisedPageError(msg)

    def _postback(self, target: str, argument: str) -> Delta:
        fields = {
            SCRIPT_MANAGER: f"{PANEL_NAME}|{target}",
            **self._state,
            "__EVENTTARGET": target,
            "__EVENTARGUMENT": argument,
            VIEW_FIELD: VIEW_VALUE,
            "__ASYNCPOST": "true",
        }
        raw = self._request(
            LIST_URL,
            urllib.parse.urlencode(fields).encode(),
            {
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "X-MicrosoftAjax": "Delta=true",
                "X-Requested-With": "XMLHttpRequest",
                "Cache-Control": "no-cache",
                "Referer": LIST_URL,
            },
        )
        if raw is None:
            msg = "the list page does not exist"
            raise UnrecognisedPageError(msg)
        delta = parse_delta(decode(raw))
        self._need_state({**self._state, **delta.hidden})
        return delta

    # -- the list

    def walk(self) -> Iterator[ListPage]:
        """Every page of the list, in order, down to the last.

        The walk is complete only if the iterator runs out: it ends on a page
        whose pager has nothing after it. Any surprise raises instead.
        """
        page = self.first_page()
        yield page
        for _ in range(MAX_PAGES):
            if page.pager is None or page.pager.next_page is None:
                return
            wanted = page.pager.next_page
            delta = self._postback(GRID, f"Page${wanted}")
            page = parse_list(delta.panel)
            if page.pager is None or page.pager.current != wanted:
                msg = f"asked for page {wanted} and did not get it"
                raise UnrecognisedPageError(msg)
            self._state.update(delta.hidden)
            self._page = page
            yield page
        msg = f"more than {MAX_PAGES} pages; the pager does not end?"
        raise UnrecognisedPageError(msg)

    # -- a record

    def fetch_detail(self, row: Row) -> Detail:
        """Open a row of the latest page. The photo is not asked for."""
        if self._page is None or row not in self._page.rows:
            msg = f"{row.btb_no} is not on the page the client is at"
            raise ValueError(msg)
        delta = self._postback(row.target, "")
        detail = parse_detail(delta.panel)
        if detail.btb_no != row.btb_no:
            msg = f"asked for {row.btb_no} and got {detail.btb_no}"
            raise UnrecognisedPageError(msg)
        self._state.update(delta.hidden)
        return detail
