"""Deleting a Hesap, and deleting it again after a restore.

Every deletion of a user, from the API, the clean-up or Django Admin, goes into the
deletion ledger (``record_deletion``, connected in ``apps.py``).
"""

from collections.abc import Iterable  # noqa: TC003
from contextvars import ContextVar
from importlib import import_module

from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import connection
from django.db import transaction
from django.utils import timezone

from apps.members import ledger

# Off while the ledger itself is being replayed: those deletions are in it.
_recording = ContextVar("record_deletions", default=True)


def record_deletion(sender, instance, **kwargs) -> None:
    """``post_delete`` of a user, inside the deleting transaction.

    If the line cannot be written, the deletion is rolled back.
    """
    if _recording.get():
        ledger.append((instance.pk, timezone.now()))


def _end_sessions(user_pk: int) -> None:
    """Every Oturum of the Hesap, from the database and from the cache."""
    # The engine's own store: deleting through it empties the cache too.
    store = import_module(settings.SESSION_ENGINE).SessionStore
    for session in Session.objects.all().iterator():
        if session.get_decoded().get(SESSION_KEY) == str(user_pk):
            store(session.session_key).delete()


def delete_account(user) -> None:
    """Delete a Hesap; everything that belongs to it goes by cascade."""
    with transaction.atomic():
        _end_sessions(user.pk)
        user.delete()


def _skip_numbers(highest: int) -> None:
    """Never give a new Hesap a number the ledger holds.

    A restore rewinds the sequence, and a later restore would delete the newcomer.
    """
    table = get_user_model()._meta.db_table  # noqa: SLF001
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT setval(s, GREATEST(%s, nextval(s))) "
            "FROM (SELECT pg_get_serial_sequence(%s, 'id')::regclass AS s) AS q",
            [highest, table],
        )


def replay(extra: Iterable[ledger.Entry] = ()) -> int:
    """Delete again every Hesap the ledger holds; returns how many there were.

    ``extra`` is from a ledger in a backup: what this server's lacks is added to it.
    """
    known = ledger.read()
    numbers = {number for number, _ in known}
    missing = [entry for entry in extra if entry[0] not in numbers]
    ledger.append(*missing)
    entries = [*known, *missing]
    if not entries:
        return 0

    deleted = 0
    token = _recording.set(False)
    try:
        for number, deleted_at in entries:
            # Someone who signed up later under a reused number is left alone.
            user = (
                get_user_model()
                .objects.filter(pk=number, date_joined__lte=deleted_at)
                .first()
            )
            if user:
                delete_account(user)
                deleted += 1
    finally:
        _recording.reset(token)
    _skip_numbers(max(number for number, _ in entries))
    return deleted
