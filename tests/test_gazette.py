"""Suggestions from the Resmî Gazete (tariff-infra#103).

Only saved pages: nothing here reaches the network.
"""

from datetime import date
from http import HTTPStatus
from io import StringIO
from pathlib import Path

import pytest
from django.core.cache import cache
from django.core.management import CommandError
from django.core.management import call_command

from apps.yazi import gazette
from apps.yazi.models import GazetteLink
from apps.yazi.models import Yazi
from tests.test_yazi import call  # noqa: F401
from tests.test_yazi import ok

pytestmark = pytest.mark.django_db

PAGES = Path(__file__).parent / "fixtures" / "gazette"
DAY = date(2030, 11, 5)


@pytest.fixture(autouse=True)
def _on(settings):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    cache.clear()


class Site:
    """The saved pages, by address. Counts what is asked for."""

    def __init__(self, **extra):
        self.asked = []
        self.pages = {
            gazette.index_url(DAY): (PAGES / "20301105.page").read_bytes(),
            gazette.index_url(DAY, 1): (PAGES / "20301105M1.page").read_bytes(),
            gazette.index_url(date(2030, 11, 4)): (
                PAGES / "20301104.page"
            ).read_bytes(),
            gazette.index_url(date(2030, 11, 3)): (
                PAGES / "20301103.page"
            ).read_bytes(),
        }
        self.pages.update(extra)

    def __call__(self, url):
        self.asked.append(url)
        return self.pages.get(url)


def run(site, days=3, **kwargs):
    return gazette.fetch_drafts(DAY, days, fetch=site, delay=0, **kwargs)


def titles():
    return sorted(Yazi.objects.values_list("title", flat=True))


def test_matching_is_turkish_and_case_insensitive():
    for title in (
        "GÜMRÜK TARİFE CETVELİ",
        "İTHALAT Rejimi",
        "ITHALAT rejimi",
        "ithalat",
        "İlave Gümrük  Vergisi",
        "DAMPİNG önlemi",
        "Korunma Önlemleri",
        "tarifeler",
    ):
        assert gazette.matches(title), title
    for title in ("Sağlık Yönetmeliği", "Belediye Sınırları", "Vakıf"):
        assert not gazette.matches(title), title


def test_opens_unpublished_suggestions_from_the_index_of_all_issues():
    result = run(Site(), days=1)
    assert result.pages == 2
    assert result.created == 5
    assert titles() == [
        "Bazı Eşyaya İlave Gümrük Vergisi Uygulanmasına İlişkin Karar",
        "Dampıng Önlemlerine İlişkin Tebliğ",
        "ITHALATTA HABERLEŞME CİHAZLARINA İLİŞKİN TEBLİĞ (Tebliğ No: 2030/1)",
        "Korunma Önlemleri Hakkında Karar",
        "İthalat Rejimi Kararına Ek Karar (Karar Sayısı: 9000)",
    ]
    yazi = Yazi.objects.get(title__startswith="Korunma")
    assert (
        yazi.source_url
        == "https://www.resmigazete.gov.tr/eskiler/2030/11/20301105M1-1.htm"
    )
    assert yazi.gazette_date == DAY
    assert yazi.body == ""
    assert not hasattr(yazi, "published")
    assert yazi.published_at is None


def test_only_title_date_and_link_and_no_advertisement_or_other_site():
    run(Site(), days=1)
    urls = set(Yazi.objects.values_list("source_url", flat=True))
    assert all(u.startswith("https://www.resmigazete.gov.tr/eskiler/") for u in urls)
    assert not any("main.aspx" in u or "invalid" in u for u in urls)


def test_looks_back_over_the_days_and_reads_old_encoding():
    run(Site(), days=3)
    assert "Damping Soruşturması Açılmasına İlişkin Tebliğ" in titles()
    assert "Tarife Cetvelinde Değişiklik Yapılmasına Dair Karar" in titles()
    assert "Sağlık Yönetmeliği" not in titles()


def test_the_same_link_is_opened_once():
    assert run(Site(), days=1).created == 5
    assert run(Site(), days=1).created == 0
    assert Yazi.objects.count() == 5


def test_a_deleted_suggestion_does_not_come_back():
    run(Site(), days=1)
    Yazi.objects.filter(title__startswith="Korunma").delete()
    assert run(Site(), days=1).created == 0
    assert not Yazi.objects.filter(title__startswith="Korunma").exists()
    assert GazetteLink.objects.count() == 5


