"""The BTB sync: what is stored, changed and hidden (tariff-infra#141).

The seam is run_sync() with a fake client and the sync_btb command; nothing
here reaches the network.
"""

from datetime import date
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.btb import gtb
from apps.btb import sync
from apps.btb.management.commands import sync_btb
from apps.btb.models import Btb
from apps.btb.models import SyncRun

pytestmark = pytest.mark.django_db

CODE = "010121000011"
START = date(2025, 1, 1)


def row(no, gtips=(CODE,), valid_from=START):
    return gtb.Row(
        btb_no=no,
        gtips=tuple(gtips),
        description="kısa",
        valid_from=valid_from,
        target=f"target${no}",
    )


class FakeClient:
    """Pages are lists of rows; the walk may end in an exception."""

    def __init__(self, pages, *, fail_after=None, bad_details=()):
        self.pages = pages
        self.fail_after = fail_after
        self.bad_details = set(bad_details)
        self.requested = []
        self.pages_served = 0

    def walk(self):
        for number, rows in enumerate(self.pages, start=1):
            if self.fail_after is not None and number > self.fail_after:
                msg = "the page is not one we know"
                raise gtb.UnrecognisedPageError(msg)
            self.pages_served += 1
            last = number == len(self.pages)
            yield gtb.ListPage(
                rows=rows,
                pager=gtb.Pager(current=number, next_page=None if last else number + 1),
            )

    def fetch_detail(self, row):
        self.requested.append(row.btb_no)
        if row.btb_no in self.bad_details:
            msg = "timed out"
            raise TimeoutError(msg)
        return gtb.Detail(
            btb_no=row.btb_no,
            gtips=row.gtips,
            valid_from=row.valid_from,
            rationale="gerekçe",
            description=f"tam metin {row.btb_no}",
        )


def stored(no="A", *, missing_walks=0, codes=(CODE,), valid_from=START):
    btb = Btb.objects.create(
        no=no,
        description="eski",
        validity_start=valid_from,
        missing_walks=missing_walks,
        missing_since=timezone.now() if missing_walks else None,
    )
    for code in codes:
        btb.codes.create(code=code)
    return btb


def complete_run(ago=timedelta(hours=1), *, rows_seen=None):
    return SyncRun.objects.create(
        finished_at=timezone.now() - ago,
        outcome="ok",
        complete=True,
        rows_seen=rows_seen,
    )


def codes_of(no):
    return set(Btb.objects.get(no=no).codes.values_list("code", flat=True))


def test_a_new_btb_is_stored_with_its_detail_and_codes():
    client = FakeClient([[row("A", gtips=(CODE, "010129000019"))]])

    result = sync.run_sync(client)

    btb = Btb.objects.get(no="A")
    assert btb.description == "tam metin A"
    assert btb.rationale == "gerekçe"
    assert btb.validity_start == START
    assert btb.last_synced_at is not None
    assert codes_of("A") == {CODE, "010129000019"}
    assert (result.new, result.changed, result.pages_read) == (1, 0, 1)
    run = SyncRun.objects.get()
    assert (run.outcome, run.complete, run.new) == ("ok", True, 1)
    assert run.finished_at is not None


def test_an_unchanged_btb_asks_for_no_detail():
    stored("A")
    client = FakeClient([[row("A")]])

    result = sync.run_sync(client)

    assert client.requested == []
    assert (result.new, result.changed) == (0, 0)


@pytest.mark.parametrize(
    "listed",
    [
        row("A", gtips=("010129000019",)),
        row("A", valid_from=date(2025, 6, 1)),
    ],
    ids=["gtip", "date"],
)
def test_a_changed_btb_is_fetched_and_rewritten(listed):
    stored("A")
    client = FakeClient([[listed]])

    result = sync.run_sync(client)

    assert client.requested == ["A"]
    btb = Btb.objects.get(no="A")
    assert btb.description == "tam metin A"
    assert codes_of("A") == set(listed.gtips)
    assert btb.validity_start == listed.valid_from
    assert (result.new, result.changed) == (0, 1)


def test_a_btb_missing_once_is_still_visible():
    stored("A")
    stored("B")
    complete_run()

    sync.run_sync(FakeClient([[row("B")]]))

    a = Btb.objects.get(no="A")
    assert (a.missing_walks, a.missing_since is not None) == (1, True)
    assert list(Btb.objects.visible().order_by("no").values_list("no", flat=True)) == [
        "A",
        "B",
    ]
    b = Btb.objects.get(no="B")
    assert (b.missing_walks, b.missing_since) == (0, None)


