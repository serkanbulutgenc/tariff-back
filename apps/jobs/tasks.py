"""Run a long job in the worker and keep its state in ``Job``.

A job is a task whose first argument is the Job's id:

    @shared_task(base=JobTask)
    def import_something(job_id, *, path): ...

    enqueue(import_something, path=path)

It is never run a second time: the message is taken off the queue when a worker
picks it up, and only a queued job starts.
"""

import logging

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from celery.exceptions import TimeLimitExceeded
from celery.exceptions import WorkerLostError
from celery.signals import task_failure
from django.db import connection
from django.db import transaction

from .models import Job

logger = logging.getLogger(__name__)

NOT_QUEUED = "İş sıraya alınamadı: çalıştırıcının kuyruğuna ulaşılamıyor."
INTERRUPTED = "İş yarıda kaldı: çalıştırıcı yeniden başladı."
WORKER_LOST = "İş yarıda kaldı: çalıştırıcı süreci sonlandı."
TOO_LONG = "İş süre sınırını aştı."


class JobTask(Task):
    def __call__(self, job_id: int, *args, **kwargs):
        if not Job.objects.start(job_id):
            logger.warning("job %s is not queued; not running it", job_id)
            return None
        result = super().__call__(job_id, *args, **kwargs)
        Job.objects.succeed(job_id)
        return result


# The signal, not on_failure: when the process running the job is killed (out of
# memory, time limit), only the worker's main process is left to report it.
@task_failure.connect
def mark_failed(sender=None, exception=None, args=None, **_) -> None:
    if not isinstance(sender, JobTask):
        return
    if isinstance(exception, WorkerLostError):
        error = WORKER_LOST
    elif isinstance(exception, (TimeLimitExceeded, SoftTimeLimitExceeded)):
        error = TOO_LONG
    else:
        error = f"{type(exception).__name__}: {exception}"
    # The main process's connection can be older than the last database restart.
    if not connection.in_atomic_block:
        connection.close()
    Job.objects.fail(args[0], error)


def fail_interrupted() -> int:
    """For a starting worker. There is only one, so nothing else is running."""
    return Job.objects.filter(state=Job.State.RUNNING).fail_all(INTERRUPTED)


def enqueue(task: JobTask, **kwargs) -> Job:
    """Record a job and hand it to the worker once the transaction commits."""
    job = Job.objects.create(name=task.name)
    transaction.on_commit(lambda: _send(task, job.pk, kwargs))
    return job


def _send(task: JobTask, job_id: int, kwargs: dict) -> None:
    try:
        # No retries: a request is waiting.
        task.apply_async(args=[job_id], kwargs=kwargs, retry=False)
    except Exception:
        logger.exception("could not queue job %s", job_id)
        Job.objects.fail(job_id, NOT_QUEUED)
