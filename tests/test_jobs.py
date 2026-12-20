from http import HTTPStatus

import pytest
from billiard.exceptions import WorkerLostError
from celery import shared_task
from celery.signals import task_failure
from celery.signals import worker_init

from apps.jobs.models import Job
from apps.jobs.tasks import INTERRUPTED
from apps.jobs.tasks import NOT_QUEUED
from apps.jobs.tasks import WORKER_LOST
from apps.jobs.tasks import JobTask
from apps.jobs.tasks import enqueue
from config.celery_app import app
from tests.synthetic import publish_synthetic

pytestmark = pytest.mark.django_db


@shared_task(base=JobTask, name="tests.job")
def job_of_the_test(job_id, *, fail=False):
    assert Job.objects.get(pk=job_id).state == Job.State.RUNNING
    if fail:
        msg = "broken file"
        raise ValueError(msg)


@pytest.fixture
def sent(monkeypatch):
    """What would have gone to the queue."""
    calls = []
    monkeypatch.setattr(
        job_of_the_test,
        "apply_async",
        lambda args, kwargs, **_: calls.append((args, kwargs)),
    )
    return calls


def make_job(state=Job.State.QUEUED) -> Job:
    return Job.objects.create(name="tests.job", state=state)


def test_queued_only_after_commit(sent, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        job = enqueue(job_of_the_test, fail=True)
        assert sent == []

    assert job.state == Job.State.QUEUED
    assert sent == [([job.pk], {"fail": True})]


def test_a_job_succeeds():
    job = make_job()

    job_of_the_test.apply(args=[job.pk])

    job.refresh_from_db()
    assert job.state == Job.State.SUCCEEDED
    assert job.started_at
    assert job.finished_at


def test_a_job_that_raises_has_failed():
    job = make_job()

    job_of_the_test.apply(args=[job.pk], kwargs={"fail": True})

    job.refresh_from_db()
    assert job.state == Job.State.FAILED
    assert job.error == "ValueError: broken file"


@pytest.mark.parametrize("state", [Job.State.RUNNING, Job.State.FAILED])
def test_only_a_queued_job_runs(state):
    job = make_job(state)

    job_of_the_test.apply(args=[job.pk])

    job.refresh_from_db()
    assert job.state == state


def test_a_killed_process_leaves_the_job_failed():
    job = make_job(Job.State.RUNNING)

    # What the worker's main process sends when a pool process dies.
    task_failure.send(
        sender=job_of_the_test,
        task_id="1",
        exception=WorkerLostError("signal 9"),
        args=[job.pk],
    )

    job.refresh_from_db()
    assert job.state == Job.State.FAILED
    assert job.error == WORKER_LOST


def test_a_starting_worker_fails_the_half_finished_jobs(monkeypatch):
    # The real one would end the test's transaction.
    monkeypatch.setattr("django.db.connection.close", lambda: None)
    running = make_job(Job.State.RUNNING)
    queued = make_job()
    done = make_job(Job.State.SUCCEEDED)

    worker_init.send(sender=None)

    for job in (running, queued, done):
        job.refresh_from_db()
    assert (running.state, running.error) == (Job.State.FAILED, INTERRUPTED)
    assert queued.state == Job.State.QUEUED
    assert done.state == Job.State.SUCCEEDED


@pytest.fixture
def redis_down(settings):
    """Cache and queue both pointed at a port nothing listens on."""
    url = "redis://127.0.0.1:1/0"
    settings.CACHES = {
        "default": {"BACKEND": "django_redis.cache.RedisCache", "LOCATION": url},
    }
    before = app.conf.broker_url
    app.conf.broker_url = url
    # Pooled connections still name the old address.
    app.close()
    yield
    app.conf.broker_url = before
    app.close()


def test_with_redis_down_a_job_fails_at_once_and_reading_goes_on(
    client,
    redis_down,
    django_capture_on_commit_callbacks,
):
    publish_synthetic()

    with django_capture_on_commit_callbacks(execute=True):
        job = enqueue(job_of_the_test)

    job.refresh_from_db()
    assert (job.state, job.error) == (Job.State.FAILED, NOT_QUEUED)
    for url in ["/api/health/", "/api/v1/sections/", "/api/v1/nodes/0101/"]:
        assert client.get(url).status_code == HTTPStatus.OK, url
