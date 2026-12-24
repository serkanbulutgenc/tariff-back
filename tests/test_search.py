import json
from http import HTTPStatus

import pytest
from django.core.management import CommandError
from django.core.management import call_command

from apps.tariff.models import Edition
from tests.synthetic import TREE
from tests.synthetic import load_synthetic
from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db

# Nothing listens here: a real refused connection stands for a stopped server.
NO_ELASTICSEARCH = "http://localhost:1"


@pytest.fixture(autouse=True)
def _no_search_index(es, settings):
    """Start without the indexes that earlier tests published."""
    pattern = f"{settings.SEARCH_INDEX_PREFIX}-*"
    for name in es.indices.get(index=pattern, allow_no_indices=True):
        es.indices.delete(index=name)


@pytest.fixture
def published():
    publish_synthetic()


def search(client, q, page=None):
    params = {"q": q} if page is None else {"q": q, "page": page}
    response = client.get("/api/v1/search/", params)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def codes(body):
    return [result["code"] for result in body["results"]]


def renamed_tree(tmp_path, name):
    document = json.loads(TREE.read_text())
    document["tariffs"][0]["data"]["name"] = name
    path = tmp_path / "tree.json"
    path.write_text(json.dumps(document))
    return path


@pytest.mark.parametrize("query", ["0101", "01.01", "01 01", "01-01", " 01.01 "])
def test_digits_search_code_prefixes_in_code_order(client, published, query):
    body = search(client, query)

    assert codes(body) == [
        "0101",
        "010121000000",
        "010129",
        "010129100000",
        "010129900000",
        "010130000000",
    ]
    assert body["count"] == 6


def test_a_full_code_finds_exactly_that_gtip(client, published):
    body = search(client, "0101.29.10.00.00")

    assert codes(body) == ["010129100000"]


def test_a_code_search_does_not_match_section_numbers(client, published):
    body = search(client, "1")

    assert body["results"][0]["level"] == "chapter"
    assert {"section"}.isdisjoint(result["level"] for result in body["results"])


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("inek", "010129100000"),
        ("İNEK", "010129100000"),
        ("INEK", "010129100000"),
        ("ılıman", "010210000011"),
        ("ILIMAN", "010210000011"),
        ("iliman", "010210000011"),
    ],
)
def test_dotted_and_dotless_i_do_not_lose_results(client, published, query, code):
    assert codes(search(client, query)) == [code]


@pytest.mark.parametrize("query", ["cay", "çay", "ÇAY"])
def test_turkish_letters_are_optional(client, published, query):
    assert codes(search(client, query)) == ["09", "0902", "090210000000"]


@pytest.mark.parametrize("query", ["diger", "diğer", "DİĞER", "Diğer"])
def test_diger_finds_digerleri(client, published, query):
    expected = codes(search(client, "diğerleri"))

    assert expected
    assert codes(search(client, query)) == expected


@pytest.mark.parametrize("query", ["atlar diger", "atlar diğer"])
def test_diger_narrows_with_other_words(client, published, query):
    expected = codes(search(client, "atlar diğerleri"))

    assert expected
    assert codes(search(client, query)) == expected


def test_own_name_matches_come_first_and_ties_go_by_code(client, published):
    body = search(client, "eşek")

    assert codes(body) == [
        # "eşek" is in their own names,
        "0101",
        "010130000000",
        # and only in the path of these.
        "010121000000",
        "010129",
        "010129100000",
        "010129900000",
    ]


def test_every_word_must_be_in_the_path_or_the_name(client, published):
    assert codes(search(client, "atlar damızlık")) == ["010121000000"]
    assert search(client, "atlar kahve")["count"] == 0


def test_a_result_carries_level_code_and_ancestor_path(client, published):
    body = search(client, "kasaplık inek")

    assert body == {
        "count": 1,
        "page": 1,
        "page_size": 20,
        "similar": False,
        "results": [
            {
                "code": "010129100000",
                "level": "gtip",
                "name": "İnek sütüyle beslenen",
                "path": (
                    "Sentetik canlı hayvanlar › Canlı hayvanlar › "
                    "Canlı atlar, eşekler › Atlar › Diğerleri › "
                    "Kasaplık olanlar › Yerli"
                ),
                "edition": 2026,
            },
        ],
    }


