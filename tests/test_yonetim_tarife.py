"""Uploading, trying and importing the tariff in the panel (tariff-infra#108)."""

import shutil
import subprocess
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError
from django.core.management import call_command
from django.utils import timezone

from apps.jobs.models import Job
from apps.tariff.models import Edition
from apps.yonetim import dumps
from apps.yonetim import tarife
from apps.yonetim import tasks
from apps.yonetim.models import TariffJob
from apps.yonetim.models import TariffUpload
from apps.yonetim.tasks import NO_DUMP
from apps.yonetim.tasks import NO_FILES
from apps.yonetim.tasks import REJECTED
from apps.yonetim.tasks import run_tariff_job
from config.settings import base
from tests.synthetic import GROUPS
from tests.synthetic import RATES
from tests.synthetic import TREE

from .test_yonetim import account
from .test_yonetim import enrol
from .test_yonetim import enter_code
from .test_yonetim import get

pytestmark = pytest.mark.django_db

BASE = "/api/v1/yonetim/tarife/"


@pytest.fixture(autouse=True)
def _on(settings, tmp_path):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    settings.TARIFF_SOURCES = str(tmp_path / "sources")


@pytest.fixture(autouse=True)
def _no_queue(monkeypatch):
    """Nothing goes to Redis; the tests run the task themselves."""
    monkeypatch.setattr(run_tariff_job, "apply_async", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def dump_calls(monkeypatch):
    """The real dump needs pg_dump; the order and the failure are tested here."""
    calls = []

    def fake(label):
        calls.append(label)
        return f"before-{label}.dump"

    monkeypatch.setattr("apps.yonetim.tasks.dump_database", fake)
    return calls


@pytest.fixture
def admin(client):
    return enter_code(client, enrol(account()))


def upload(client, token, **files):
    data = {
        kind: SimpleUploadedFile(f"kullanici-adi-{kind}", content)
        for kind, content in files.items()
    }
    return client.post(f"{BASE}yuklemeler/", data, HTTP_X_SESSION_TOKEN=token)


def synthetic(client, token, *kinds):
    contents = {"tree": TREE, "rates": RATES, "groups": GROUPS}
    response = upload(
        client,
        token,
        **{kind: contents[kind].read_bytes() for kind in kinds},
    )
    assert response.status_code == HTTPStatus.CREATED, response.content
    return response.json()["id"]


def start(  # noqa: PLR0913
    client,
    token,
    upload_id,
    kind,
    year=2026,
    *,
    dry_run,
):
    return client.post(
        f"{BASE}isler/",
        {"upload_id": upload_id, "kind": kind, "year": year, "dry_run": dry_run},
        content_type="application/json",
        HTTP_X_SESSION_TOKEN=token,
    )


def run(  # noqa: PLR0913
    client,
    token,
    upload_id,
    kind,
    year=2026,
    *,
    dry_run,
):
    """Start a job and let the worker take it; return the job as the panel sees it."""
    response = start(client, token, upload_id, kind, year, dry_run=dry_run)
    assert response.status_code == HTTPStatus.CREATED, response.content
    job_id = response.json()["id"]
    run_tariff_job.apply(args=[job_id])
    return get(client, f"{BASE}isler/{job_id}/", token).json()


def tariff_data() -> str:
    """Everything the import could change."""
    from io import StringIO  # noqa: PLC0415

    out = StringIO()
    # The Ülke are there from the migrations on.
    call_command("dumpdata", "tariff", exclude=["tariff.country"], stdout=out)
    return out.getvalue().strip()


def test_upload_is_kept_under_fixed_names_outside_the_public_paths(
    client,
    admin,
    settings,
):
    response = upload(client, admin, tree=b'{"tariffs": []}', rates=b"a,b\n")

    assert response.status_code == HTTPStatus.CREATED
    body = response.json()
    assert (body["tree_size"], body["rates_size"], body["groups_size"]) == (15, 4, None)
    kept = TariffUpload.objects.get(pk=body["id"])
    assert sorted(p.name for p in kept.directory.iterdir()) == [
        "rates.csv",
        "tree.json",
    ]
    sources = Path(settings.TARIFF_SOURCES)
    # The default, which production uses, is not under what is served.
    default = Path(base.TARIFF_SOURCES)
    assert not default.is_relative_to(Path(base.MEDIA_ROOT))
    assert not default.is_relative_to(Path(base.STATIC_ROOT))
    # The client's file name is nowhere.
    assert "kullanici-adi" not in "".join(map(str, sources.rglob("*")))
    assert "kullanici-adi" not in response.content.decode()


def test_the_files_cannot_be_read_back(client, admin):
    upload_id = synthetic(client, admin, "tree")

    for path in (
        f"{BASE}yuklemeler/{upload_id}/",
        f"{BASE}yuklemeler/{upload_id}/tree.json/",
        f"/media/uploads/{upload_id}/tree.json",
    ):
        assert client.get(path, HTTP_X_SESSION_TOKEN=admin).status_code in {
            HTTPStatus.NOT_FOUND,
            HTTPStatus.METHOD_NOT_ALLOWED,
        }


def test_the_limit_is_from_the_real_files():
    # 2026: tree 4.1 MB, rates 3.9 MB, groups 3 KB.
    real = {"tree": 4_143_319, "rates": 3_871_644, "groups": 3_001}
    for kind, size in real.items():
        assert tarife.LIMITS[kind] >= 2 * size
        assert tarife.LIMITS[kind] != 10 * tarife.MB or kind == "rates"


def test_a_file_over_the_limit_is_refused_and_nothing_is_kept(
    client,
    admin,
    monkeypatch,
):
    monkeypatch.setitem(tarife.LIMITS, "rates", 10)

    just_under = upload(client, admin, rates=b"x" * 10)
    over = upload(client, admin, rates=b"x" * 11, tree=b"{}")

    assert just_under.status_code == HTTPStatus.CREATED
    assert over.status_code == HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    assert over.json()["code"] == "file_too_large"
    assert "en çok" in over.json()["message"]
    assert TariffUpload.objects.count() == 1


def test_no_file_and_an_empty_file_are_refused(client, admin):
    nothing = client.post(f"{BASE}yuklemeler/", {}, HTTP_X_SESSION_TOKEN=admin)
    empty = upload(client, admin, tree=b"")

    assert nothing.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert empty.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert not TariffUpload.objects.exists()


def test_only_the_latest_uploads_are_kept(client, admin):
    first = synthetic(client, admin, "tree")
    kept_first = TariffUpload.objects.get(pk=first).directory
    for _ in range(tarife.KEEP_UPLOADS):
        synthetic(client, admin, "tree")

    assert TariffUpload.objects.count() == tarife.KEEP_UPLOADS
    assert not kept_first.exists()


def test_a_dry_run_changes_nothing_and_its_report_is_in_the_panel(client, admin):
    tree = synthetic(client, admin, "tree")
    rates = synthetic(client, admin, "rates", "groups")
    before = tariff_data()

    tried_tree = run(client, admin, tree, "tree", dry_run=True)
    assert tariff_data() == before == "[]"
    call_command("import_tariff", str(TREE), edition=2026)
    before = tariff_data()
    tried_rates = run(client, admin, rates, "rates", dry_run=True)

    assert tariff_data() == before
    assert tried_tree["state"] == tried_rates["state"] == "succeeded"
    assert "hiçbir şey yazılmadı" in tried_tree["report"]
    assert "Menşe Grubu başına" in tried_rates["report"]
    assert tried_tree["dump"] == tried_rates["dump"] == ""


def test_the_flow_loads_the_draft_after_a_dump(client, admin, dump_calls):
    tree = synthetic(client, admin, "tree")
    rates = synthetic(client, admin, "rates", "groups")

    run(client, admin, tree, "tree", dry_run=True)
    imported = run(client, admin, tree, "tree", dry_run=False)
    run(client, admin, rates, "rates", dry_run=True)
    run(client, admin, rates, "rates", dry_run=False)

    assert imported["state"] == "succeeded"
    assert "Taslak Sürüm" in imported["report"]
    assert imported["dump"] == "before-2026-tree.dump"
    assert dump_calls == ["2026-tree", "2026-rates"]
    edition = Edition.objects.get(year=2026)
    assert edition.published_at is None
    assert edition.origin_groups.exists()
    # The same code as the commands: publishing it still works.
    call_command("publish_edition", 2026)


def test_the_dump_is_taken_before_anything_is_written(client, admin, monkeypatch):
    order = []
    monkeypatch.setattr(
        "apps.yonetim.tasks.dump_database",
        lambda label: order.append("dump") or "d.dump",
    )
    real = tasks.load_tree

    def spy(*args, **kwargs):
        order.append("write")
        return real(*args, **kwargs)

    monkeypatch.setattr(tasks, "load_tree", spy)
    tree = synthetic(client, admin, "tree")
    run(client, admin, tree, "tree", dry_run=True)
    order.clear()
    run(client, admin, tree, "tree", dry_run=False)

    assert order == ["dump", "write"]


def test_a_failed_dump_stops_the_import(client, admin, monkeypatch):
    def broken(label):
        raise dumps.DumpError

    monkeypatch.setattr("apps.yonetim.tasks.dump_database", broken)
    tree = synthetic(client, admin, "tree")
    run(client, admin, tree, "tree", dry_run=True)

    failed = run(client, admin, tree, "tree", dry_run=False)

    assert failed["state"] == "failed"
    assert failed["error"] == NO_DUMP
    assert tariff_data() == "[]"


def test_a_rejected_file_fails_with_the_whole_report(client, admin):
    bad = upload(client, admin, tree=b'{"tariffs": "yok"}')
    assert bad.status_code == HTTPStatus.CREATED

    failed = run(client, admin, bad.json()["id"], "tree", dry_run=True)

    assert failed["state"] == "failed"
    assert failed["error"] == REJECTED
    assert failed["report"].startswith("Import reddedildi")
    assert "tariffs" in failed["report"]
    assert tariff_data() == "[]"


def test_a_real_import_needs_a_dry_run_of_the_same_files_and_year(client, admin):
    tree = synthetic(client, admin, "tree")
    other = synthetic(client, admin, "tree")

    def refused(upload_id, year=2026):
        response = start(client, admin, upload_id, "tree", year, dry_run=False)
        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "dry_run_required"

    refused(tree)
    run(client, admin, tree, "tree", dry_run=True)
    refused(other)
    refused(tree, 2027)
    assert start(client, admin, tree, "tree", dry_run=False).status_code == 201


def test_a_failed_dry_run_does_not_unlock_the_import(client, admin):
    bad = upload(client, admin, tree=b"{}").json()["id"]
    run(client, admin, bad, "tree", dry_run=True)

    response = start(client, admin, bad, "tree", dry_run=False)

    assert response.status_code == HTTPStatus.CONFLICT


def test_rates_need_both_rates_and_groups(client, admin):
    only_rates = synthetic(client, admin, "rates")

    response = start(client, admin, only_rates, "rates", dry_run=True)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "groups.csv" in response.json()["message"]
    assert not Job.objects.exists()


def test_unknown_upload_and_year_out_of_range(client, admin):
    assert start(client, admin, 99, "tree", dry_run=True).status_code == 404
    tree = synthetic(client, admin, "tree")
    assert (
        start(client, admin, tree, "tree", 12, dry_run=True).status_code
        == HTTPStatus.UNPROCESSABLE_ENTITY
    )


def test_one_tariff_job_at_a_time(client, admin):
    tree = synthetic(client, admin, "tree")
    first = start(client, admin, tree, "tree", dry_run=True)
    assert first.status_code == HTTPStatus.CREATED

    second = start(client, admin, tree, "tree", dry_run=True)

    assert second.status_code == HTTPStatus.CONFLICT
    assert second.json()["code"] == "tariff_job_running"
    run_tariff_job.apply(args=[first.json()["id"]])
    assert start(client, admin, tree, "tree", dry_run=True).status_code == 201


def test_a_job_lost_with_the_queue_does_not_hold_the_place_for_ever(client, admin):
    tree = synthetic(client, admin, "tree")
    lost = start(client, admin, tree, "tree", dry_run=True).json()["id"]
    Job.objects.filter(pk=lost).update(
        created_at=timezone.now() - tarife.QUEUE_PATIENCE - timedelta(minutes=1),
    )

    again = start(client, admin, tree, "tree", dry_run=True)

    assert again.status_code == HTTPStatus.CREATED
    gone = Job.objects.get(pk=lost)
    assert (gone.state, gone.error) == (Job.State.FAILED, tarife.LOST)
    # Should its message turn up after all, it is not started.
    run_tariff_job.apply(args=[lost])
    assert Job.objects.get(pk=lost).state == Job.State.FAILED


def test_a_waiting_job_can_be_cancelled_but_not_a_running_one(client, admin):
    tree = synthetic(client, admin, "tree")
    waiting = start(client, admin, tree, "tree", dry_run=True).json()["id"]

    cancelled = client.post(
        f"{BASE}isler/{waiting}/cancel/",
        HTTP_X_SESSION_TOKEN=admin,
    )

    assert cancelled.status_code == HTTPStatus.OK
    assert (cancelled.json()["state"], cancelled.json()["error"]) == (
        "failed",
        tarife.CANCELLED,
    )
    assert start(client, admin, tree, "tree", dry_run=True).status_code == 201
    Job.objects.filter(state=Job.State.QUEUED).update(state=Job.State.RUNNING)
    running = Job.objects.get(state=Job.State.RUNNING).pk
    refused = client.post(f"{BASE}isler/{running}/cancel/", HTTP_X_SESSION_TOKEN=admin)
    assert refused.status_code == HTTPStatus.CONFLICT


def test_progress_is_visible_while_it_runs(client, admin, monkeypatch):
    seen = []
    tree = synthetic(client, admin, "tree")

    def spy(*args, **kwargs):
        tariff = TariffJob.objects.get()
        overview = get(client, BASE, admin).json()["jobs"][0]
        seen.append((tariff.step, overview["state"], overview["step"]))
        return "bitti"

    monkeypatch.setattr("apps.yonetim.tasks.load_tree", spy)

    run(client, admin, tree, "tree", dry_run=True)

    assert seen == [("Deneniyor", "running", "Deneniyor")]
    assert get(client, BASE, admin).json()["jobs"][0]["step"] == ""


def test_the_overview_lists_editions_uploads_and_jobs_without_reports(client, admin):
    call_command("import_tariff", str(TREE), edition=2026)
    tree = synthetic(client, admin, "tree")
    run(client, admin, tree, "tree", dry_run=True)

    overview = get(client, BASE, admin).json()

    assert overview["editions"] == [
        {"year": 2026, "is_current": False, "published": False},
    ]
    assert [u["id"] for u in overview["uploads"]] == [tree]
    assert overview["jobs"][0]["has_report"] is True
    assert "report" not in overview["jobs"][0]
    assert overview["limits"] == tarife.LIMITS


def test_an_upload_in_use_cannot_be_deleted_otherwise_it_can(client, admin):
    tree = synthetic(client, admin, "tree")
    job = start(client, admin, tree, "tree", dry_run=True).json()["id"]
    path = f"{BASE}yuklemeler/{tree}/"

    busy = client.delete(path, HTTP_X_SESSION_TOKEN=admin)
    run_tariff_job.apply(args=[job])
    done = client.delete(path, HTTP_X_SESSION_TOKEN=admin)

    assert busy.status_code == HTTPStatus.CONFLICT
    assert done.status_code == HTTPStatus.NO_CONTENT
    assert not TariffUpload.objects.exists()
    # The history stays, and a job whose files are gone says so.
    assert TariffJob.objects.get(job_id=job).upload is None


def test_files_gone_before_the_worker_got_to_them(client, admin):
    tree = synthetic(client, admin, "tree")
    job = start(client, admin, tree, "tree", dry_run=True).json()["id"]
    shutil.rmtree(TariffUpload.objects.get(pk=tree).directory)

    run_tariff_job.apply(args=[job])

    failed = Job.objects.get(pk=job)
    assert (failed.state, failed.error) == (Job.State.FAILED, NO_FILES)


def test_a_long_report_is_cut(client, admin, monkeypatch):
    monkeypatch.setattr("apps.yonetim.tasks.MAX_REPORT", 100)
    monkeypatch.setattr("apps.yonetim.tasks.load_tree", lambda *a, **k: "x" * 500)
    tree = synthetic(client, admin, "tree")

    done = run(client, admin, tree, "tree", dry_run=True)

    assert len(done["report"]) < 200
    assert done["report"].endswith("(rapor kısaltıldı)")


def test_the_task_has_its_own_time_limits():
    assert run_tariff_job.soft_time_limit < run_tariff_job.time_limit
    assert run_tariff_job.time_limit <= 30 * 60


def test_the_commands_still_work_with_the_same_code(tmp_path):
    call_command("import_tariff", str(TREE), edition=2026, dry_run=True)
    assert tariff_data() == "[]"
    call_command("import_tariff", str(TREE), edition=2026)
    call_command("import_rates", str(RATES), edition=2026)
    broken = tmp_path / "tree.json"
    broken.write_text("{}", encoding="utf-8")
    with pytest.raises(CommandError, match="Import reddedildi"):
        call_command("import_tariff", str(broken), edition=2026)


pg_dump = pytest.mark.skipif(
    shutil.which("pg_dump") is None,
    reason="pg_dump is not installed",
)


@pg_dump
def test_the_dump_is_a_custom_format_dump_that_restore_reads(settings):
    call_command("import_tariff", str(TREE), edition=2026)

    name = dumps.dump_database("2026-tree")

    kept = dumps.dump_directory() / name
    assert kept.stat().st_size > 0
    assert kept.read_bytes()[:5] == b"PGDMP"
    listing = subprocess.run(  # noqa: S603
        ["pg_restore", "--list", str(kept)],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "tariff_edition" in listing
    assert not list(dumps.dump_directory().glob("*.part"))


def test_a_failing_pg_dump_leaves_nothing(monkeypatch):
    def broken(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "pg_dump", stderr=b"boom")

    monkeypatch.setattr(subprocess, "run", broken)

    with pytest.raises(dumps.DumpError):
        dumps.dump_database("2026-tree")

    assert not list(dumps.dump_directory().glob("*"))


def test_only_the_latest_dumps_are_kept(monkeypatch):
    directory = dumps.dump_directory()
    directory.mkdir(parents=True)

    def fake(command, **kwargs):
        Path(command[command.index("--file") + 1]).write_bytes(b"PGDMP")

    monkeypatch.setattr(subprocess, "run", fake)
    for _ in range(dumps.KEEP + 3):
        dumps.dump_database("2026-tree")

    assert len(list(directory.glob("before-*.dump"))) == dumps.KEEP
