"""Tariff operations in the panel (tariff-infra#108): upload, try, import.

apps.yonetim.middleware decides who reaches these. The files are written to a
directory no web server serves, and there is no way to read them back; the worker
alone reads them. Nothing here logs a file's content.
"""

import shutil
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import Literal

from django.db import connection
from django.http import HttpRequest  # noqa: TC002 -- ninja reads it at runtime
from django.utils import timezone
from ninja import Field
from ninja import File
from ninja import Path
from ninja import Router
from ninja import Schema
from ninja import Status
from ninja import UploadedFile

from apps.jobs.models import Job
from apps.jobs.tasks import enqueue
from apps.me.auth import XSessionToken
from apps.tariff.models import Edition
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

from .models import FILE_NAMES
from .models import NEEDED_FILES
from .models import TariffJob
from .models import TariffUpload
from .publish import require_code
from .tasks import run_publish_job
from .tasks import run_tariff_job

MB = 1024 * 1024
# From the real files (2026: tree 4.1 MB, rates 3.9 MB with 125,000 rows) and the
# worker: reading the rates takes about 150 MB over an idle process, of the 300 MB
# it has to spare, so a rates file much beyond 2.5 times the real one would be
# killed for memory. Raise it together with the worker's limit.
LIMITS = {
    "tree": 16 * MB,
    "rates": 10 * MB,
    "groups": 1 * MB,
    "items": 8 * MB,
    "members": 1 * MB,
}
KEEP_UPLOADS = 5
RECENT_JOBS = 10
# Nothing runs longer than the worker's hard limit (30 minutes), so a job still
# waiting after that was lost, for instance when Redis restarted.
QUEUE_PATIENCE = timedelta(minutes=35)
LOST = "Sıradan çıkarıldı: çalıştırıcı bu işi almadı."
CANCELLED = "İptal edildi."
STUCK = "İş süre sınırını aştı."
# Held until the request's transaction ends: one tariff job is taken at a time.
LOCK_KEY = 0x7A51F0

MIN_YEAR, MAX_YEAR = 2000, 2200
MAX_ID = 2**62

router = Router(auth=XSessionToken(), tags=["yonetim"])

_ERRORS = {
    HTTPStatus.NOT_FOUND: ErrorOut,
    HTTPStatus.CONFLICT: ErrorOut,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: ErrorOut,
    HTTPStatus.TOO_MANY_REQUESTS: ErrorOut,
}
_ID = Path(..., ge=1, le=MAX_ID)
_ACTIVE = [Job.State.QUEUED, Job.State.RUNNING]


class EditionOut(Schema):
    year: int
    is_current: bool
    # A draft until first published.
    published: bool


class UploadOut(Schema):
    id: int
    created_at: datetime
    # Bytes; null where the file was not uploaded.
    tree_size: int | None
    rates_size: int | None
    groups_size: int | None
    items_size: int | None
    members_size: int | None


class TariffJobOut(Schema):
    id: int
    upload_id: int | None
    kind: Literal["tree", "rates", "items", "members", "publish", "rollback"]
    year: int
    dry_run: bool
    state: Literal["queued", "running", "succeeded", "failed"]
    step: str
    error: str
    has_report: bool
    dump: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TariffJobDetail(TariffJobOut):
    report: str


class Limits(Schema):
    tree: int
    rates: int
    groups: int
    items: int
    members: int


class Overview(Schema):
    limits: Limits
    editions: list[EditionOut]
    uploads: list[UploadOut]
    jobs: list[TariffJobOut]


class JobIn(Schema):
    upload_id: int = Field(..., ge=1, le=MAX_ID)
    kind: Literal["tree", "rates", "items", "members"]
    year: int = Field(..., ge=MIN_YEAR, le=MAX_YEAR)
    # False only after a dry run of these very files for this year succeeded.
    dry_run: bool
    # Of the authenticator app, one not used before: needed to apply the
    # membership alone to the Geçerli Sürüm.
    code: str = Field("", max_length=20)


class PublishIn(Schema):
    year: int = Field(..., ge=MIN_YEAR, le=MAX_YEAR)
    # The year as the Yönetici typed it, to be sure of the edition.
    confirm_year: str = Field(..., max_length=10)
    # A code of the authenticator app that was not used before.
    code: str = Field(..., max_length=20)


def _job_fields(tariff: TariffJob) -> dict:
    job = tariff.job
    return {
        "id": job.pk,
        "upload_id": tariff.upload_id,
        "kind": tariff.kind,
        "year": tariff.year,
        "dry_run": tariff.dry_run,
        "state": job.state,
        "step": tariff.step,
        "error": job.error,
        "has_report": bool(tariff.report),
        "dump": tariff.dump,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


def _tariff_jobs():
    return TariffJob.objects.select_related("job").defer("report")


def _release_stale() -> None:
    """Jobs that will never run must not hold the one place there is."""
    now = timezone.now()
    held = Job.objects.filter(tariff__isnull=False)
    held.filter(state=Job.State.QUEUED, created_at__lt=now - QUEUE_PATIENCE).fail_all(
        LOST,
    )
    # The worker's time limit kills these; this is for one that left no word.
    held.filter(state=Job.State.RUNNING, started_at__lt=now - QUEUE_PATIENCE).fail_all(
        STUCK,
    )


def _lock_one_at_a_time() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK_KEY])
    _release_stale()


