"""GTB's public BTB pages (tariff-infra#140).

Only small excerpts of saved responses: nothing here reaches the network.
"""

from datetime import date
from itertools import pairwise
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from apps.btb import gtb

PAGES = Path(__file__).parent / "fixtures" / "gtb"
GRID = "ctl00$ContentPlaceHolder1$GridView1"


def saved(name: str) -> str:
    text = (PAGES / name).read_text(encoding="utf-8")
    if name.endswith(".delta"):
        # On the wire a line break is CRLF, and the section lengths count it so.
        # (The files are kept with LF, whatever git does to line endings.)
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    return text


def test_list_page_one_is_read_from_the_full_html():
    page = gtb.parse_list(saved("list-p1.page"))

    assert [(r.btb_no, r.gtips, r.valid_from) for r in page.rows] == [
        ("TR060000260028", ("850440839019",), date(2026, 12, 22)),
        ("TR060000260029", ("850440839019",), date(2026, 12, 22)),
        ("TR350000260083", ("820740109000",), date(2026, 12, 22)),
    ]
    first = page.rows[0]
    assert first.description == "SMARTGİFT MARKA SPS-C605S MODE ..."
    assert first.target == f"{GRID}$ctl02$btn"
    # Entities are decoded, stray quotes are kept.
    assert page.rows[2].description.startswith('"Sakai marka')


def test_list_page_two_is_read_from_the_delta_response():
    page = gtb.parse_list(gtb.parse_delta(saved("list-p2.delta")).panel)

    assert [r.btb_no for r in page.rows] == [
        "TR410000260024",
        "TR330000260046",
        "TR160000260051",
    ]
    assert page.rows[0].valid_from == date(2026, 12, 4)
    assert page.pager.current == 2


def test_pager_shows_where_to_go_next():
    first = gtb.parse_list(saved("list-p1.page")).pager
    assert first.current == 1
    assert first.next_page == 2

    # The "..." at the end of 1..10 leads to page 11.
    tenth = gtb.parse_list(
        pager_page(current=10, numbers=range(1, 10), more_after=11),
    ).pager
    assert tenth.current == 10
    assert tenth.next_page == 11


def test_pager_of_a_later_group_and_of_the_last_page():
    later = gtb.parse_list(
        pager_page(current=12, more_before=10, numbers=[11, 13, 14], more_after=21),
    ).pager
    assert later.current == 12
    assert later.next_page == 13

    # A "..." before and nothing after: the last page.
    last = gtb.parse_list(
        pager_page(current=24, more_before=20, numbers=[21, 22, 23]),
    ).pager
    assert last.current == 24
    assert last.next_page is None


def test_delta_carries_the_hidden_fields_to_the_next_request():
    delta = gtb.parse_delta(saved("list-p2.delta"))

    assert delta.hidden["__VIEWSTATE"] == "VS-PAGE2"
    assert delta.hidden["__EVENTVALIDATION"] == "EV-PAGE2"
    assert delta.hidden["__EVENTTARGET"] == ""


def test_a_line_break_after_the_last_section_is_harmless():
    delta = gtb.parse_delta(saved("list-p2.delta") + "\r\n")

    assert delta.hidden["__VIEWSTATE"] == "VS-PAGE2"


def test_full_page_hidden_fields_are_read():
    fields = gtb.parse_hidden(saved("list-p1.page"))

    assert fields["__VIEWSTATE"] == "VS-PAGE1"
    assert fields["__EVENTVALIDATION"] == "EV-PAGE1"
    assert fields["__VIEWSTATEGENERATOR"] == "F4E08BFD"


@pytest.mark.parametrize(
    "html",
    [
        "<html><body><p>Bakım çalışması</p></body></html>",
        "",
        # A grid, but not this one's columns.
        saved("list-p1.page").replace("GTIP", "KOD"),
        # Rows are gone.
        (
            '<table id="ctl00_ContentPlaceHolder1_GridView1"><tr><th>DETAY</th>'
            "<th>GTIP</th><th>EŞYANIN TANIMI</th><th>GEÇERLİLİK BAŞLAMA TARİHİ</th>"
            "</tr></table>"
        ),
        # A date that is not one.
        saved("list-p1.page").replace("22/12/2026", "gelecek hafta", 1),
    ],
)
def test_a_list_page_of_another_shape_is_an_error_not_an_empty_list(html):
    with pytest.raises(gtb.UnrecognisedPageError):
        gtb.parse_list(html)


