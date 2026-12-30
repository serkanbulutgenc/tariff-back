"""Finding the mentions of a text and saying where they lead (tariff-infra#195)."""

import json
from http import HTTPStatus
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.tariff import atiflar
from apps.tariff.models import Edition
from apps.tariff.models import Level
from apps.tariff.models import Node
from apps.yazi.models import Yazi
from tests.synthetic import load_synthetic
from tests.synthetic import publish_synthetic

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "atif_cases.json").read_text("utf-8"),
)
URL = "/api/v1/atiflar/"


@pytest.mark.parametrize("case", CASES, ids=[c["text"] for c in CASES])
def test_shared_cases(case):
    text = case["text"]

    found = [[m.kind, m.value, text[m.start : m.end]] for m in atiflar.find(text)]

    assert found == case["mentions"]


def test_an_escaped_ordinal_dot_does_not_turn_a_link_off():
    found = atiflar.find_in_markdown("39\\. fasılda yer alırlar")

    assert [(m.kind, m.value) for m in found] == [("chapter", "39")]


def test_a_turned_off_number_leaves_the_rest_of_its_list():
    source = "Fasıl &#51;9, 40 ve 28.44"

    found = atiflar.find_in_markdown(source)

    assert [(m.value, source[m.start : m.end]) for m in found] == [
        ("40", "40"),
        ("2844", "28.44"),
    ]


def test_markdown_that_is_not_running_text_is_skipped():
    source = """1. Fasıl hükümleri
`28.44` ve [28.45](/tarife/2845) <https://example.com/10.30>

```
39.01
```
:::accordion{title="Fasıl 39"}
15\\.03, XVI&#46; Bölüm, Fasıl&#32;39 ve 15.04
:::
"""

    assert [m.value for m in atiflar.find_in_markdown(source)] == ["1504"]


@pytest.fixture
def published():
    publish_synthetic()


def resolve(*codes):
    edition = Edition.objects.get(is_current=True)
    return {
        asked: target.code
        for asked, target in atiflar.resolve_codes(edition, codes).items()
    }


@pytest.mark.django_db
def test_exact_then_padded_then_parent(published):
    assert resolve("0101", "010121", "01", "010130") == {
        "0101": "0101",
        "010121": "010121000000",
        "01": "01",
        "010130": "010130000000",
    }
    # Six digits or more fall back to the nearest parent; four never do.
    assert resolve("010199", "0101999999", "0199") == {
        "010199": "0101",
        "0101999999": "0101",
    }


@pytest.mark.django_db
def test_endpoint(client, published):
    body = client.get(URL, {"codes": "010129100000,9999", "sections": "10,21"}).json()

    [target] = body["codes"]
    assert target["asked"] == "010129100000"
    assert target["parents"][0] == "Canlı hayvanlar"
    assert len(target["parents"]) > 2
    assert body["sections"] == [{"no": 10, "name": "Sentetik kâğıt hamuru"}]


@pytest.mark.django_db
def test_endpoint_query_count_does_not_grow_with_the_codes(
    client,
    published,
    django_assert_max_num_queries,
):
    codes = list(
        Node.objects.exclude(level__in=[Level.SECTION, Level.GROUPING]).values_list(
            "code",
            flat=True,
        ),
    )

    with django_assert_max_num_queries(6):
        body = client.get(URL, {"codes": ",".join(codes[:100])}).json()

    assert len(body["codes"]) == len(codes[:100])


@pytest.mark.django_db
def test_endpoint_refuses_too_much(client, published):
    for codes in ("33.04", ",".join(["01"] * 101), "1" * 13):
        response = client.get(URL, {"codes": codes})
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


@pytest.mark.django_db
def test_report_reads_a_draft_and_changes_nothing():
    load_synthetic()
    node = Node.objects.get(code="01")
    node.description_detail = (
        "0101 pozisyonu, 0101.99 ve 99.99; [x](/tarife/0101) 01\\.01"
    )
    node.save(update_fields=["description_detail"])
    official = Node.objects.get(code="10")
    official.description_detail = "39\\. fasılda yer alırlar"
    official.save(update_fields=["description_detail"])
    Yazi.objects.create(slug="deneme", title="Deneme", body="XXI. Bölüm")

    out = StringIO()
    call_command("report_atiflar", year=2026, stdout=out)

    report = out.getvalue()
    assert "Açıklama 01: 99.99" in report
    assert "Yazı deneme: XXI. Bölüm" in report
    assert "Açıklama 01: 0101.99 → 0101" in report
    assert "Açıklama 01: elle bağlantı, bağlantı kapatma" in report
    assert "Açıklama 10: bağlantı" not in report
    node.refresh_from_db()
    assert node.description_by_hand is False