def _busy() -> bool:
    return Job.objects.filter(tariff__isnull=False, state__in=_ACTIVE).exists()


def _in_use(upload: TariffUpload) -> bool:
    return upload.jobs.filter(job__state__in=_ACTIVE).exists()


def _forget(upload: TariffUpload) -> None:
    shutil.rmtree(upload.directory, ignore_errors=True)
    upload.delete()


def _prune_uploads() -> None:
    for old in list(TariffUpload.objects.all()[KEEP_UPLOADS:]):
        if not _in_use(old):
            _forget(old)


@router.get(
    "",
    response={HTTPStatus.OK: Overview},
    operation_id="get_tariff_overview",
)
def overview(request: HttpRequest):
    """Editions, the kept uploads and the latest jobs."""
    _release_stale()
    editions = Edition.objects.order_by("-year")
    return {
        "limits": LIMITS,
        "editions": [
            {
                "year": edition.year,
                "is_current": edition.is_current,
                "published": edition.published_at is not None,
            }
            for edition in editions
        ],
        "uploads": TariffUpload.objects.all()[:KEEP_UPLOADS],
        "jobs": [
            _job_fields(tariff)
            for tariff in _tariff_jobs().order_by("-job__created_at", "-pk")[
                :RECENT_JOBS
            ]
        ],
    }


@router.post(
    "yuklemeler/",
    response={HTTPStatus.CREATED: UploadOut, **_ERRORS},
    operation_id="upload_tariff_files",
)
def upload(  # noqa: PLR0913, PLR0917
    request: HttpRequest,
    tree: UploadedFile | None = File(None),  # noqa: B008
    rates: UploadedFile | None = File(None),  # noqa: B008
    groups: UploadedFile | None = File(None),  # noqa: B008
    items: UploadedFile | None = File(None),  # noqa: B008
    members: UploadedFile | None = File(None),  # noqa: B008
):
    """Keep the files, under fixed names, for the dry run and the import."""
    sent = {
        "tree": tree,
        "rates": rates,
        "groups": groups,
        "items": items,
        "members": members,
    }
    sent = {kind: file for kind, file in sent.items() if file is not None}
    if not sent:
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "no_files",
            "En az bir dosya seçin.",
        )
    for kind, file in sent.items():
        if file.size > LIMITS[kind]:
            raise ApiError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "file_too_large",
                f"{FILE_NAMES[kind]} en çok {LIMITS[kind] // MB} MB olabilir.",
            )
        if file.size == 0:
            raise ApiError(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                "file_empty",
                f"{FILE_NAMES[kind]} boş.",
            )
    created = TariffUpload.objects.create(
        **{f"{kind}_size": file.size for kind, file in sent.items()},
    )
    try:
        created.directory.mkdir(parents=True)
        for kind, file in sent.items():
            with created.path(kind).open("wb") as out:
                out.writelines(file.chunks())
    except OSError:
        shutil.rmtree(created.directory, ignore_errors=True)
        raise
    _prune_uploads()
    return Status(HTTPStatus.CREATED, created)


@router.delete(
    "yuklemeler/{upload_id}/",
    response={HTTPStatus.NO_CONTENT: None, **_ERRORS},
    operation_id="delete_tariff_upload",
)
def delete_upload(request: HttpRequest, upload_id: int = _ID):
    """Forget the files; the jobs that used them stay in the history."""
    _lock_one_at_a_time()
    found = TariffUpload.objects.filter(pk=upload_id).first()
    if found is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "upload_not_found", "Yükleme bulunamadı.")
    if _in_use(found):
        raise ApiError(
            HTTPStatus.CONFLICT,
            "upload_in_use",
            "Bu dosyalarla bir iş sürüyor.",
        )
    _forget(found)
    return Status(HTTPStatus.NO_CONTENT, None)


