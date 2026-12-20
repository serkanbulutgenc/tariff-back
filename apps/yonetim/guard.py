"""Who is a Yönetici: a staff Hesap whose Oturum was opened with the code."""

from types import SimpleNamespace

from allauth.account.authentication import get_authentication_records
from allauth.mfa.models import Authenticator


def is_staff(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.is_staff)


def totp_of(user) -> Authenticator | None:
    return Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).first()


def is_yonetici(user, session) -> bool:
    """The code must be of the current authenticator: a reset ends it."""
    if not is_staff(user):
        return False
    totp = totp_of(user)
    if totp is None:
        return False
    records = get_authentication_records(SimpleNamespace(session=session), user)
    return any(
        record.get("method") == "mfa" and record.get("id") == totp.pk
        for record in records
    )
