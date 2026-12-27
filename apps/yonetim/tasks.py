"""The tariff import, run by the worker (tariff-infra#108).

It calls the same steps as the ``import_tariff`` and ``import_rates`` commands.
Only the worker reads the uploaded files. A real run takes a database dump first
and writes nothing if that fails. Nothing here logs a file's content.
"""

import logging

from celery import shared_task
from django.db import transaction

from apps.jobs.models import Job
from apps.jobs.tasks import JobTask
from apps.search.index import SearchIndexError
from apps.search.index import build_index
from apps.search.index import switch_alias
from apps.tariff.importer import TariffImportError
from apps.tariff.models import Edition
from apps.tariff.operations import load_items
from apps.tariff.operations import load_members
from apps.tariff.operations import load_rates
from apps.tariff.operations import load_tree

from .dumps import DumpError
from .dumps import dump_database
from .models import NEEDED_FILES
from .models import TariffJob
from .publish import Refused
from .publish import publish_for

logger = logging.getLogger(__name__)

REJECTED = "Dosya reddedildi, hiçbir şey yazılmadı; ayrıntılar raporda."
NO_DUMP = "Veritabanı dökümü alınamadı; hiçbir şey yazılmadı."
NO_FILES = "Yüklenen dosyalar bulunamadı; hiçbir şey yazılmadı."
MAX_REPORT = 200_000
# The items report has four lists; together with their headings they fit above.
ITEMS_LIST_BUDGET = 45_000
# Real files take seconds (tree 4 MB, rates 4 MB: under 10 s with the dump
# left out); these leave room for a slow host and files several times bigger.
SOFT_LIMIT = 10 * 60
HARD_LIMIT = 12 * 60


def _capped(text: str) -> str:
    if len(text) <= MAX_REPORT:
        return text
    return f"{text[:MAX_REPORT]}\n… (rapor kısaltıldı)"


def _step(tariff: TariffJob, text: str) -> None:
    """Outside any transaction, so that the panel sees it at once."""
    TariffJob.objects.filter(pk=tariff.pk).update(step=text)


def _run(tariff: TariffJob) -> str:
    upload = tariff.upload
    if upload is None:
        raise FileNotFoundError
    needed = list(NEEDED_FILES[tariff.kind])
    with_members = (
        tariff.kind == TariffJob.Kind.RATES and upload.members_size is not None
    )
    if with_members:
        # Uploaded with them, so a lost file must not be taken for "not sent".
        needed.append("members")
    if not all(upload.path(kind).is_file() for kind in needed):
        raise FileNotFoundError
    if not tariff.dry_run:
        _step(tariff, "Veritabanı dökümü alınıyor")
        name = dump_database(f"{tariff.year}-{tariff.kind}")
        TariffJob.objects.filter(pk=tariff.pk).update(dump=name)
    _step(tariff, "Deneniyor" if tariff.dry_run else "Veritabanına yazılıyor")
    if tariff.kind == TariffJob.Kind.ITEMS:
        return load_items(
            upload.path("items"),
            tariff.year,
            dry_run=tariff.dry_run,
            budget=ITEMS_LIST_BUDGET,
        )
    if tariff.kind == TariffJob.Kind.MEMBERS:
        return load_members(
            upload.path("members"),
            tariff.year,
            dry_run=tariff.dry_run,
        )
    if tariff.kind == TariffJob.Kind.TREE:
        return load_tree(upload.path("tree"), tariff.year, dry_run=tariff.dry_run)
    return load_rates(
        upload.path("rates"),
        upload.path("groups"),
        tariff.year,
        dry_run=tariff.dry_run,
        members=upload.path("members") if with_members else None,
    )


@shared_task(
    base=JobTask,
    name="yonetim.tarife_isi",
    soft_time_limit=SOFT_LIMIT,
    time_limit=HARD_LIMIT,
)
def run_tariff_job(job_id: int) -> None:
    tariff = TariffJob.objects.select_related("upload").get(job_id=job_id)
    _step(tariff, "Dosyalar okunuyor")
    try:
        report = _run(tariff)
    except TariffImportError as exc:
        text = f"Import reddedildi, hiçbir şey yazılmadı:\n{exc}"
        TariffJob.objects.filter(pk=tariff.pk).update(
            report=_capped(text),
            step="",
        )
        Job.objects.fail(job_id, REJECTED)
        return
    except DumpError:
        TariffJob.objects.filter(pk=tariff.pk).update(step="")
        Job.objects.fail(job_id, NO_DUMP)
        return
    except FileNotFoundError:
        TariffJob.objects.filter(pk=tariff.pk).update(step="")
        Job.objects.fail(job_id, NO_FILES)
        return
    TariffJob.objects.filter(pk=tariff.pk).update(report=_capped(report), step="")


@shared_task(
    base=JobTask,
    name="yonetim.yayin_isi",
    soft_time_limit=SOFT_LIMIT,
    time_limit=HARD_LIMIT,
)
def run_publish_job(job_id: int) -> None:
    """Publish an edition, or make an earlier one current again (#109)."""
    tariff = TariffJob.objects.get(job_id=job_id)
    TariffJob.objects.filter(pk=tariff.pk).update(
        step="Arama indeksi kuruluyor ve sürüm yayınlanıyor",
    )
    try:
        report = publish_for(tariff)
    except Refused as exc:
        TariffJob.objects.filter(pk=tariff.pk).update(report=str(exc), step="")
        Job.objects.fail(job_id, str(exc))
        return
    TariffJob.objects.filter(pk=tariff.pk).update(report=report, step="")


@shared_task(
    name="yonetim.arama_yenile",
    autoretry_for=(SearchIndexError,),
    retry_backoff=True,
    max_retries=5,
    soft_time_limit=SOFT_LIMIT,
    time_limit=HARD_LIMIT,
)
def rebuild_search() -> None:
    """Index the Geçerli Sürüm again after a name was edited.

    A name is also in the path of everything below it, so the whole index is built.
    """
    with transaction.atomic():
        # Held until the alias has moved: a publish or another rebuild waits.
        edition = Edition.objects.select_for_update().filter(is_current=True).first()
        if edition:
            switch_alias(build_index(edition))


def queue_search_rebuild() -> None:
    """Once the transaction commits. The save stands even if the queue is down."""

    def send() -> None:
        try:
            rebuild_search.apply_async(retry=False)
        except Exception:
            logger.exception("could not queue the search rebuild")

    transaction.on_commit(send)