def test_a_btb_missing_twice_is_hidden_not_deleted():
    stored("A")
    stored("B")

    sync.run_sync(FakeClient([[row("B")]]))
    since = Btb.objects.get(no="A").missing_since
    result = sync.run_sync(FakeClient([[row("B")]]))

    assert not Btb.objects.visible().filter(no="A").exists()
    assert Btb.objects.filter(no="A").exists()
    assert result.hidden == 1
    assert SyncRun.objects.order_by("-id").first().hidden == 1
    # The moment it first went missing is kept.
    assert Btb.objects.get(no="A").missing_since == since


def test_a_btb_that_returns_is_visible_again():
    stored("A", missing_walks=2)
    stored("B")

    sync.run_sync(FakeClient([[row("A"), row("B")]]))

    a = Btb.objects.get(no="A")
    assert (a.missing_walks, a.missing_since) == (0, None)
    assert Btb.objects.visible().filter(no="A").exists()


def test_an_incomplete_walk_hides_nothing_and_counts_nothing():
    stored("A", missing_walks=1)
    stored("B")
    stored("C")
    client = FakeClient([[row("B")], [row("C")]], fail_after=1)

    with pytest.raises(gtb.UnrecognisedPageError):
        sync.run_sync(client)

    assert dict(Btb.objects.values_list("no", "missing_walks")) == {
        "A": 1,
        "B": 0,
        "C": 0,
    }


def test_good_records_found_before_the_walk_broke_are_kept():
    client = FakeClient([[row("A")], [row("B")]], fail_after=1)

    with pytest.raises(gtb.UnrecognisedPageError):
        sync.run_sync(client)

    assert list(Btb.objects.values_list("no", flat=True)) == ["A"]


def test_an_unexpected_page_fails_the_run_and_goes_to_sentry(monkeypatch):
    captured = []
    monkeypatch.setattr(sync.sentry_sdk, "capture_exception", captured.append)
    client = FakeClient([[row("A")], [row("B")]], fail_after=1)

    with pytest.raises(gtb.UnrecognisedPageError):
        sync.run_sync(client)

    run = SyncRun.objects.get()
    assert (run.outcome, run.complete) == ("failed", False)
    assert run.finished_at is not None
    assert run.error == "UnrecognisedPageError"
    assert len(captured) == 1


def test_a_crash_still_closes_the_run():
    class Crashing(FakeClient):
        def walk(self):
            msg = "boom"
            raise RuntimeError(msg)
            yield  # pragma: no cover

    with pytest.raises(RuntimeError):
        sync.run_sync(Crashing([]))

    run = SyncRun.objects.get()
    assert run.outcome == "failed"
    assert run.finished_at is not None
    assert "boom" not in run.error


def test_a_walk_with_under_half_the_rows_is_not_believed():
    for i in range(10):
        stored(f"B{i}")
    complete_run(rows_seen=10)
    client = FakeClient([[row("B0"), row("B1"), row("B2"), row("B3")]])

    result = sync.run_sync(client)

    assert result.outcome == "incomplete"
    assert dict(Btb.objects.values_list("no", "missing_walks")) == {
        f"B{i}": 0 for i in range(10)
    }
    run = SyncRun.objects.order_by("-id").first()
    assert (run.outcome, run.complete, run.hidden) == ("incomplete", False, 0)


def test_exactly_half_the_rows_is_believed():
    for i in range(4):
        stored(f"B{i}")
    complete_run(rows_seen=4)

    result = sync.run_sync(FakeClient([[row("B0"), row("B1")]]))

    assert result.outcome == "ok"
    assert Btb.objects.get(no="B3").missing_walks == 1


def test_without_an_earlier_complete_walk_the_size_is_not_judged():
    for i in range(10):
        stored(f"B{i}")

    result = sync.run_sync(FakeClient([[row("B0")]]))

    assert result.outcome == "ok"


def rows(count):
    return [row(f"B{i}") for i in range(count)]


def last_run():
    return SyncRun.objects.order_by("-id").first()


def test_a_complete_walk_records_the_rows_the_list_showed():
    sync.run_sync(FakeClient([rows(3), [row("X"), row("Y")]]))

    assert last_run().rows_seen == 5


def test_new_btbs_with_failed_details_do_not_lower_the_threshold():
    client = FakeClient([rows(10)], bad_details={f"B{i}" for i in range(6)})
    sync.run_sync(client)
    assert (Btb.objects.count(), last_run().rows_seen) == (4, 10)

    result = sync.run_sync(FakeClient([rows(4)]))

    assert result.outcome == "incomplete"


def test_only_the_latest_complete_walk_is_compared_with():
    complete_run(ago=timedelta(hours=2), rows_seen=100)
    complete_run(ago=timedelta(hours=1), rows_seen=4)

    result = sync.run_sync(FakeClient([rows(2)]))

    assert result.outcome == "ok"


