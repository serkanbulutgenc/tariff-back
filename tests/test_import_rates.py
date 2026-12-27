"""Every rule of the rates import, the publish guard and what the API then shows."""

from http import HTTPStatus

import pytest
from django.core.management import CommandError
from django.core.management import call_command

from apps.tariff.models import OriginGroup
from apps.tariff.models import Rate
from tests.synthetic import GROUPS
from tests.synthetic import RATES
from tests.synthetic import TREE
from tests.synthetic import load_synthetic
from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db

RATES_TEXT = RATES.read_text(encoding="utf-8")
GROUPS_TEXT = GROUPS.read_text(encoding="utf-8")


@pytest.fixture
def draft():
    call_command("import_tariff", str(TREE), edition=2026)


@pytest.fixture
def files(tmp_path):
    """Write a rates.csv and groups.csv pair; return the path of rates.csv."""

    def write(rates=RATES_TEXT, groups=GROUPS_TEXT):
        (tmp_path / "groups.csv").write_text(groups, encoding="utf-8")
        path = tmp_path / "rates.csv"
        path.write_text(rates, encoding="utf-8")
        return path

    return write


def load(path=RATES, **options):
    call_command("import_rates", str(path), edition=2026, **options)


def replaced(text, old, new):
    assert old in text
    return text.replace(old, new, 1)


def rejected(path, message, **options):
    with pytest.raises(CommandError) as raised:
        load(path, **options)
    assert message in str(raised.value)
    assert not Rate.objects.exists()
    assert not OriginGroup.objects.exists()
    return str(raised.value)


def test_import_reports_counts(draft, capsys):
    load()

    out = capsys.readouterr().out
    assert "DU (Diğer Ülkeler): 8 GTİP, 7 hesaplanabilir, 1 hesaplanamaz" in out
    assert "EAGU (En az gelişmiş ülkeler): 4 GTİP, 2 hesaplanabilir, 2" in out
    assert "GTİP: 8; hesaplanabilir: 6, kısmen: 1, hesaplanamaz: 1" in out
    assert "Uyarı" not in out
    assert Rate.objects.count() == 19


def test_dry_run_writes_nothing(draft, capsys):
    load(dry_run=True)

    assert "hiçbir şey yazılmadı" in capsys.readouterr().out
    assert not Rate.objects.exists()
    assert not OriginGroup.objects.exists()


def test_importing_again_replaces(draft, files):
    load()

    load(files(rates=replaced(RATES_TEXT, "true,10,", "true,11,")))

    assert Rate.objects.count() == 19
    assert OriginGroup.objects.count() == 3


def test_a_rejected_import_keeps_the_previous_one(draft, files):
    load()

    with pytest.raises(CommandError):
        load(files(rates=replaced(RATES_TEXT, "true,10,", "true,101,")))

    assert Rate.objects.count() == 19


def test_groups_option(draft, files, tmp_path):
    path = files()
    elsewhere = tmp_path / "g.csv"
    (tmp_path / "groups.csv").rename(elsewhere)

    load(path, groups=elsewhere)

    assert OriginGroup.objects.count() == 3


def test_an_unused_group_is_a_warning(draft, files, capsys):
    load(files(groups=GROUPS_TEXT + "EFTA,EFTA,,4\n"))

    assert "EFTA: hiçbir oran satırında yok." in capsys.readouterr().out
    assert OriginGroup.objects.count() == 4


def test_the_tree_comes_first():
    rejected(RATES, "import_tariff")


def test_a_published_edition_is_read_only():
    publish_synthetic()

    with pytest.raises(CommandError, match="salt okunur"):
        load()


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        pytest.param(
            "010121000000,DU",
            "010129,DU",
            "rates.csv satır 2: ağaçta GTİP yaprağı olmayan Kod: '010129'",
            id="code-is-not-a-gtip",
        ),
        pytest.param(
            "010121000000,AB",
            "999999999999,AB",
            "ağaçta GTİP yaprağı olmayan Kod",
            id="code-not-in-the-tree",
        ),
        pytest.param(
            "010121000000,AB",
            "010121000000,DU",
            "rates.csv satır 3: tekrar eden (Kod, grup)",
            id="duplicate",
        ),
        pytest.param(
            "010121000000,AB",
            "010121000000,XX",
            "bilinmeyen Menşe Grubu: 'XX'",
            id="unknown-group",
        ),
        pytest.param(
            "010900000000,DU,true,0,,\n",
            "",
            "010900000000: DU satırı yok",
            id="no-du-row",
        ),
        pytest.param("DU,true,10", "DU,evet,10", "'calculable'", id="not-a-boolean"),
        pytest.param("true,10,,", "true,,x,", "'rate' zorunlu", id="rate-missing"),
        pytest.param("true,10,", "true,100.5,", "'rate' 0-100", id="rate-over-100"),
        pytest.param("true,10,", "true,-1,", "'rate' 0-100", id="rate-negative"),
        pytest.param("true,10,", "true,1.2345,", "'rate' 0-100", id="rate-decimals"),
        pytest.param("true,10,", 'true,"1,5",', "'rate' 0-100", id="decimal-comma"),
        pytest.param(
            "false,,30 (1)",
            "false,30,30 (1)",
            "'rate' boş olmalı",
            id="rate-on-non-calculable",
        ),
        pytest.param("false,,30 (1)", "false,,", "'raw' zorunlu", id="raw-missing"),
        pytest.param("true,15,,4", "true,15,,x", "'emy_rate' 0-100", id="bad-emy"),
        pytest.param("true,10,,", "true,10,", "sütun sayısı", id="short-row"),
        pytest.param("emy_rate", "emy", "başlık satırı", id="header"),
    ],
)
def test_rejected_rates(draft, files, old, new, message):
    rejected(files(rates=replaced(RATES_TEXT, old, new)), message)


