"""Yazılar in the panel (tariff-infra#98)."""

from http import HTTPStatus
from urllib.parse import urlencode

import pytest
from django.core.cache import cache

from apps.yazi.models import PublishedYazi
from apps.yazi.models import Yazi
from tests.synthetic import publish_synthetic
from tests.test_yonetim import account
from tests.test_yonetim import enrol
from tests.test_yonetim import enter_code

pytestmark = pytest.mark.django_db

URL = "/api/v1/yonetim/yazilar/"
HORSE = "010121000000"
COVER = f"/media/{'a1' * 16}.png"


@pytest.fixture(autouse=True)
def _on(settings):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    cache.clear()


@pytest.fixture
def published_edition():
    publish_synthetic()


@pytest.fixture
def call(client):
    token = enter_code(client, enrol(account()))

    def call(method, path="", body=None):
        extra = {"HTTP_X_SESSION_TOKEN": token}
        if body is not None:
            extra.update(data=body, content_type="application/json")
        return getattr(client, method)(f"{URL}{path}", **extra)

    return call


def ok(response, status=HTTPStatus.OK):
    assert response.status_code == status, response.content
    return response.json()


def create(call, title="Işık Kararı"):
    return ok(call("post", body={"title": title}), HTTPStatus.CREATED)


def save(call, yazi, **fields):
    body = {"title": yazi["title"], **fields}
    return call("put", f"{yazi['id']}/", body)


def publish(call, yazi, **fields):
    body = {"title": yazi["title"], **fields}
    return call("post", f"{yazi['id']}/publish/", body)


def public():
    return PublishedYazi.objects.get()


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Işık Kararı", "isik-karari"),
        ("İTHALAT Rejimi: ÇĞÖŞÜ çğöşü", "ithalat-rejimi-cgosu-cgosu"),
        ("Tebliğ 2026/1 \u2013 Ek", "teblig-2026-1-ek"),
        ("!!!", "yazi"),
    ],
)
def test_slug_is_ascii_from_the_title(call, title, slug):
    assert create(call, title)["slug"] == slug


def test_slugs_are_unique(call):
    slugs = [create(call)["slug"] for _ in range(3)]

    assert slugs == ["isik-karari", "isik-karari-2", "isik-karari-3"]


def test_slug_follows_the_title_until_set_by_hand(call):
    yazi = create(call)

    yazi = ok(save(call, yazi, title="Yeni başlık"))
    assert yazi["slug"] == "yeni-baslik"

    yazi = ok(save(call, yazi, slug="Elle Yazılmış Adres"))
    assert yazi["slug"] == "elle-yazilmis-adres"
    assert ok(save(call, yazi, title="Üçüncü"))["slug"] == "elle-yazilmis-adres"

    # Emptied, it is the title's again.
    assert ok(save(call, yazi, slug=""))["slug"] == "yeni-baslik"


def test_a_slug_of_another_yazi_is_refused(call):
    create(call, "Bir")
    yazi = create(call, "İki")

    body = ok(save(call, yazi, slug="bir", body="x"), HTTPStatus.CONFLICT)

    assert body["code"] == "slug_taken"
    assert Yazi.objects.get(pk=yazi["id"]).body == ""


def test_slug_is_fixed_from_the_first_publication(call):
    yazi = create(call)
    ok(publish(call, yazi))

    assert ok(save(call, yazi, title="Başka"))["slug"] == "isik-karari"
    refused = ok(save(call, yazi, slug="baska"), HTTPStatus.UNPROCESSABLE_ENTITY)
    assert refused["code"] == "slug_locked"
    # Unpublishing does not free it.
    ok(call("post", f"{yazi['id']}/unpublish/"))
    ok(save(call, yazi, slug="baska"), HTTPStatus.UNPROCESSABLE_ENTITY)
    assert ok(save(call, yazi, slug="isik-karari"))["slug"] == "isik-karari"


