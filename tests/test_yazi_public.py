"""The public Yazı pages' API (tariff-infra#101)."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.utils import timezone

from apps.yazi.models import PublishedYazi
from apps.yazi.models import Yazi
from config.api import api
from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db

URL = "/api/v1/yazilar/"
HORSE = "010121000000"
POSITION = "0101"


@pytest.fixture(autouse=True)
def _on(settings):
    settings.YAZI_ENABLED = True


@pytest.fixture
def edition():
    publish_synthetic()


def make(title, slug, *, published=True, age=0, codes=(), **fields):
    """A Yazı; published `age` days ago, unless it is only a working copy."""
    when = timezone.now() - timedelta(days=age)
    yazi = Yazi.objects.create(
        title=title,
        slug=slug,
        codes=list(codes),
        published_at=when if published else None,
        **fields,
    )
    if published:
        PublishedYazi.objects.create(
            yazi=yazi,
            title=title,
            codes=list(codes),
            **fields,
        )
    return yazi


def test_list_is_newest_first_and_without_the_working_copy(client):
    make("Eski", "eski", age=3)
    make("Yeni", "yeni", age=1, summary="Özet")

    body = client.get(URL).json()

    assert [r["slug"] for r in body["results"]] == ["yeni", "eski"]
    assert body["count"] == 2
    assert set(body["results"][0]) == {
        "slug",
        "title",
        "summary",
        "cover_image",
        "published_at",
        "updated_at",
    }


def test_list_pages(client):
    for i in range(3):
        make(f"Yazı {i}", f"yazi-{i}", age=3 - i)

    first = client.get(URL, {"page_size": 2}).json()
    second = client.get(URL, {"page_size": 2, "page": 2}).json()
    past = client.get(URL, {"page": 9}).json()

    assert [r["slug"] for r in first["results"]] == ["yazi-2", "yazi-1"]
    assert [r["slug"] for r in second["results"]] == ["yazi-0"]
    assert past["results"] == []
    assert (
        client.get(URL, {"page_size": 5001}).status_code
        == HTTPStatus.UNPROCESSABLE_ENTITY
    )


def test_an_unpublished_yazi_is_nowhere(client, edition):
    make("Taslak", "taslak", published=False, codes=[HORSE])
    gazette = make("Gazete", "gazete", published=False)
    gazette.gazette_date = timezone.localdate()
    gazette.save()
    live = make("Yayında", "yayinda", codes=[HORSE])
    PublishedYazi.objects.filter(yazi=live).delete()

    assert client.get(URL).json()["results"] == []
    assert client.get(f"{URL}kod/{HORSE}/").json()["results"] == []
    for slug in ("taslak", "gazete", "yayinda"):
        assert client.get(f"{URL}{slug}/").status_code == HTTPStatus.NOT_FOUND


def test_only_the_published_copy_is_read(client):
    yazi = make("Yayındaki", "yayindaki", body="Eski metin", summary="Eski özet")
    yazi.title = "Yeni başlık"
    yazi.body = "Yayınlanmamış değişiklik"
    yazi.summary = "Gizli"
    yazi.save()

    body = client.get(f"{URL}yayindaki/").json()
    listed = client.get(URL).json()["results"][0]

    assert body["title"] == "Yayındaki"
    assert body["body"] == "Eski metin"
    assert listed["title"] == "Yayındaki"
    assert listed["summary"] == "Eski özet"
    assert "Yayınlanmamış" not in client.get(URL).content.decode()


def test_detail(client, edition):
    make(
        "Atlar",
        "atlar",
        body="# Merhaba",
        source_url="https://example.com/kaynak",
        codes=[HORSE, "99"],
    )

    body = client.get(f"{URL}atlar/").json()

    assert body["body"] == "# Merhaba"
    assert body["source_url"] == "https://example.com/kaynak"
    assert body["published_at"]
    assert body["updated_at"] is None
    assert body["codes"] == [
        {"code": HORSE, "name": "Damızlıklar"},
        {"code": "99", "name": None},
    ]
    assert client.get(f"{URL}yok/").status_code == HTTPStatus.NOT_FOUND


def test_yazi_of_a_pozisyon_shows_on_every_item_below_it(client, edition):
    make("Pozisyon", "pozisyon", codes=[POSITION], age=2)
    make("Kalem", "kalem", codes=[HORSE], age=1)
    make("Başka", "baska", codes=["0102"])

    def slugs(code):
        rows = client.get(f"{URL}kod/{code}/").json()["results"]
        return [r["slug"] for r in rows]

    assert slugs(HORSE) == ["kalem", "pozisyon"]
    assert slugs(POSITION) == ["pozisyon"]
    assert slugs("01") == []
    assert slugs("0000") == []


def test_a_kod_not_in_the_edition_still_finds_its_own(client, edition):
    make("Kayıp", "kayip", codes=["010199000000"])

    rows = client.get(f"{URL}kod/010199000000/").json()["results"]

    assert [r["slug"] for r in rows] == ["kayip"]


def test_no_account_is_needed(client):
    make("Açık", "acik")

    assert client.get(URL).status_code == HTTPStatus.OK
    assert (
        client.get(f"{URL}acik/", headers={"X-Session-Token": "x"}).status_code
        == HTTPStatus.OK
    )


def test_switched_off_nothing_exists(client, settings, edition):
    make("Açık", "acik", codes=[HORSE])
    settings.YAZI_ENABLED = False

    for path in ("", "acik/", f"kod/{HORSE}/", "?page=1"):
        for variant in (f"{URL}{path}", f"{URL}{path}".rstrip("/")):
            response = client.get(variant)
            assert response.status_code == HTTPStatus.NOT_FOUND, variant
            assert response.json()["code"] == "not_found"
    assert client.post(f"{URL}acik/").status_code == HTTPStatus.NOT_FOUND


def test_switched_off_the_schema_does_not_mention_it(settings):
    settings.YAZI_ENABLED = False
    off = str(api.get_openapi_schema()["paths"])
    settings.YAZI_ENABLED = True
    on = str(api.get_openapi_schema()["paths"])

    assert "/api/v1/yazilar/" not in off
    assert "/api/v1/yazilar/" in on