def test_a_delta_without_the_panel_is_an_error():
    with pytest.raises(gtb.UnrecognisedPageError):
        gtb.parse_delta("<html>Sunucu hatası</html>")
    with pytest.raises(gtb.UnrecognisedPageError):
        gtb.parse_delta("0|hiddenField|__VIEWSTATE||")
    # A section longer than the response says.
    with pytest.raises(gtb.UnrecognisedPageError):
        gtb.parse_delta("500|updatePanel|ctl00_ContentPlaceHolder1_up|kısa|")


def test_the_server_reporting_an_error_is_an_error():
    with pytest.raises(gtb.UnrecognisedPageError, match="500"):
        gtb.parse_delta("4|error|500|Hata|")


def pager_page(*, current, numbers=(), more_before=None, more_after=None):
    """A list page of one row, with a pager of the shape the site renders."""
    link = (
        '<td><a href="javascript:__doPostBack(&#39;{grid}&#39;,&#39;Page${n}&#39;)">'
        "{t}</a></td>"
    )

    def cell(n, text=None):
        return link.format(grid=GRID, n=n, t=text or n)

    cells = []
    if more_before:
        cells.append(cell(more_before, "..."))
    pages = sorted({*numbers, current})
    cells += [f"<td><span>{n}</span></td>" if n == current else cell(n) for n in pages]
    if more_after:
        cells.append(cell(more_after, "..."))
    return (
        '<table id="ctl00_ContentPlaceHolder1_GridView1"><tr>'
        "<th>DETAY</th><th>GTIP</th><th>EŞYANIN TANIMI</th>"
        "<th>GEÇERLİLİK BAŞLAMA TARİHİ</th></tr>"
        '<tr><td><a href="javascript:__doPostBack(&#39;'
        f'{GRID}$ctl02$btn&#39;,&#39;&#39;)">TR010000260001</a></td>'
        "<td>111111111111</td><td>bir ...</td><td>01/01/2026</td></tr>"
        f'<tr class="gridview"><td colspan="4"><table><tr>{"".join(cells)}</tr>'
        "</table></td></tr></table>"
    )


def test_detail_is_read_from_the_delta_response():
    detail = gtb.parse_detail(gtb.parse_delta(saved("detail.delta")).panel)

    assert detail.btb_no == "TR350000260084"
    assert detail.gtips == ("851679700000",)
    assert detail.valid_from == date(2026, 12, 21)
    assert detail.rationale.startswith("Türk Gümrük Tarife Cetveli İzahnamesi’nin 8516")
    assert detail.rationale.endswith("Genel Kurallar 1,3-b, 6")
    # The whole text, not the list's cut-off.
    assert detail.description.startswith("EYLYS Eye Care Kit-Model ECKW. 1 adet")
    assert detail.description.endswith("yardımcı olmaktadır.")
    assert "..." not in detail.description


def test_detail_texts_are_kept_as_published():
    html = saved("detail.delta").replace(
        "EYLYS Eye Care Kit-Model",
        "  EYLYS  &amp; &quot;Eye&quot;\n  Care Kit-Model",
        1,
    )
    detail = gtb.parse_detail(gtb.parse_delta(_relength(html)).panel)

    # Only the ends are trimmed; entities are decoded, nothing else is touched.
    assert detail.description.startswith('EYLYS  & "Eye"\n  Care Kit-Model')


def test_detail_without_a_rationale_has_an_empty_one():
    html = saved("detail.delta")
    start = html.index('id="ctl00_ContentPlaceHolder1_lblSinger"')
    start = html.index(">", start) + 1
    end = html.index("</span>", start)
    detail = gtb.parse_detail(
        gtb.parse_delta(_relength(html[:start] + html[end:])).panel,
    )

    assert detail.rationale == ""


@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("lblBtbNo", "btb_no"),
        ("lblGtip", "gtip"),
        ("lblGbastar", "valid_from"),
        ("lblEstanim", "description"),
    ],
)
def test_a_detail_missing_a_field_is_an_error(label, name):
    html = saved("detail.delta").replace(f"ContentPlaceHolder1_{label}", "x_other")

    with pytest.raises(gtb.UnrecognisedPageError, match=name):
        gtb.parse_detail(gtb.parse_delta(_relength(html)).panel)