def test_a_latest_complete_walk_without_rows_seen_leaves_the_size_unjudged():
    for i in range(10):
        stored(f"B{i}")
    complete_run(ago=timedelta(hours=2), rows_seen=10)
    complete_run(ago=timedelta(hours=1))

    result = sync.run_sync(FakeClient([rows(1)]))

    assert result.outcome == "ok"


@pytest.mark.parametrize(
    ("pages", "kwargs"),
    [
        ([rows(1), rows(1)], {"max_pages": 1}),
        ([rows(1), rows(1)], {"fail_after": 1}),
        ([rows(4)], {}),
    ],
    ids=["max-pages", "failed", "unbelievable"],
)
def test_a_run_that_is_not_complete_records_no_rows_and_keeps_the_threshold(
    pages,
    kwargs,
):
    complete_run(rows_seen=10)
    fail_after = kwargs.get("fail_after")
    client = FakeClient(pages, fail_after=fail_after)

    if fail_after:
        with pytest.raises(gtb.UnrecognisedPageError):
            sync.run_sync(client)
    else:
        sync.run_sync(client, max_pages=kwargs.get("max_pages"))

    assert (last_run().complete, last_run().rows_seen) == (False, None)
    assert sync.run_sync(FakeClient([rows(4)])).outcome == "incomplete"
    assert sync.run_sync(FakeClient([rows(5)])).outcome == "ok"


def test_a_crash_while_closing_the_walk_records_no_rows(monkeypatch):
    def crash(*args, **kwargs):
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr(sync, "_close_complete_walk", crash)

    with pytest.raises(RuntimeError):
        sync.run_sync(FakeClient([rows(2)]))

    assert (last_run().complete, last_run().rows_seen) == (False, None)


def test_max_pages_stops_early_and_is_never_complete():
    stored("A")
    stored("C")
    client = FakeClient([[row("A")], [row("B")], [row("C")]])

    result = sync.run_sync(client, max_pages=2)

    assert client.pages_served == 2
    assert (result.outcome, result.complete, result.pages_read) == (
        "incomplete",
        False,
        2,
    )
    assert Btb.objects.get(no="C").missing_walks == 0
    assert Btb.objects.filter(no="B").exists()
    run = SyncRun.objects.get()
    assert (run.outcome, run.complete) == ("incomplete", False)


def test_max_pages_reaching_the_real_end_is_still_not_complete():
    stored("B")

    result = sync.run_sync(FakeClient([[row("A")]]), max_pages=5)

    assert result.complete is False
    assert Btb.objects.get(no="B").missing_walks == 0


def test_a_failed_detail_is_not_written_counted_and_retried_next_time():
    client = FakeClient([[row("A"), row("B")]], bad_details={"A"})

    result = sync.run_sync(client)

    assert not Btb.objects.filter(no="A").exists()
    assert Btb.objects.filter(no="B").exists()
    assert (result.failed_details, result.new, result.outcome) == (1, 1, "ok")
    assert SyncRun.objects.get().failed_details == 1

    again = FakeClient([[row("A"), row("B")]])
    sync.run_sync(again)
    assert again.requested == ["A"]
    assert Btb.objects.filter(no="A").exists()


def test_a_failed_detail_of_a_stored_btb_leaves_it_as_it_was_and_seen():
    stored("A", missing_walks=1)
    stored("B")
    client = FakeClient(
        [[row("A", gtips=("010129000019",)), row("B")]],
        bad_details={"A"},
    )

    sync.run_sync(client)

    a = Btb.objects.get(no="A")
    assert a.description == "eski"
    assert codes_of("A") == {CODE}
    assert a.missing_walks == 0


def test_dry_run_reads_and_reports_but_writes_nothing():
    stored("A")
    stored("B")
    stored("C", valid_from=date(2024, 1, 1))
    client = FakeClient([[row("B"), row("C"), row("N")]])

    result = sync.run_sync(client, dry_run=True)

    assert (result.new, result.changed, result.pages_read) == (1, 1, 1)
    assert client.requested == []
    assert not Btb.objects.filter(no="N").exists()
    assert Btb.objects.get(no="A").missing_walks == 0
    assert Btb.objects.get(no="C").validity_start == date(2024, 1, 1)
    assert SyncRun.objects.count() == 0


def test_a_complete_walk_counts_hidden_in_a_dry_run_without_hiding():
    stored("A", missing_walks=1)
    stored("B")

    result = sync.run_sync(FakeClient([[row("B")]]), dry_run=True)

    assert result.hidden == 1
    assert Btb.objects.get(no="A").missing_walks == 1


def test_an_old_complete_walk_warns_sentry_before_the_run(monkeypatch):
    messages = []
    monkeypatch.setattr(
        sync.sentry_sdk,
        "capture_message",
        lambda message, level=None: messages.append((message, level)),
    )
    complete_run(ago=timedelta(days=4))

    sync.run_sync(FakeClient([[row("A")]]))

    assert len(messages) == 1
    assert messages[0][1] == "warning"