def test_a_link_already_written_by_hand_is_not_doubled():
    url = "https://www.resmigazete.gov.tr/eskiler/2030/11/20301105-1.htm"
    Yazi.objects.create(title="Kendi yazım", slug="kendi-yazim", source_url=url)
    run(Site(), days=1)
    assert Yazi.objects.filter(source_url=url).count() == 1


def test_asks_politely_one_page_per_issue_and_stops_at_the_first_missing():
    site = Site()
    run(site, days=1)
    assert site.asked == [gazette.index_url(DAY, n) for n in range(3)]


def test_waits_between_requests(monkeypatch):
    pauses = []
    monkeypatch.setattr(gazette.time, "sleep", pauses.append)
    gazette.fetch_drafts(DAY, 1, fetch=Site(), delay=2.5)
    assert pauses == [2.5, 2.5]


def test_an_unrecognised_page_is_an_error_and_the_others_go_on():
    site = Site(**{gazette.index_url(DAY): (PAGES / "redesigned.page").read_bytes()})
    result = run(site, days=2)
    assert len(result.broken) == 1
    assert result.created > 0


def test_parse_rejects_a_page_without_entries():
    html = (PAGES / "redesigned.page").read_text()
    with pytest.raises(gazette.UnrecognisedPageError):
        gazette.parse_index(html, gazette.index_url(DAY), DAY)


def test_the_command_fails_on_an_unrecognised_page(monkeypatch):
    site = Site(**{gazette.index_url(DAY): (PAGES / "redesigned.page").read_bytes()})
    monkeypatch.setattr(gazette, "http_fetch", site)
    monkeypatch.setattr(gazette, "DELAY_SECONDS", 0)
    monkeypatch.setattr(gazette.time, "sleep", lambda _: None)
    with pytest.raises(CommandError, match="changed"):
        call_command("fetch_gazette_drafts", "--days", "1", stdout=StringIO())


def test_the_command_fails_when_no_page_is_found(monkeypatch):
    site = Site()
    site.pages.clear()
    monkeypatch.setattr(gazette, "http_fetch", site)
    monkeypatch.setattr(gazette.time, "sleep", lambda _: None)
    with pytest.raises(CommandError, match="No index page"):
        call_command("fetch_gazette_drafts", "--days", "1", stdout=StringIO())


def test_the_command_fails_when_the_site_is_unreachable(monkeypatch):
    def down(url):
        raise TimeoutError

    monkeypatch.setattr(gazette, "http_fetch", down)
    with pytest.raises(CommandError, match="Could not read"):
        call_command("fetch_gazette_drafts", "--days", "1", stdout=StringIO())


def test_the_command_does_nothing_with_the_panel_off(settings, monkeypatch):
    settings.ADMIN_PANEL_ENABLED = False

    def never(url):
        raise AssertionError(url)

    monkeypatch.setattr(gazette, "http_fetch", never)
    out = StringIO()
    call_command("fetch_gazette_drafts", stdout=out)
    assert "off" in out.getvalue()
    assert not Yazi.objects.exists()


def test_the_command_rejects_a_silly_number_of_days():
    with pytest.raises(CommandError):
        call_command("fetch_gazette_drafts", "--days", "400", stdout=StringIO())


def test_the_panel_lists_suggestions_apart(call):  # noqa: F811
    run(Site(), days=1)
    Yazi.objects.create(title="Kendi yazım", slug="kendi-yazim")
    everything = ok(call("get"))
    assert everything["count"] == 6
    gazette_list = ok(call("get", "?source=gazette"))
    assert gazette_list["count"] == 5
    assert all(r["gazette_date"] == "2030-11-05" for r in gazette_list["results"])
    own = ok(call("get", "?source=own"))
    assert [r["title"] for r in own["results"]] == ["Kendi yazım"]
    assert own["results"][0]["gazette_date"] is None


def test_a_suggestion_can_be_deleted_in_the_panel(call):  # noqa: F811
    run(Site(), days=1)
    yazi = Yazi.objects.first()
    assert call("delete", f"{yazi.pk}/").status_code == HTTPStatus.NO_CONTENT
    assert run(Site(), days=1).created == 0
