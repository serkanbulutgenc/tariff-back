from http import HTTPStatus

import pytest

from tests.synthetic import TREE
from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db

# DU rates in the synthetic package.
PLAIN = "010121000000"  # 10 %
WITH_EMY = "090210000000"  # 45 %, EMY 7.5 %
PARTLY = "010130000000"  # DU 12.5 %, EAGU not calculable
NOT_CALCULABLE = "010129900000"  # no calculable group


@pytest.fixture
def published():
    publish_synthetic()


def calculate(client, **changes):
    body = {
        "code": PLAIN,
        "group": "DU",
        "cif": "1000",
        "kdv_rate": "20",
        "igv_rate": "0",
    } | changes
    return client.post("/api/v1/calculate/", body, content_type="application/json")


def amounts(body):
    return {line["key"]: line["amount"] for line in body["lines"]}


@pytest.mark.parametrize(
    ("request_body", "expected"),
    [
        # cif, gv, igv, kdv_base, kdv, total_tax, total_cost
        (
            {"cif": "1000"},
            ("1000.00", "100.00", "0.00", "1100.00", "220.00", "320.00", "1320.00"),
        ),
        (
            {"cif": "1000", "igv_rate": "5", "kdv_rate": "10"},
            ("1000.00", "100.00", "50.00", "1150.00", "115.00", "265.00", "1265.00"),
        ),
        # Half a kuruş rounds up: GV is 0.005, KDV on 0.06 is 0.012.
        (
            {"cif": "0.05"},
            ("0.05", "0.01", "0.00", "0.06", "0.01", "0.02", "0.07"),
        ),
        # Totals add the rounded lines: 0.005 + 0.005 is 0.02, not 0.01.
        (
            {"cif": "0.05", "igv_rate": "10", "kdv_rate": "1"},
            ("0.05", "0.01", "0.01", "0.07", "0.00", "0.02", "0.07"),
        ),
        (
            {"cif": "1234.56", "code": PARTLY, "igv_rate": "2.5"},
            (
                "1234.56",
                "154.32",
                "30.86",
                "1419.74",
                "283.95",
                "469.13",
                "1703.69",
            ),
        ),
        (
            {"cif": "1000", "group": "AB"},
            ("1000.00", "0.00", "0.00", "1000.00", "200.00", "200.00", "1200.00"),
        ),
    ],
)
def test_formula_and_rounding(client, published, request_body, expected):
    response = calculate(client, **request_body)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    keys = ("cif", "gv", "igv", "kdv_base", "kdv", "total_tax", "total_cost")
    assert tuple(amounts(body)[key] for key in keys) == expected


def test_every_line_names_its_source(client, published, settings):
    body = calculate(client, igv_rate="5.0").json()

    assert body["edition"] == 2026
    assert body["disclaimer"] == settings.DISCLAIMER
    assert body["calculable"] is True
    assert body["raw"] is None
    assert [(line["key"], line["rate"], line["source"]) for line in body["lines"]] == [
        ("cif", None, "input"),
        ("gv", "10", "data"),
        ("igv", "5", "input"),
        ("kdv_base", None, "computed"),
        ("kdv", "20", "selection"),
        ("total_tax", None, "computed"),
        ("total_cost", None, "computed"),
        ("stamp_duty", None, "excluded"),
    ]
    assert [line["label"] for line in body["lines"]] == [
        "CIF değeri",
        "Gümrük Vergisi",
        "İlave Gümrük Vergisi",
        "KDV matrahı",
        "KDV",
        "Toplam vergi",
        "Toplam maliyet",
        "Damga Vergisi",
    ]
    assert body["lines"][-1]["amount"] is None
    assert body["warnings"] == [
        (
            "GTİP'e özel İlave Gümrük Vergisi (İGV) hesaba dahil değildir; "
            "yalnızca girdiğiniz oran kullanılır."
        ),
        "Damga Vergisi ayrıca uygulanır; bu hesaba dahil değildir.",
    ]


def test_emy_is_shown_but_never_added(client, published):
    body = calculate(client, code=WITH_EMY).json()

    emy = next(line for line in body["lines"] if line["key"] == "emy")
    assert emy == {
        "key": "emy",
        "label": "Ek Mali Yükümlülük",
        "rate": "7.5",
        "amount": None,
        "source": "excluded",
    }
    assert amounts(body)["total_tax"] == "740.00"
    assert body["warnings"][0] == "EMY dahil değil; KDV matrahı eksik olabilir."


def test_igv_defaults_to_zero(client, published):
    body = {"code": PLAIN, "group": "DU", "cif": "1000", "kdv_rate": "20"}
    response = client.post(
        "/api/v1/calculate/",
        body,
        content_type="application/json",
    )

    assert amounts(response.json())["igv"] == "0.00"


def test_a_conditional_gtip_is_not_estimated(client, published, settings):
    response = calculate(client, code=NOT_CALCULABLE)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "edition": 2026,
        "disclaimer": settings.DISCLAIMER,
        "calculable": False,
        "raw": "30 (1)",
        "lines": [],
        "warnings": [],
    }


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"cif": "0"}, "cif"),
        ({"cif": "-5"}, "cif"),
        ({"cif": "1.005"}, "cif"),
        ({"cif": "1000000000000000"}, "cif"),
        ({"cif": "NaN"}, "cif"),
        ({"cif": "Infinity"}, "cif"),
        ({"cif": "1e3"}, "cif"),
        ({"cif": "1.000,50"}, "cif"),
        ({"cif": ""}, "cif"),
        ({"igv_rate": "-1"}, "igv_rate"),
        ({"igv_rate": "100.5"}, "igv_rate"),
        ({"igv_rate": "1.2345"}, "igv_rate"),
        ({"kdv_rate": "18"}, "kdv_rate"),
        ({"kdv_rate": "abc"}, "kdv_rate"),
        ({"group": "XX"}, "group"),
        # Not offered: this GTİP has other calculable groups.
        ({"code": PARTLY, "group": "EAGU"}, "group"),
        ({"code": "0101"}, "code"),
    ],
)
def test_invalid_input(client, published, changes, field):
    response = calculate(client, **changes)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert set(body) == {"code", "message", "details"}
    assert body["code"] == "validation_error"
    assert [detail["loc"][-1] for detail in body["details"]] == [field]


def test_unknown_code(client, published):
    response = calculate(client, code="999999999999")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "node_not_found"


def test_before_anything_is_published(client):
    response = calculate(client)

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE


def test_always_the_current_edition(client, published):
    publish_synthetic(2027, TREE)

    response = calculate(client)

    assert response.json()["edition"] == 2027
    assert "Cache-Control" not in response or "max-age" not in response["Cache-Control"]
