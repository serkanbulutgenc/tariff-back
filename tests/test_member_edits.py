"""Hand-edited Ülke membership (tariff-infra#182, ADR 0007)."""

from http import HTTPStatus

import pytest
from django.core.management import call_command

from apps.tariff.models import Correction
from apps.tariff.models import Edition
from apps.tariff.models import MembershipEdit
from tests.synthetic import TREE

from .test_item_edits import _frozen_clock  # noqa: F401 -- fixtures
from .test_item_edits import _on  # noqa: F401
from .test_item_edits import admin  # noqa: F401
from .test_item_edits import rebuilds  # noqa: F401
from .test_item_edits import secret  # noqa: F401
from .test_origin_members import AB_ONLY
from .test_origin_members import GTIP
from .test_origin_members import draft  # noqa: F401
from .test_origin_members import files  # noqa: F401
from .test_origin_members import load_members
from .test_origin_members import load_rates
from .test_origin_members import members_of
from .test_origin_members import only
from .test_origin_members import publish
from .test_yonetim import now_code

pytestmark = pytest.mark.django_db

BASE = "/api/v1/yonetim/tarife/uyelik/"


def url(group="AB", year=2026, tail=""):
    return f"{BASE}{year}/grup/{tail}?group={group}"


def read(client, token, group="AB", year=2026):
    response = client.get(url(group, year), HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def notes(body):
    return {m["country"]: m["note"] for m in body["members"]}


def patch(client, token, members, group="AB", year=2026, **extra):
    return client.patch(
        url(group, year),
        {"members": members, **extra},
        content_type="application/json",
        HTTP_X_SESSION_TOKEN=token,
    )


def save(client, token, members, **kwargs):
    response = patch(client, token, members, **kwargs)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def history(client, token, group="AB"):
    response = client.get(url(group, tail="gecmis/"), HTTP_X_SESSION_TOKEN=token)
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()["results"]


ADD_IT = {"country": "IT", "note": "yeni"}
DROP_DE = {"country": "DE", "member": False}
NOTE_FR = {"country": "FR", "note": "Tekstil hariç."}


@pytest.fixture
def loaded(draft, files):  # noqa: F811
    path = files()
    load_rates(path)
    return path


def test_add_remove_and_note_are_saved_with_their_record(client, admin, loaded):  # noqa: F811
    body = save(client, admin, [ADD_IT, DROP_DE, NOTE_FR])

    assert notes(body) == {"FR": "Tekstil hariç.", "IT": "yeni"}
    assert all(member["by_hand"] for member in body["members"])
    assert {(e["country"], e["old"], e["new"]) for e in history(client, admin)} == {
        ("IT", "", "Üye, not: yeni"),
        ("DE", "Üye", ""),
        ("FR", "Üye", "Üye, not: Tekstil hariç."),
    }
    assert history(client, admin)[0]["by"]


def reload_with_members(path):
    load_members(path.with_name("members.csv"))


@pytest.mark.parametrize("reload", [reload_with_members, load_rates])
def test_hand_edits_survive_a_reload(client, admin, loaded, reload):  # noqa: F811
    save(client, admin, [ADD_IT, DROP_DE, NOTE_FR])

    reload(loaded)

    assert notes(read(client, admin)) == {"FR": "Tekstil hariç.", "IT": "yeni"}


def test_the_dry_run_lists_where_the_file_differs(client, admin, loaded, capsys):  # noqa: F811
    save(client, admin, [{"country": "IT"}, DROP_DE, NOTE_FR])
    capsys.readouterr()

    load_members(loaded.with_name("members.csv"), dry_run=True)

    out = capsys.readouterr().out
    assert "AB DE: dosyada Üye, elle kaldırılmış" in out
    assert "AB IT: dosyada yok, elle Üye" in out
    assert "AB FR: dosyada Üye, elle Üye, not: Tekstil hariç." in out
    assert "AB: 2" in out
    assert Correction.objects.count() == 3


def test_a_file_that_agrees_is_not_reported(client, admin, loaded, capsys):  # noqa: F811
    save(client, admin, [DROP_DE])
    capsys.readouterr()

    load_members(only(loaded, "group,country,note\nAB,FR,\n"), dry_run=True)

    assert "elle" not in capsys.readouterr().out


def test_a_removed_ulke_can_be_added_again(client, admin, loaded):  # noqa: F811
    save(client, admin, [DROP_DE])
    save(client, admin, [{"country": "DE"}])

    reload_with_members(loaded)

    assert "DE" in notes(read(client, admin))


def test_a_group_filled_by_hand_is_not_reported_empty(
    client,
    admin,  # noqa: F811
    files,  # noqa: F811
    draft,  # noqa: F811
    capsys,
):
    load_rates(files(members=None))
    save(client, admin, [{"country": "BD"}], group="EAGU")
    capsys.readouterr()

    load_members(only(files(members=None), AB_ONLY))

    assert "EAGU: hiç üyesi yok." not in capsys.readouterr().out


def test_an_edit_of_a_group_that_is_gone_is_reported(client, admin, loaded, capsys):  # noqa: F811
    save(client, admin, [{"country": "US"}], group="EAGU")
    groups = loaded.with_name("groups.csv")
    lines = groups.read_text(encoding="utf-8").splitlines()
    groups.write_text(
        "\n".join(line for line in lines if not line.startswith("EAGU,")) + "\n",
        encoding="utf-8",
    )
    rates = loaded.read_text(encoding="utf-8").splitlines()
    loaded.write_text(
        "\n".join(line for line in rates if ",EAGU," not in line) + "\n",
        encoding="utf-8",
    )
    only(loaded, AB_ONLY)
    capsys.readouterr()

    load_rates(loaded)

    out = capsys.readouterr().out
    assert "düzeltme uygulanmadı" in out
    assert "EAGU US" in out
    assert MembershipEdit.objects.filter(group_code="EAGU").exists()


def test_the_current_edition_asks_one_code_and_changes_the_tag(
    client,
    admin,  # noqa: F811
    secret,  # noqa: F811
    loaded,
):
    publish()
    page = f"/api/v1/nodes/{GTIP}/"
    tag = client.get(page)["ETag"]

    for code, error in (("", "code_required"), ("000000", "bad_code")):
        response = patch(client, admin, [ADD_IT, DROP_DE], totp=code)
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert response.json()["code"] == error
    assert client.get(page)["ETag"] == tag
    assert not MembershipEdit.objects.exists()

    save(client, admin, [ADD_IT, DROP_DE], totp=now_code(secret, 1))

    assert client.get(page)["ETag"] != tag
    assert members_of(client)["AB"] == ["FR", "IT"]


def test_saving_what_is_already_so_changes_nothing(client, admin, loaded):  # noqa: F811
    publish()
    revision = Edition.objects.get().items_revision

    save(client, admin, [{"country": "DE"}, {"country": "US", "member": False}])

    assert Edition.objects.get().items_revision == revision
    assert not MembershipEdit.objects.exists()
    assert not Correction.objects.exists()


def test_an_earlier_published_edition_is_read_only(client, admin, files):  # noqa: F811
    for year in (2025, 2026):
        call_command("import_tariff", str(TREE), edition=year)
        call_command("import_rates", str(files()), edition=year)
        call_command("publish_edition", year)

    response = patch(client, admin, [ADD_IT], year=2025)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "edition_read_only"
    assert read(client, admin, year=2025)["editable"] is False


@pytest.mark.parametrize(
    ("group", "members", "status", "code"),
    [
        ("DU", [ADD_IT], HTTPStatus.UNPROCESSABLE_ENTITY, "general_group"),
        ("YOK", [ADD_IT], HTTPStatus.NOT_FOUND, "group_not_found"),
        ("AB", [{"country": "ZZ"}], HTTPStatus.UNPROCESSABLE_ENTITY, "unknown_country"),
        (
            "AB",
            [ADD_IT, ADD_IT],
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "duplicate_country",
        ),
    ],
)
def test_bad_requests(client, admin, loaded, group, members, status, code):  # noqa: F811, PLR0913, PLR0917
    response = patch(client, admin, members, group=group)

    assert (response.status_code, response.json()["code"]) == (status, code)
    assert not MembershipEdit.objects.exists()


def test_the_overview_leaves_out_du(client, admin, loaded):  # noqa: F811
    body = client.get(f"{BASE}2026/", HTTP_X_SESSION_TOKEN=admin).json()

    assert {g["code"]: g["members"] for g in body["groups"]} == {"AB": 2, "EAGU": 1}
    assert {"code": "DE", "name": "Almanya"} in body["countries"]


def test_no_one_but_a_yonetici_sees_it(client, loaded):
    for response in (
        client.get(f"{BASE}2026/"),
        client.get(url()),
        client.patch(url(), {"members": []}, content_type="application/json"),
        client.get(url(tail="gecmis/")),
    ):
        assert response.status_code == HTTPStatus.NOT_FOUND