def test_saving_a_published_yazi_changes_nothing_public(call):
    yazi = create(call)
    first = ok(publish(call, yazi, body="İlk hali"))
    assert first["published"]
    assert not first["has_changes"]
    assert first["published_at"]
    assert first["updated_at"] is None

    saved = ok(save(call, yazi, title="Yeni", summary="Özet", body="Yeni hali"))

    assert saved["has_changes"]
    assert saved["updated_at"] is None
    assert (public().title, public().body) == ("Işık Kararı", "İlk hali")

    updated = ok(publish(call, saved, summary="Özet", body="Yeni hali"))

    assert not updated["has_changes"]
    assert updated["published_at"] == first["published_at"]
    assert updated["updated_at"]
    assert (public().title, public().body) == ("Yeni", "Yeni hali")


def test_update_without_a_change_keeps_the_date(call):
    yazi = create(call)
    ok(publish(call, yazi))

    assert ok(publish(call, yazi))["updated_at"] is None


def test_unpublish_and_delete(call):
    yazi = create(call)
    ok(publish(call, yazi, body="Metin"))

    hidden = ok(call("post", f"{yazi['id']}/unpublish/"))

    assert not hidden["published"]
    assert hidden["body"] == "Metin"
    assert not PublishedYazi.objects.exists()
    ok(call("post", f"{yazi['id']}/unpublish/"))

    ok(publish(call, yazi, body="Metin"))
    response = call("delete", f"{yazi['id']}/")
    assert response.status_code == HTTPStatus.NO_CONTENT
    assert not Yazi.objects.exists()
    assert not PublishedYazi.objects.exists()
    assert ok(call("get", f"{yazi['id']}/"), HTTPStatus.NOT_FOUND)


def test_fields(call, published_edition):
    yazi = create(call)

    saved = ok(
        save(
            call,
            yazi,
            summary="Özet",
            body="# Başlık\n",
            cover_image=COVER,
            source_url="https://www.resmigazete.gov.tr/a",
            codes=["0101.21.00.00.00", HORSE, "01"],
        ),
    )

    assert saved["body"] == "# Başlık\n"
    assert saved["cover_image"] == COVER
    assert saved["source_url"] == "https://www.resmigazete.gov.tr/a"
    assert [c["code"] for c in saved["codes"]] == [HORSE, "01"]
    assert all(c["name"] for c in saved["codes"])
    assert ok(call("get", f"{yazi['id']}/")) == saved


def test_unknown_kod_is_refused_but_a_vanished_one_stays(call, published_edition):
    yazi = create(call)

    refused = ok(save(call, yazi, codes=["99"]), HTTPStatus.UNPROCESSABLE_ENTITY)
    assert refused["code"] == "unknown_code"

    Yazi.objects.filter(pk=yazi["id"]).update(codes=["99"])
    saved = ok(save(call, yazi, codes=["99", "01"]))
    assert saved["codes"][0] == {"code": "99", "name": None}


@pytest.mark.parametrize(
    "fields",
    [
        {"title": "  "},
        {"title": "a" * 201},
        {"source_url": "javascript:alert(1)"},
        {"source_url": "ftp://example.com/a"},
        {"cover_image": "//example.com/a.png"},
        {"cover_image": "https://example.com/a.png"},
        {"cover_image": "/media/kapak.png"},
        {"cover_image": f"/media/../{'a1' * 16}.png"},
        {"cover_image": f"/media/{'a1' * 16}.svg"},
        {"cover_image": f"/media/{'a1' * 16}.pdf"},
        {"cover_image": "data:image/png;base64,AA"},
        {"codes": ["01"] * 101},
    ],
)
def test_invalid_fields_are_refused(call, fields):
    yazi = create(call)

    ok(save(call, yazi, **fields), HTTPStatus.UNPROCESSABLE_ENTITY)


def test_nul_is_dropped(call):
    assert ok(save(call, create(call), body="a\x00b"))["body"] == "ab"