@pytest.mark.parametrize("query", ["kahv", "KAHV"])
def test_a_half_typed_word_finds_results(client, published, query):
    body = search(client, query)

    assert codes(body) == ["09", "0902", "090210000000"]
    assert body["similar"] is False


def test_only_the_last_word_may_be_half_typed(client, published):
    assert codes(search(client, "atlar damız")) == ["010121000000"]
    assert search(client, "damız atlar")["count"] == 0


def test_a_whole_match_comes_before_a_half_typed_one(client, published):
    # "at" is "Atlar", and only the beginning of "atlanan".
    found = codes(search(client, "at"))

    assert found[0] == "0101"
    assert found.index("010129900000") < found.index("010200")


def test_a_typo_finds_similar_results(client, published):
    body = search(client, "kahbe")

    assert body["similar"] is True
    assert set(codes(body)) == {"09", "0902", "090210000000"}


@pytest.mark.parametrize(
    ("query", "expected"),
    [("0902 çay", ["0902", "090210000000"]), ("0101.29 inek", ["010129100000"])],
)
def test_words_are_searched_within_a_leading_code(client, published, query, expected):
    body = search(client, query)

    assert codes(body) == expected
    assert body["similar"] is False


def test_a_typo_within_a_leading_code_stays_within_it(client, published):
    body = search(client, "0101 eşekker")

    assert body["similar"] is True
    assert codes(body)
    assert all(code.startswith("0101") for code in codes(body))


def test_a_leading_number_can_be_part_of_a_goods_name(client, tmp_path):
    publish_synthetic(tree=renamed_tree(tmp_path, "1000 cc motorlar"))

    # The section by its name, then everything under it by the path.
    assert codes(search(client, "1000 cc motorlar"))[0] == "1"
    # Another number is not a typo of this one.
    assert search(client, "2000 cc motorlar")["count"] == 0


def test_a_wrong_code_has_no_similar_results(client, published):
    body = search(client, "0101.29.10.00.01")

    assert (body["count"], body["similar"]) == (0, False)


def test_similar_results_are_paged(client, published):
    first = search(client, "boş fasılx")
    second = search(client, "boş fasılx", page=2)

    assert first["similar"] is second["similar"] is True
    assert first["count"] == second["count"] > 40
    assert not set(codes(first)) & set(codes(second))


def test_a_page_past_the_end_stays_the_same_search(client, published):
    body = search(client, "boş fasıl", page=5000)

    assert body["count"] > 40
    assert (body["similar"], body["results"]) == (False, [])


def test_sections_are_found_by_name_and_identified_by_number(client, published):
    first = search(client, "sentetik kâğıt hamuru")["results"][0]

    assert first == {
        "code": "10",
        "level": "section",
        "name": "Sentetik kâğıt hamuru",
        "path": "",
        "edition": 2026,
    }


def test_results_are_paged_by_twenty(client, published):
    first = search(client, "boş fasıl")
    second = search(client, "boş fasıl", page=2)

    assert first["count"] == second["count"] > 40
    assert (second["page"], second["page_size"]) == (2, 20)
    assert len(codes(first)) == len(codes(second)) == 20
    assert codes(first) == sorted(codes(first))
    assert max(codes(first)) < min(codes(second))


@pytest.mark.parametrize("query", ["", "   ", "-", "..", "?!", "zzzz"])
def test_nothing_to_find(client, published, query):
    assert search(client, query)["count"] == 0