def test_a_list_instead_of_a_detail_is_an_error():
    with pytest.raises(gtb.UnrecognisedPageError):
        gtb.parse_detail(gtb.parse_delta(saved("list-p2.delta")).panel)


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("850440839019", ("850440839019",)),
        (" 850440839019\xa0", ("850440839019",)),
        ("850440839019, 820740109000", ("850440839019", "820740109000")),
        (
            "850440839019;820740109000/392690979029",
            ("850440839019", "820740109000", "392690979029"),
        ),
        ("8504.40.83.90.19", ("850440839019",)),
        ("8504408390", ("8504408390",)),
        ("850440839019 820740109000\n", ("850440839019", "820740109000")),
    ],
)
def test_gtips_are_split_at_separators(text, codes):
    assert gtb.split_gtips(text) == codes


def test_an_unusual_gtip_is_logged_without_failing(caplog):
    with caplog.at_level("WARNING", logger="apps.btb.gtb"):
        assert gtb.split_gtips("850440839019, 820740109000") != ()
        assert gtb.split_gtips("850440839019") == ("850440839019",)

    assert [r.getMessage() for r in caplog.records] == [
        "GTİP in an unexpected format: '850440839019, 820740109000'",
    ]


def test_a_row_with_several_codes_lists_them():
    html = saved("list-p1.page").replace(
        "<td>850440839019</td>",
        "<td>850440839019, 820740109000</td>",
        1,
    )

    assert gtb.parse_list(html).rows[0].gtips == ("850440839019", "820740109000")


def test_a_row_without_a_code_is_an_error():
    html = saved("list-p1.page").replace("<td>850440839019</td>", "<td>-</td>", 1)

    with pytest.raises(gtb.UnrecognisedPageError):
        gtb.parse_list(html)


def _relength(delta: str) -> str:
    """Rebuild a delta's updatePanel length after a test edited the HTML."""
    head, rest = delta.split("|updatePanel|", 1)
    name, rest = rest.split("|", 1)
    end = rest.index("|0|hiddenField|")
    panel, tail = rest[:end], rest[end:]
    prefix = head.rsplit("|", 1)[0]
    return f"{prefix}|{len(panel)}|updatePanel|{name}|{panel}{tail}"


# ---- The client, against a pretend site ------------------------------------

SAMPLE_FIELDS = [
    # The order of the form of the saved list-p2 request.
    "ctl00$ContentPlaceHolder1$sm",
    "__EVENTTARGET",
    "__EVENTARGUMENT",
    "__LASTFOCUS",
    "__VIEWSTATE",
    "__VIEWSTATEGENERATOR",
    "__SCROLLPOSITIONX",
    "__SCROLLPOSITIONY",
    "__PREVIOUSPAGE",
    "__EVENTVALIDATION",
    "ctl00$ContentPlaceHolder1$RadioButtonList2",
    "__ASYNCPOST",
]


def delta_of(panel: str, viewstate: str) -> str:
    hidden = {"__EVENTTARGET": "", "__VIEWSTATE": viewstate, "__EVENTVALIDATION": "ev"}
    sections = "".join(f"{len(v)}|hiddenField|{k}|{v}|" for k, v in hidden.items())
    return (
        f"1|#||4|{len(panel)}|updatePanel|ctl00_ContentPlaceHolder1_up|{panel}|"
        f"{sections}"
    )


