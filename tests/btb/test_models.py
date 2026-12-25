"""The BTB store: what is visible, and what the database refuses (tariff-infra#139)."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db import transaction

from apps.btb.models import Btb
from apps.btb.models import BtbCode
from apps.btb.models import SyncRun

pytestmark = pytest.mark.django_db


def make(no, *, missing_walks=0, **fields):
    return Btb.objects.create(
        no=no,
        description="Eşya",
        validity_start=date(2025, 1, 1),
        missing_walks=missing_walks,
        **fields,
    )


def test_visible_means_fewer_than_two_missed_walks():
    make("A", missing_walks=0)
    make("B", missing_walks=1)
    make("C", missing_walks=2)
    make("D", missing_walks=5)

    assert set(Btb.objects.visible().values_list("no", flat=True)) == {"A", "B"}


def test_a_btb_number_is_unique():
    make("A")

    with pytest.raises(IntegrityError), transaction.atomic():
        make("A")


def test_a_btb_can_cite_several_codes_but_each_only_once():
    btb = make("A")
    BtbCode.objects.create(btb=btb, code="010121000000")
    BtbCode.objects.create(btb=btb, code="010129000000")

    with pytest.raises(IntegrityError), transaction.atomic():
        BtbCode.objects.create(btb=btb, code="010121000000")

    assert btb.codes.count() == 2


def test_a_code_holds_only_digits():
    btb = make("A")

    with pytest.raises(ValidationError):
        BtbCode(btb=btb, code="0101.21").full_clean()
    with pytest.raises(ValidationError):
        BtbCode(btb=btb, code="1" * 13).full_clean()
    BtbCode(btb=btb, code="1" * 12).full_clean()


def test_a_sync_run_can_be_open_and_defaults_to_nothing_counted():
    run = SyncRun.objects.create()

    assert run.finished_at is None
    assert run.complete is False
    assert run.rows_seen is None
    assert (run.pages_read, run.new, run.changed, run.hidden, run.failed_details) == (
        0,
        0,
        0,
        0,
        0,
    )
    assert run.error == ""