@pytest.mark.parametrize(
    "params",
    [{"q": "at", "page": 0}, {"q": "at", "page": 5001}, {"q": "a" * 201}],
)
def test_out_of_range_parameters_are_rejected(client, published, params):
    response = client.get("/api/v1/search/", params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "validation_error"


def test_search_is_not_cached(client, published):
    response = client.get("/api/v1/search/", {"q": "at"})

    assert "ETag" not in response
    assert "Cache-Control" not in response


def test_without_elasticsearch_search_is_unavailable(client, published, settings):
    settings.ELASTICSEARCH_URL = NO_ELASTICSEARCH

    response = client.get("/api/v1/search/", {"q": "at"})

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json() == {
        "code": "search_unavailable",
        "message": "Arama şu anda kullanılamıyor.",
        "details": None,
    }
    assert client.get("/api/v1/nodes/01/").status_code == HTTPStatus.OK


def test_before_the_first_publish_search_is_unavailable(client):
    load_synthetic()

    response = client.get("/api/v1/search/", {"q": "at"})

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE


def test_publish_and_rollback_move_the_search_index(client, tmp_path):
    publish_synthetic()
    publish_synthetic(2027, renamed_tree(tmp_path, "Yenilenen bölüm"))

    new = search(client, "yenilenen")["results"][0]
    assert (new["name"], new["edition"]) == ("Yenilenen bölüm", 2027)
    assert {r["edition"] for r in search(client, "at")["results"]} == {2027}

    call_command("publish_edition", 2026)

    assert search(client, "yenilenen")["count"] == 0
    assert {r["edition"] for r in search(client, "at")["results"]} == {2026}


def test_publish_is_cancelled_if_the_index_cannot_be_built(
    client,
    settings,
):
    publish_synthetic()
    load_synthetic(2027)
    working = settings.ELASTICSEARCH_URL
    settings.ELASTICSEARCH_URL = NO_ELASTICSEARCH

    with pytest.raises(CommandError, match="Arama indeksi kurulamadı"):
        call_command("publish_edition", 2027)

    settings.ELASTICSEARCH_URL = working
    assert Edition.objects.get(is_current=True).year == 2026
    assert Edition.objects.get(year=2027).published_at is None
    assert client.get("/api/v1/sections/").json()["edition"] == 2026
    assert {r["edition"] for r in search(client, "at")["results"]} == {2026}


def test_old_indexes_of_a_year_do_not_pile_up(es, settings):
    publish_synthetic()
    for _ in range(3):
        call_command("publish_edition", 2026)

    indexes = es.indices.get(index=f"{settings.SEARCH_INDEX_PREFIX}-2026-*")
    assert len(indexes) <= 2


GOODS = [
    "Taze domatesler",
    "Bisikletler",
    "Buzdolapları",
    "Ayakkabılar",
    "Zeytinyağı",
    "Pamuk iplikleri",
    "Elektrikli çamaşır makineleri",
    "Güneş gözlükleri",
    "Ahşap mobilyalar",
    "Bal",
]


def goods_tree(tmp_path):
    """The synthetic tree, with everyday goods names on some empty chapters."""
    document = json.loads(TREE.read_text())
    names = iter(GOODS)

    def rename(value):
        if isinstance(value, dict):
            data = value.get("data", {})
            if data.get("name", "").startswith("Sentetik boş fasıl"):
                data["name"] = next(names, data["name"])
            value = list(value.values())
        if isinstance(value, list):
            for item in value:
                rename(item)

    rename(document)
    path = tmp_path / "tree.json"
    path.write_text(json.dumps(document))
    return path


@pytest.mark.parametrize(
    ("query", "name", "similar"),
    [
        ("domat", "Taze domatesler", False),
        ("domates", "Taze domatesler", False),
        ("bisik", "Bisikletler", False),
        ("zeytiny", "Zeytinyağı", False),
        ("pamuk ipl", "Pamuk iplikleri", False),
        # The stemmer does not join "makinesi" and "makineleri".
        ("çamaşır makinesi", "Elektrikli çamaşır makineleri", True),
        ("gunes gozlu", "Güneş gözlükleri", False),
        ("bal", "Bal", False),
        ("domatez", "Taze domatesler", True),
        ("bisiklat", "Bisikletler", True),
        ("pamk", "Pamuk iplikleri", True),
        ("mobliya", "Ahşap mobilyalar", True),
        # The stem changes: "buzdolap" to "buzdolabı".
        ("buzdolabı", "Buzdolapları", None),
        ("ayakabı", "Ayakkabılar", None),
    ],
)
def test_everyday_goods_names(client, tmp_path, query, name, similar):
    publish_synthetic(tree=goods_tree(tmp_path))

    body = search(client, query)

    assert body["count"]
    assert body["results"][0]["name"] == name
    if similar is not None:
        assert body["similar"] is similar