@router.post(
    "isler/",
    response={HTTPStatus.CREATED: TariffJobOut, **_ERRORS},
    operation_id="start_tariff_job",
)
def start_job(request: HttpRequest, body: JobIn):
    """Queue a dry run or an import. One tariff job at a time."""
    _lock_one_at_a_time()
    if _busy():
        raise ApiError(
            HTTPStatus.CONFLICT,
            "tariff_job_running",
            "Bir tarife işi sürüyor; bitmesini bekleyin.",
        )
    found = TariffUpload.objects.filter(pk=body.upload_id).first()
    if found is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "upload_not_found", "Yükleme bulunamadı.")
    needed = NEEDED_FILES[body.kind]
    missing = [FILE_NAMES[kind] for kind in needed if found.sizes()[kind] is None]
    if missing:
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "files_missing",
            f"Bu yüklemede eksik: {', '.join(missing)}.",
        )
    if not body.dry_run and not _dry_run_passed(found, body):
        raise ApiError(
            HTTPStatus.CONFLICT,
            "dry_run_required",
            "Aktarmadan önce aynı dosyalarla, aynı yıl için başarılı bir deneme "
            "çalıştırması gerekir.",
        )
    if _needs_code(body):
        if not body.code.strip():
            raise ApiError(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                "code_required",
                "Üyelikleri Geçerli Sürüm'e aktarmak için doğrulayıcı uygulamanın "
                "kodunu girin.",
            )
        # Last of the checks: it spends the code.
        require_code(request.auth, body.code)
    job = enqueue(run_tariff_job)
    tariff = TariffJob.objects.create(
        job=job,
        upload=found,
        kind=body.kind,
        year=body.year,
        dry_run=body.dry_run,
        actor_id=request.auth.pk,
    )
    return Status(HTTPStatus.CREATED, _job_fields(tariff))


def _needs_code(body: JobIn) -> bool:
    if body.kind != TariffJob.Kind.MEMBERS or body.dry_run:
        return False
    return Edition.objects.filter(year=body.year, is_current=True).exists()


@router.post(
    "yayinlar/",
    response={HTTPStatus.CREATED: TariffJobOut, **_ERRORS},
    operation_id="publish_edition",
)
def publish(request: HttpRequest, body: PublishIn):
    """Make an edition current: a Taslak Sürüm is published, an earlier one is
    made current again (the rollback). The worker does it, as the command does.

    Asked for with the year typed and a fresh code of the authenticator app.
    """
    _lock_one_at_a_time()
    user = request.auth
    if body.confirm_year.strip() != str(body.year):
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "year_mismatch",
            "Yazdığınız yıl, seçilen Cetvel Sürümü'nün yılıyla aynı değil.",
        )
    edition = Edition.objects.filter(year=body.year).first()
    if edition is None:
        raise ApiError(
            HTTPStatus.NOT_FOUND,
            "edition_not_found",
            "Cetvel Sürümü bulunamadı.",
        )
    if edition.is_current:
        raise ApiError(
            HTTPStatus.CONFLICT,
            "edition_current",
            "Bu Cetvel Sürümü zaten güncel.",
        )
    if _busy():
        raise ApiError(
            HTTPStatus.CONFLICT,
            "tariff_job_running",
            "Bir tarife işi sürüyor; bitmesini bekleyin.",
        )
    # Last of the checks: it spends the code.
    require_code(user, body.code)
    kind = (
        TariffJob.Kind.ROLLBACK
        if edition.published_at is not None
        else TariffJob.Kind.PUBLISH
    )
    job = enqueue(run_publish_job)
    tariff = TariffJob.objects.create(
        job=job,
        kind=kind,
        year=body.year,
        dry_run=False,
        actor_id=user.pk,
    )
    return Status(HTTPStatus.CREATED, _job_fields(tariff))


def _dry_run_passed(found: TariffUpload, body: JobIn) -> bool:
    return found.jobs.filter(
        kind=body.kind,
        year=body.year,
        dry_run=True,
        job__state=Job.State.SUCCEEDED,
    ).exists()


@router.get(
    "isler/{job_id}/",
    response={HTTPStatus.OK: TariffJobDetail, **_ERRORS},
    operation_id="get_tariff_job",
)
def get_job(request: HttpRequest, job_id: int = _ID):
    """One job with its report."""
    _release_stale()
    tariff = TariffJob.objects.select_related("job").filter(job_id=job_id).first()
    if tariff is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "job_not_found", "İş bulunamadı.")
    return {**_job_fields(tariff), "report": tariff.report}


@router.post(
    "isler/{job_id}/cancel/",
    response={HTTPStatus.OK: TariffJobOut, **_ERRORS},
    operation_id="cancel_tariff_job",
)
def cancel_job(request: HttpRequest, job_id: int = _ID):
    """Only one still waiting: the worker never starts a job that has failed."""
    tariff = _tariff_jobs().filter(job_id=job_id).first()
    if tariff is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "job_not_found", "İş bulunamadı.")
    cancelled = Job.objects.filter(pk=job_id, state=Job.State.QUEUED).fail_all(
        CANCELLED,
    )
    if not cancelled:
        raise ApiError(
            HTTPStatus.CONFLICT,
            "job_not_queued",
            "Yalnızca sırada bekleyen iş iptal edilebilir.",
        )
    tariff.job.refresh_from_db()
    return _job_fields(tariff)
