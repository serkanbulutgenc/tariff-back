"""The daily clean-up of unverified and unused Hesaps (tariff-infra#72)."""

import smtplib
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from io import StringIO

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError
from django.core.management import call_command
from django.utils import timezone

from apps.members.cleanup import clean_up_accounts
from apps.members.models import InactivityWarning
from tests.factories import UserFactory
from tests.test_auth import register
from tests.test_auth import session

pytestmark = pytest.mark.django_db

NOW = datetime(2030, 6, 15, 3, 0, tzinfo=UTC)
TWO_YEARS_AGO = datetime(2028, 6, 15, 3, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def _membership_on(settings):
    settings.MEMBERSHIP_ENABLED = True


def account(*, verified=True, joined=None, login=None, **fields):
    """A Hesap as sign-up leaves it: a user and its address."""
    user = UserFactory.create(
        date_joined=joined or TWO_YEARS_AGO - 100 * DAY,
        last_login=login,
        **fields,
    )
    EmailAddress.objects.create(
        user=user,
        email=user.email,
        verified=verified,
        primary=True,
    )
    return user


def exists(user):
    return get_user_model().objects.filter(pk=user.pk).exists()


def warned(user, at):
    InactivityWarning.objects.create(user=user, sent_at=at)


@pytest.mark.parametrize(
    ("age", "kept"),
    [
        (7 * DAY - SECOND, True),
        (7 * DAY, True),
        (7 * DAY + SECOND, False),
    ],
)
def test_a_never_verified_hesap_is_deleted_after_7_days(age, kept):
    user = account(verified=False, joined=NOW - age)

    clean_up_accounts(NOW)

    assert exists(user) is kept
    assert not mail.outbox


def test_a_hesap_with_any_verified_address_is_not_unverified():
    # A pending e-mail change leaves an unverified address next to the old one.
    user = account(joined=NOW - 30 * DAY, login=NOW - DAY)
    EmailAddress.objects.create(user=user, email="new@example.com", verified=False)

    clean_up_accounts(NOW)

    assert exists(user)


def test_a_user_that_never_signed_up_is_left_alone():
    # Made by hand, without an address record: not a Hesap.
    user = UserFactory.create(date_joined=TWO_YEARS_AGO - DAY, last_login=None)

    clean_up_accounts(NOW)

    assert exists(user)
    assert not mail.outbox


@pytest.mark.parametrize(
    ("login", "warns"),
    [
        (TWO_YEARS_AGO + SECOND, False),
        (TWO_YEARS_AGO, True),
        (TWO_YEARS_AGO - SECOND, True),
    ],
)
def test_two_years_without_a_login_brings_a_warning(login, warns):
    user = account(login=login)

    clean_up_accounts(NOW)

    assert exists(user)
    assert [message.to for message in mail.outbox] == ([[user.email]] if warns else [])
    assert InactivityWarning.objects.filter(user=user, sent_at=NOW).exists() is warns


def test_on_29_february_two_years_ago_is_28_february():
    now = datetime(2028, 2, 29, 3, 0, tzinfo=UTC)
    due = account(login=datetime(2026, 2, 28, 3, 0, tzinfo=UTC))
    not_yet = account(login=datetime(2026, 2, 28, 3, 0, 1, tzinfo=UTC))

    clean_up_accounts(now)

    assert [message.to for message in mail.outbox] == [[due.email]]
    assert exists(not_yet)


@pytest.mark.parametrize(
    ("joined", "warns"),
    [(TWO_YEARS_AGO, True), (TWO_YEARS_AGO + SECOND, False)],
)
def test_without_any_login_the_sign_up_date_counts(joined, warns):
    account(joined=joined)

    clean_up_accounts(NOW)

    assert bool(mail.outbox) is warns


def test_the_warning_is_plain_turkish_text_without_links():
    account()

    clean_up_accounts(NOW)

    (message,) = mail.outbox
    assert message.subject.startswith("GTİP Tarife Bilgi: ")
    assert message.content_subtype == "plain"
    assert "30 gün" in message.body
    assert "2 yıl" in message.body
    assert "http" not in message.body


def test_the_warning_is_sent_once():
    account()

    clean_up_accounts(NOW)
    clean_up_accounts(NOW + DAY)

    assert len(mail.outbox) == 1


@pytest.mark.parametrize(
    ("after_warning", "kept"),
    [
        (30 * DAY - SECOND, True),
        (30 * DAY, False),
        (30 * DAY + SECOND, False),
    ],
)
def test_the_hesap_is_deleted_30_days_after_the_warning(after_warning, kept):
    user = account()
    clean_up_accounts(NOW)

    clean_up_accounts(NOW + after_warning)

    assert exists(user) is kept
    assert len(mail.outbox) == 1


def test_a_login_after_the_warning_keeps_the_hesap():
    user = account()
    clean_up_accounts(NOW)
    get_user_model().objects.filter(pk=user.pk).update(last_login=NOW + DAY)

    clean_up_accounts(NOW + 60 * DAY)

    assert exists(user)


def test_an_old_warning_does_not_count_after_a_later_login():
    later_login = TWO_YEARS_AGO - DAY
    user = account(login=later_login)
    warned(user, later_login - DAY)

    clean_up_accounts(NOW)

    # Warned again, with a new 30 days.
    assert exists(user)
    assert len(mail.outbox) == 1
    assert InactivityWarning.objects.get(user=user).sent_at == NOW


def refuse(*args, **kwargs):
    raise smtplib.SMTPRecipientsRefused({"uye@example.com": (550, b"no")})


def test_a_failed_warning_does_not_lead_to_deletion(monkeypatch, caplog):
    user = account(email="uye@example.com")
    unverified = account(verified=False, joined=NOW - 8 * DAY)
    with monkeypatch.context() as patch:
        patch.setattr("django.core.mail.EmailMessage.send", refuse)
        result = clean_up_accounts(NOW)

    assert result.failed_warnings == 1
    assert not InactivityWarning.objects.exists()
    # The rest of the run still happened.
    assert not exists(unverified)
    assert "uye@example.com" not in caplog.text

    clean_up_accounts(NOW + 31 * DAY)

    # Warned now, not deleted.
    assert exists(user)
    assert len(mail.outbox) == 1


@pytest.mark.parametrize("field", ["is_staff", "is_superuser"])
@pytest.mark.parametrize("verified", [True, False])
def test_staff_are_never_deleted_or_warned(field, verified):
    user = account(verified=verified, **{field: True})
    warned(user, NOW - 60 * DAY)

    clean_up_accounts(NOW)

    assert exists(user)
    assert not mail.outbox


def test_with_membership_off_nothing_is_deleted_or_sent(settings):
    settings.MEMBERSHIP_ENABLED = False
    unverified = account(verified=False, joined=NOW - 30 * DAY)
    unused = account()
    warned(unused, NOW - 60 * DAY)

    clean_up_accounts(NOW)

    assert exists(unverified)
    assert exists(unused)
    assert not mail.outbox


def test_after_membership_was_off_the_30_days_start_again(settings):
    # Nobody could log in, so an earlier warning does not count.
    user = account()
    clean_up_accounts(NOW)
    settings.MEMBERSHIP_ENABLED = False
    clean_up_accounts(NOW + DAY)
    settings.MEMBERSHIP_ENABLED = True

    clean_up_accounts(NOW + 60 * DAY)

    assert exists(user)
    assert len(mail.outbox) == 2


def test_an_oturum_in_use_counts_as_a_login(client, monkeypatch):
    # A used Oturum never ends, so its Üye never logs in again.
    cache.clear()
    token = register(client)
    users = get_user_model().objects
    users.update(last_login=timezone.now() - timedelta(days=1000))
    later = timezone.now().timestamp() + 25 * 60 * 60
    monkeypatch.setattr("time.time", lambda: later)

    session(client, token)

    assert timezone.now() - users.get().last_login < timedelta(minutes=1)


def test_the_command_reports_counts_only():
    account(verified=False, joined=timezone.now() - 8 * DAY)
    user = account(joined=timezone.now() - 1000 * DAY)
    out = StringIO()

    call_command("clean_up_accounts", stdout=out)

    assert "1" in out.getvalue()
    assert user.email not in out.getvalue()
    assert get_user_model().objects.count() == 1


def test_the_command_fails_when_a_warning_could_not_be_sent(monkeypatch):
    # So that the monitor gets no ping.
    account(joined=timezone.now() - 1000 * DAY)
    monkeypatch.setattr("django.core.mail.EmailMessage.send", refuse)

    with pytest.raises(CommandError, match="1"):
        call_command("clean_up_accounts", stdout=StringIO())


def test_the_command_succeeds_with_membership_off(settings):
    settings.MEMBERSHIP_ENABLED = False
    out = StringIO()

    call_command("clean_up_accounts", stdout=out)

    assert "MEMBERSHIP_ENABLED" in out.getvalue()