@pytest.mark.parametrize(
    ("groups", "message"),
    [
        pytest.param(
            replaced(GROUPS_TEXT, "DU,", "DIGER,"),
            "'DU' grubu yok",
            id="no-du",
        ),
        pytest.param(
            GROUPS_TEXT + "AB,Yine,,4\n",
            "groups.csv satır 5: tekrar eden grup",
            id="duplicate",
        ),
        pytest.param(GROUPS_TEXT + ",Adsız,,4\n", "'code' zorunlu", id="no-code"),
        pytest.param(GROUPS_TEXT + "X,,,4\n", "'name' zorunlu", id="no-name"),
        pytest.param(GROUPS_TEXT + "X,Ad,,son\n", "'order'", id="bad-order"),
        pytest.param(GROUPS_TEXT + "X,Ad,,99999\n", "'order'", id="huge-order"),
        pytest.param(GROUPS_TEXT + f"{'X' * 21},Ad,,4\n", "'code' en çok", id="long"),
        pytest.param("kod,ad\n", "başlık satırı", id="header"),
    ],
)
def test_rejected_groups(draft, files, groups, message):
    rejected(files(groups=groups), message)


@pytest.mark.parametrize("content", [None, b"code,group\n\xff\xfe\n"])
def test_an_unreadable_file(draft, files, content):
    path = files()
    if content is None:
        path.unlink()
    else:
        path.write_bytes(content)

    rejected(path, "Dosya okunamadı")


def publish_rejected(year=2026):
    with pytest.raises(CommandError, match="import_rates"):
        call_command("publish_edition", year)


def test_publishing_needs_rates(draft, client):
    publish_rejected()

    response = client.get("/api/v1/sections/")
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE


def test_a_rejected_publish_keeps_the_current_edition(client):
    publish_synthetic(2026)
    call_command("import_tariff", str(TREE), edition=2027)

    publish_rejected(2027)

    assert client.get("/api/v1/sections/").json()["edition"] == 2026


def test_importing_the_tree_again_needs_the_rates_again():
    load_synthetic()
    call_command("import_tariff", str(TREE), edition=2026)

    assert not Rate.objects.exists()
    publish_rejected()


def rates_of(client, code):
    return client.get(f"/api/v1/nodes/{code}/").json()["rates"]


def test_a_gtip_has_rates_in_group_order(client):
    publish_synthetic()

    rates = rates_of(client, "010130000000")

    assert [r["group"]["code"] for r in rates] == ["DU", "AB", "EAGU"]
    assert rates[0] == {
        "group": {
            "code": "DU",
            "name": "Diğer Ülkeler",
            "description": "Listede ayrıca sayılmayan bütün ülkeler; genel oran.",
        },
        "calculable": True,
        "rate": "12.5",
        "raw": None,
        "emy_rate": None,
        "members": [],
    }
    assert rates[2]["calculable"] is False
    assert rates[2]["rate"] is None
    assert rates[2]["raw"] == "T1 + 5, en çok 12.5"


@pytest.mark.parametrize(
    ("code", "rate", "emy_rate"),
    [("090210000000", "45", "7.5"), ("010900000000", "0", None)],
)
def test_rate_text(client, code, rate, emy_rate):
    publish_synthetic()

    du = rates_of(client, code)[0]

    assert (du["rate"], du["emy_rate"]) == (rate, emy_rate)


def test_only_a_gtip_has_rates(client):
    publish_synthetic()

    assert "rates" not in client.get("/api/v1/nodes/0101/").json()


def test_each_edition_shows_its_own_rates(client, files):
    publish_synthetic(2026)
    call_command("import_tariff", str(TREE), edition=2027)
    path = files(rates=replaced(RATES_TEXT, "true,10,", "true,11,"))
    call_command("import_rates", str(path), edition=2027)
    assert rates_of(client, "010121000000")[0]["rate"] == "10"

    call_command("publish_edition", 2027)

    assert rates_of(client, "010121000000")[0]["rate"] == "11"


def test_meta(client, settings):
    publish_synthetic()

    body = client.get("/api/v1/meta/").json()

    assert body == {
        "edition": 2026,
        "disclaimer": settings.DISCLAIMER,
        "kdv_rates": ["1", "10", "20"],
        "default_kdv_rate": "20",
    }
    assert "bağlayıcı değildir" in body["disclaimer"]


def test_meta_tag_follows_the_configuration(client, settings):
    publish_synthetic()
    etag = client.get("/api/v1/meta/")["ETag"]
    settings.DISCLAIMER = "Yeni uyarı"

    response = client.get("/api/v1/meta/", headers={"if-none-match": etag})

    assert response.status_code == HTTPStatus.OK


def test_meta_before_anything_is_published(client):
    response = client.get("/api/v1/meta/")

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json()["code"] == "data_unavailable"
