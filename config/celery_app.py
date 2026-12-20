import os

from celery import Celery
from celery.signals import setup_logging
from celery.signals import worker_init

# set the default Django settings module for the 'celery' program.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

app = Celery("tariff_code")

# Using a string here means the worker doesn't have to serialize
# the configuration object to child processes.
# - namespace='CELERY' means all celery-related configuration keys
#   should have a `CELERY_` prefix.
app.config_from_object("django.conf:settings", namespace="CELERY")


@setup_logging.connect
def config_loggers(*args, **kwargs):
    from logging.config import dictConfig  # noqa: PLC0415

    from django.conf import settings  # noqa: PLC0415

    dictConfig(settings.LOGGING)


# Before the worker connects to Redis, so an outage does not delay it.
@worker_init.connect
def fail_interrupted_jobs(*args, **kwargs):
    from django.db import connection  # noqa: PLC0415

    from apps.jobs.tasks import fail_interrupted  # noqa: PLC0415

    fail_interrupted()
    # The pool is forked next and must not share this connection.
    connection.close()


# Load task modules from all registered Django app configs.
app.autodiscover_tasks()
