"""Ülke membership of the Menşe Grubu: the loads and what the API then shows."""

import csv
from http import HTTPStatus
from pathlib import Path

import pytest
from django.core.management import CommandError
from django.core.management import call_command

from tests.synthetic import GROUPS
from tests.synthetic import RATES
from tests.synthetic import TREE

pytestmark = pytest.mark.django_db

GTIP = "010121000000"
# AB holds Germany and France; EAGU is left empty on purpose in some tests.
MEMBERS_TEXT = """group,country,note
AB,DE,
AB,FR,
EAGU,BD,"Bazı sektörler hariç."
"""


@pytest.fixture
def files(tmp_path):
    """Write rates.csv, groups.csv and members.csv; return the rates path."""

    def write(members=MEMBERS_TEXT):
        groups = GROUPS.read_text(encoding="utf-8")
        (tmp_path / "groups.csv").write_text(groups, encoding="utf-8")
        if members is not None:
            (tmp_path / "members.csv").write_text(members, encoding="utf-8")
        path = tmp_path / "rates.csv"
        path.write_text(RATES.read_text(encoding="utf-8"), encoding="utf-8")
        return path

    return write


@pytest.fixture
def draft():
    call_command("import_tariff", str(TREE), edition=2026)


def load_rates(path, **options):
    call_command("import_rates", str(path), edition=2026, **options)


def publish():
    call_command("publish_edition", 2026)


def members_of(client, code=GTIP):
    """Country codes of each rate group on the GTİP page."""
    body = client.get(f"/api/v1/nodes/{code}/").json()
    return {
        rate["group"]["code"]: [m["country"] for m in rate["members"]]
        for rate in body["rates"]
    }


def test_members_loaded_with_the_rates_show_on_the_gtip(client, draft, files):
    load_rates(files())
    publish()

    body = client.get(f"/api/v1/nodes/{GTIP}/").json()

    assert body["has_membership"] is True
    members = {r["group"]["code"]: r["members"] for r in body["rates"]}
    assert members["DU"] == []
    assert members["AB"] == [
        {"country": "DE", "note": None},
        {"country": "FR", "note": None},
    ]


def load_members(path, year=2026, **options):
    call_command("import_members", str(path), edition=year, **options)


def only(path, members):
    """Rewrite members.csv next to ``path``; return it."""
    file = path.with_name("members.csv")
    file.write_text(members, encoding="utf-8")
    return file


AB_ONLY = "group,country,note\nAB,IT,\n"


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("AB,ZZ,", "bilinmeyen Ülke kodu: 'ZZ'"),
        ("YOK,DE,", "bilinmeyen Menşe Grubu: 'YOK'"),
        ("AB,DE,", "tekrar eden (grup, Ülke): AB, DE"),
        ("DU,US,", "'DU' grubunun üye listesi yoktur"),
    ],
)
def test_a_bad_row_rejects_the_whole_load(client, draft, files, row, message):
    with pytest.raises(CommandError) as raised:
        load_rates(files(MEMBERS_TEXT + row + "\n"))

    assert message in str(raised.value)
    assert "members.csv satır 5" in str(raised.value)
    # The rates that came with it are not written either.
    with pytest.raises(CommandError, match="oranları yüklenmemiş"):
        publish()


def test_a_group_without_members_only_warns(client, draft, files, capsys):
    load_rates(files("group,country,note\nAB,DE,\n"))

    out = capsys.readouterr().out
    assert "EAGU: hiç üyesi yok." in out
    assert "DU: hiç üyesi yok." not in out


def test_the_note_is_served(client, draft, files):
    load_rates(files())
    publish()

    rates = client.get(f"/api/v1/nodes/{GTIP}/").json()["rates"]

    eagu = next(r for r in rates if r["group"]["code"] == "EAGU")
    assert eagu["members"] == [{"country": "BD", "note": "Bazı sektörler hariç."}]


def test_an_edition_without_membership_says_so(client, draft, files):
    load_rates(files(members=None))
    publish()

    body = client.get(f"/api/v1/nodes/{GTIP}/").json()

    assert body["has_membership"] is False
    assert members_of(client) == {"DU": [], "AB": [], "EAGU": []}


def test_loading_rates_without_members_keeps_the_membership(client, draft, files):
    path = files()
    load_rates(path)
    path.with_name("members.csv").unlink()

    load_rates(path)
    publish()

    assert members_of(client)["AB"] == ["DE", "FR"]


def test_members_alone_into_the_current_edition(client, draft, files):
    path = files()
    load_rates(path)
    publish()
    url = f"/api/v1/nodes/{GTIP}/"
    before = client.get(url)

    load_members(only(path, AB_ONLY))
    after = client.get(url, HTTP_IF_NONE_MATCH=before["ETag"])

    assert after.status_code == HTTPStatus.OK
    assert members_of(client) == {"DU": [], "AB": ["IT"], "EAGU": []}
    old, new = before.json(), after.json()
    for body in (old, new):
        for rate in body["rates"]:
            del rate["members"]
    assert new == old


def test_a_dry_run_writes_nothing(client, draft, files, capsys):
    path = files()
    load_rates(path)
    publish()

    load_members(only(path, AB_ONLY), dry_run=True)

    assert "hiçbir şey yazılmadı" in capsys.readouterr().out
    assert members_of(client)["AB"] == ["DE", "FR"]


def test_an_earlier_published_edition_is_read_only(files):
    for year in (2025, 2026):
        call_command("import_tariff", str(TREE), edition=year)
        call_command("import_rates", str(files(members=None)), edition=year)
        call_command("publish_edition", year)

    with pytest.raises(CommandError, match="2025 Cetvel Sürümü salt okunurdur"):
        load_members(only(files(members=None), AB_ONLY), year=2025)


def test_every_country_is_listed(client, draft, files):
    load_rates(files())
    publish()
    path = Path(__file__).parent.parent / "apps" / "tariff" / "countries.csv"
    with path.open(encoding="utf-8", newline="") as file:
        expected = list(csv.DictReader(file))

    countries = client.get("/api/v1/countries/").json()["countries"]

    # The 249 codes of ISO 3166-1, and Kosovo.
    assert len(countries) == 250
    assert countries == expected
    assert {"code": "XK", "name": "Kosova"} in countries
    assert {"code": "DE", "name": "Almanya"} in countries


def test_a_response_cached_before_the_ulke_fields_is_sent_again(client, draft, files):
    load_rates(files())
    publish()
    url = f"/api/v1/nodes/{GTIP}/"
    tag = client.get(url)["ETag"]
    old_tag = tag.replace("-members", "")

    response = client.get(url, HTTP_IF_NONE_MATCH=old_tag)

    assert old_tag != tag
    assert response.status_code == HTTPStatus.OK