def test_list_is_paged_last_saved_first(call):
    ids = [create(call, f"Yazı {n}")["id"] for n in range(21)]

    first = ok(call("get"))
    second = ok(call("get", "?page=2"))

    assert first["count"] == 21
    assert [y["id"] for y in first["results"]] == ids[:0:-1]
    assert [y["id"] for y in second["results"]] == ids[:1]


def titles(call, query):
    return [y["title"] for y in ok(call("get", f"?{query}"))["results"]]


@pytest.mark.parametrize("size", [10, 20, 50])
def test_list_page_size(call, size):
    for n in range(11):
        create(call, f"Yazı {n}")

    page = ok(call("get", f"?page_size={size}"))

    assert page["page_size"] == size
    assert len(page["results"]) == min(size, 11)
    assert page["count"] == 11


@pytest.mark.parametrize(
    "query",
    ["page_size=1000", "status=x", "sort=body", "order=up", f"q={'a' * 201}"],
)
def test_list_refuses_unknown_values(call, query):
    ok(call("get", f"?{query}"), HTTPStatus.UNPROCESSABLE_ENTITY)


def test_list_by_status(call, published_edition):
    create(call, "Hiç")
    taken_down = create(call, "İndirilen")
    ok(publish(call, taken_down))
    ok(call("post", f"{taken_down['id']}/unpublish/"))
    ok(publish(call, create(call, "Yayında")))

    fields = {
        "title": "Başlık değişti",
        "summary": "özet",
        "body": "metin",
        "cover_image": COVER,
        "source_url": "https://example.com/",
        "codes": [HORSE],
    }
    for name, value in fields.items():
        yazi = create(call, name)
        ok(publish(call, yazi))
        ok(save(call, yazi, **{name: value}))

    changed = set(fields) - {"title"} | {"Başlık değişti"}
    assert set(titles(call, "status=changed")) == changed
    assert set(titles(call, "status=published")) == changed | {"Yayında"}
    assert set(titles(call, "status=unpublished")) == {"Hiç", "İndirilen"}


@pytest.mark.parametrize(
    ("q", "found"),
    [
        ("istanbul", ["İSTANBUL Kararı"]),
        ("İSTANBUL", ["İSTANBUL Kararı"]),
        ("ışık", ["Işık %50"]),
        ("IŞIK", ["Işık %50"]),
        ("kARARI", ["İSTANBUL Kararı"]),
        ("%", ["Işık %50"]),
        ("_", []),
        ("\x00", ["Işık %50", "İSTANBUL Kararı"]),
    ],
)
def test_list_by_title(call, q, found):
    create(call, "İSTANBUL Kararı")
    create(call, "Işık %50")

    page = ok(call("get", f"?{urlencode({'q': q})}"))

    assert [y["title"] for y in page["results"]] == found
    assert page["count"] == len(found)


def test_list_filters_combine(call):
    create(call, "Elle tebliğ")
    Yazi.objects.create(title="Gazete tebliğ", slug="g", gazette_date="2030-01-02")

    assert titles(call, "q=tebli%C4%9F&source=gazette") == ["Gazete tebliğ"]
    assert titles(call, "q=tebli%C4%9F&source=own") == ["Elle tebliğ"]


def test_list_sorts_titles_in_turkish_order(call):
    for title in ["Zeytin", "Çay", "Dana", "Cam"]:
        create(call, title)

    assert titles(call, "sort=title&order=asc") == ["Cam", "Çay", "Dana", "Zeytin"]
    assert titles(call, "sort=title&order=desc") == ["Zeytin", "Dana", "Çay", "Cam"]


@pytest.mark.parametrize(
    ("order", "found"),
    [("asc", ["eski", "yeni", "tarihsiz"]), ("desc", ["yeni", "eski", "tarihsiz"])],
)
def test_list_sorts_by_date_with_the_undated_last(call, order, found):
    days = {"yeni": "2030-02-01", "tarihsiz": None, "eski": "2030-01-01"}
    for title, day in days.items():
        Yazi.objects.create(title=title, slug=title, gazette_date=day)

    assert titles(call, f"sort=gazette_date&order={order}") == found