def test_a_recent_complete_walk_does_not_warn(monkeypatch):
    messages = []
    monkeypatch.setattr(
        sync.sentry_sdk,
        "capture_message",
        lambda message, level=None: messages.append(message),
    )
    complete_run(ago=timedelta(days=2))

    sync.run_sync(FakeClient([[row("A")]]))

    assert messages == []


def test_an_incomplete_run_does_not_reset_the_staleness_clock(monkeypatch):
    messages = []
    monkeypatch.setattr(
        sync.sentry_sdk,
        "capture_message",
        lambda message, level=None: messages.append(message),
    )
    complete_run(ago=timedelta(days=4))
    SyncRun.objects.create(finished_at=timezone.now(), outcome="incomplete")

    sync.run_sync(FakeClient([[row("A")]]))

    assert len(messages) == 1


def never_complete_run(started_ago, *, outcome="failed"):
    run = SyncRun.objects.create(finished_at=timezone.now(), outcome=outcome)
    SyncRun.objects.filter(pk=run.pk).update(
        started_at=timezone.now() - started_ago,
    )
    return run


@pytest.fixture
def messages(monkeypatch):
    found = []
    monkeypatch.setattr(
        sync.sentry_sdk,
        "capture_message",
        lambda message, level=None: found.append(message),
    )
    return found


def test_no_complete_walk_for_over_three_days_since_the_first_run_warns(messages):
    never_complete_run(timedelta(days=3, hours=1))
    never_complete_run(timedelta(hours=5))

    sync.run_sync(FakeClient([[row("A")]]))

    assert len(messages) == 1
    assert "No complete BTB walk yet" in messages[0]


def test_no_complete_walk_but_the_first_run_under_three_days_ago_is_quiet(messages):
    never_complete_run(timedelta(days=2, hours=23))

    sync.run_sync(FakeClient([[row("A")]]))

    assert messages == []


def test_the_very_first_run_does_not_warn(messages):
    sync.run_sync(FakeClient([[row("A")]]))

    assert messages == []


def test_never_and_stale_warnings_do_not_come_together(messages):
    complete_run(ago=timedelta(days=4))
    never_complete_run(timedelta(days=9))

    sync.run_sync(FakeClient([[row("A")]]))

    assert messages == ["No complete BTB walk for more than 3 days"]


# ---- the command ----


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse():
        msg = "the command asked for the real client"
        raise AssertionError(msg)

    monkeypatch.setattr(sync_btb, "make_client", refuse)


def run_command(client, *args):
    out = StringIO()
    sync_btb.make_client = lambda: client
    call_command("sync_btb", *args, stdout=out)
    return out.getvalue()


def test_the_command_prints_a_one_line_summary():
    stored("B")
    client = FakeClient([[row("A"), row("B")]])

    output = run_command(client)

    assert output.strip() == (
        "Pages: 1, New: 1, Changed: 0, Hidden: 0, Failed details: 0"
    )


def test_the_command_runs_with_btb_enabled_off(settings):
    settings.BTB_ENABLED = False

    run_command(FakeClient([[row("A")]]))

    assert Btb.objects.filter(no="A").exists()


def test_the_command_exits_non_zero_when_the_page_is_unexpected():
    client = FakeClient([[row("A")], [row("B")]], fail_after=1)

    with pytest.raises(CommandError):
        run_command(client)

    assert SyncRun.objects.get().outcome == "failed"


def test_the_command_passes_dry_run_and_max_pages():
    client = FakeClient([[row("A")], [row("B")]])

    run_command(client, "--dry-run")
    assert Btb.objects.count() == 0

    run_command(client, "--max-pages", "1")
    assert list(Btb.objects.values_list("no", flat=True)) == ["A"]


def test_the_command_refuses_a_max_pages_below_one():
    with pytest.raises(CommandError):
        run_command(FakeClient([]), "--max-pages", "0")


def test_the_command_exits_non_zero_after_an_unbelievable_walk():
    for i in range(10):
        stored(f"B{i}")
    complete_run(rows_seen=10)
    client = FakeClient([[row("B0"), row("B1")]])

    with pytest.raises(CommandError):
        run_command(client)

    run = SyncRun.objects.order_by("-id").first()
    assert (run.outcome, run.complete, run.hidden) == ("incomplete", False, 0)
    assert dict(Btb.objects.values_list("no", "missing_walks")) == {
        f"B{i}": 0 for i in range(10)
    }


def test_the_command_exits_zero_after_a_max_pages_run():
    for i in range(10):
        stored(f"B{i}")
    complete_run(rows_seen=10)

    run_command(FakeClient([[row("B0")], [row("B1")]]), "--max-pages", "1")

    assert SyncRun.objects.order_by("-id").first().outcome == "incomplete"