class Clock:
    """Time that only moves when someone sleeps or a request is made."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class Site:
    """The saved responses, by what is asked. Remembers every request."""

    def __init__(self, clock, robots=None):
        self.clock = clock
        self.robots = robots
        self.requests: list[tuple[str, dict[str, str] | None, dict[str, str]]] = []
        self.starts: list[float] = []
        self.failures: list[Exception] = []
        self.answers = {
            ("GET", ""): saved("list-p1.page"),
            ("POST", f"{GRID}|Page$2"): saved("list-p2.delta"),
            # The saved record, whichever row of the page is opened.
            ("POST", f"{GRID}$ctl02$btn|"): saved("detail.delta").replace(
                "TR350000260084",
                "TR060000260028",
            ),
        }

    def fetch(self, url, body=None, headers=None):
        self.starts.append(self.clock.now)
        self.clock.now += 0.5  # the request takes a while
        form = dict(parse_qsl(body.decode(), keep_blank_values=True)) if body else None
        self.requests.append((url, form, headers or {}))
        if self.failures:
            raise self.failures.pop(0)
        if url.endswith("/robots.txt"):
            return self.robots
        key = (
            ("GET", "")
            if form is None
            else (
                "POST",
                f"{form['__EVENTTARGET']}|{form['__EVENTARGUMENT']}",
            )
        )
        answer = self.answers[key]
        return answer.encode() if isinstance(answer, str) else answer

    def client(self, **options):
        return gtb.GtbClient(
            fetch=self.fetch,
            sleep=self.clock.sleep,
            clock=self.clock.time,
            **options,
        )

    @property
    def posts(self):
        return [form for _, form, _ in self.requests if form is not None]


@pytest.fixture
def site():
    return Site(Clock())


def test_the_first_page_is_the_list_itself(site):
    page = site.client().first_page()

    assert page.pager.current == 1
    assert page.rows[0].btb_no == "TR060000260028"
    assert site.requests[-1][0] == "https://uygulama.gtb.gov.tr/BTBBasvuru/Btbler"
    assert site.requests[-1][1] is None


def test_walking_to_the_next_page_posts_the_state_of_the_last_response(site):
    pages = site.client().walk()
    next(pages)
    second = next(pages)

    assert second.pager.current == 2
    form = site.posts[0]
    assert list(form) == SAMPLE_FIELDS
    assert form["ctl00$ContentPlaceHolder1$sm"] == f"{PANEL}|{GRID}"
    assert form["__EVENTTARGET"] == GRID
    assert form["__EVENTARGUMENT"] == "Page$2"
    assert form["__VIEWSTATE"] == "VS-PAGE1"
    assert form["__EVENTVALIDATION"] == "EV-PAGE1"
    assert form["__PREVIOUSPAGE"] == "PREV-1"
    assert form["__ASYNCPOST"] == "true"
    assert form["ctl00$ContentPlaceHolder1$RadioButtonList2"] == "0"
    headers = site.requests[-1][2]
    assert headers["X-MicrosoftAjax"] == "Delta=true"
    assert headers["Content-Type"].startswith("application/x-www-form-urlencoded")
    assert headers["User-Agent"] == gtb.USER_AGENT


def test_the_detail_is_asked_for_with_the_state_of_the_page_it_is_on(site):
    client = site.client()
    row = client.first_page().rows[0]
    detail = client.fetch_detail(row)

    assert detail.btb_no == row.btb_no
    assert detail.description.startswith("EYLYS")
    form = site.posts[-1]
    assert form["__EVENTTARGET"] == f"{GRID}$ctl02$btn"
    assert form["__EVENTARGUMENT"] == ""
    assert form["ctl00$ContentPlaceHolder1$sm"] == f"{PANEL}|{GRID}$ctl02$btn"
    assert form["__VIEWSTATE"] == "VS-PAGE1"


def test_the_state_of_a_detail_response_is_carried_on(site):
    pages = site.client().walk()
    first = next(pages)
    # Walk on from the same client after opening a record.
    client = site.client()
    walk = client.walk()
    page = next(walk)
    client.fetch_detail(page.rows[0])
    next(walk)

    assert first.rows == page.rows
    assert site.posts[-1]["__VIEWSTATE"] == "VS-DETAIL"
    assert site.posts[-1]["__EVENTARGUMENT"] == "Page$2"


def test_a_detail_for_another_record_is_an_error(site):
    site.answers[("POST", f"{GRID}$ctl02$btn|")] = saved("detail.delta")
    client = site.client()
    row = client.first_page().rows[0]

    with pytest.raises(gtb.UnrecognisedPageError, match="TR350000260084"):
        client.fetch_detail(row)


def test_a_detail_of_a_row_not_on_the_page_is_refused(site):
    client = site.client()
    client.first_page()
    stranger = gtb.Row(
        btb_no="TR1",
        gtips=("1",),
        description="",
        valid_from=date(2026, 1, 1),
        target=f"{GRID}$ctl09$btn",
    )

    with pytest.raises(ValueError, match="not on the page"):
        client.fetch_detail(stranger)


def test_the_photo_is_never_asked_for(site):
    client = site.client()
    row = client.first_page().rows[0]
    client.fetch_detail(row)

    assert {url for url, _, _ in site.requests} <= {
        "https://uygulama.gtb.gov.tr/robots.txt",
        "https://uygulama.gtb.gov.tr/BTBBasvuru/Btbler",
    }


class Long:
    """A list of many pages, rendered as the site does: groups of ten."""

    def __init__(self, last):
        self.last = last

    def page(self, number):
        start = (number - 1) // 10 * 10 + 1
        return pager_page(
            current=number,
            numbers=range(start, min(start + 10, self.last + 1)),
            more_before=start - 1 if start > 1 else None,
            more_after=start + 10 if start + 10 <= self.last else None,
        )

    def full(self):
        inputs = "".join(
            f'<input type="hidden" name="{k}" value="{v}" />'
            for k, v in {"__VIEWSTATE": "VS-1", "__EVENTVALIDATION": "EV-1"}.items()
        )
        return f"<form>{inputs}{self.page(1)}</form>"


@pytest.fixture
def long_site(site):
    long = Long(24)
    site.answers = {("GET", ""): long.full()}
    for number in range(2, 25):
        site.answers[("POST", f"{GRID}|Page${number}")] = delta_of(
            long.page(number),
            f"VS-{number}",
        )
    return site


def test_walking_crosses_the_page_groups_and_ends_on_the_last_page(long_site):
    numbers = [page.pager.current for page in long_site.client().walk()]

    assert numbers == list(range(1, 25))
    # Each page was asked for with the state of the one before.
    assert [f["__VIEWSTATE"] for f in long_site.posts] == [
        f"VS-{n}" for n in range(1, 24)
    ]


def test_walking_stops_if_the_pager_does_not_follow(site):
    site.answers[("POST", f"{GRID}|Page$2")] = saved("list-p2.delta")
    pages = site.client().walk()
    next(pages)
    next(pages)
    site.answers[("POST", f"{GRID}|Page$3")] = saved("list-p2.delta")

    with pytest.raises(gtb.UnrecognisedPageError, match="page 3"):
        next(pages)


def test_a_list_answered_with_something_else_stops_the_walk(site):
    site.answers[("POST", f"{GRID}|Page$2")] = "<html>Bakım</html>"
    pages = site.client().walk()
    next(pages)

    with pytest.raises(gtb.UnrecognisedPageError):
        next(pages)


def test_requests_are_at_least_three_seconds_apart(long_site):
    list(long_site.client().walk())

    starts = long_site.starts
    assert len(starts) == 25  # robots.txt and the 24 pages, one at a time
    assert min(b - a for a, b in pairwise(starts)) >= 3.0


def test_a_failed_request_is_tried_once_more_after_a_pause(site):
    site.failures = [TimeoutError("zaman aşımı")]

    page = site.client().first_page()

    assert page.rows
    assert gtb.RETRY_PAUSE_SECONDS in site.clock.slept


def test_a_request_failing_twice_is_raised(site):
    site.failures = [TimeoutError("bir"), TimeoutError("iki")]

    with pytest.raises(TimeoutError, match="iki"):
        site.client().first_page()


def test_robots_txt_is_obeyed_when_there_is_one(site):
    site.robots = b"User-agent: *\nDisallow: /BTBBasvuru/\n"

    with pytest.raises(gtb.RobotsDisallowedError):
        site.client().first_page()
    assert [url for url, _, _ in site.requests] == [
        "https://uygulama.gtb.gov.tr/robots.txt",
    ]


def test_robots_txt_allowing_the_list_lets_us_in(site):
    site.robots = b"User-agent: *\nDisallow: /admin/\n"

    assert site.client().first_page().rows


def test_robots_txt_is_asked_for_once(long_site):
    list(long_site.client().walk())

    urls = [url for url, _, _ in long_site.requests]
    assert urls.count("https://uygulama.gtb.gov.tr/robots.txt") == 1


def test_a_first_page_without_state_is_an_error(site):
    site.answers[("GET", "")] = saved("list-p1.page").replace("__VIEWSTATE", "x")

    with pytest.raises(gtb.UnrecognisedPageError, match="VIEWSTATE"):
        site.client().first_page()


def test_only_the_gtb_host_is_fetched():
    with pytest.raises(ValueError, match="only"):
        gtb.http_fetch("https://example.com/")
    with pytest.raises(ValueError, match="only"):
        gtb.http_fetch("http://uygulama.gtb.gov.tr/BTBBasvuru/Btbler")


def test_the_user_agent_is_a_browser_to_aspnet_and_still_says_what_we_are():
    # Without the Mozilla prefix GTB refuses the page-2 postback: ASP.NET reads
    # the User-Agent to decide that partial rendering is supported.
    assert gtb.USER_AGENT.startswith("Mozilla/5.0 (compatible; ")
    assert f"{gtb.BOT_NAME}/" in gtb.USER_AGENT


def test_robots_txt_is_asked_about_our_own_name_not_mozilla(site):
    site.robots = b"User-agent: mozilla\nDisallow: /\n"
    site.client().first_page()

    site.robots = b"User-agent: tariff-btb-reader\nDisallow: /\n"
    with pytest.raises(gtb.RobotsDisallowedError):
        site.client().first_page()


def test_the_user_agent_says_what_we_are_and_nothing_personal():
    assert "once a day" in gtb.USER_AGENT
    assert "@" not in gtb.USER_AGENT
    assert "http" not in gtb.USER_AGENT


PANEL = "ctl00$ContentPlaceHolder1$up"
