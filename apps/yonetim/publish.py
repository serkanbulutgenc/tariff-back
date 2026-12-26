"""Publishing an edition and going back to an earlier one from the panel
(tariff-infra#109).

Both are ``publish_edition``: the command's own code, run by the worker, so the
search index and the saved Kod snapshots change exactly as they do there. What the
panel adds is the confirmation: the year typed, and a fresh code of the
authenticator app. Nothing here logs an e-mail address; the Hesap is its id.
"""

import logging
from http import HTTPStatus

from allauth.mfa.totp.internal.auth import TOTP
from django.core.cache import cache

from apps.search.index import SearchIndexError
from apps.tariff.models import Edition
from apps.tariff.publishing import PublishError
from apps.tariff.publishing import publish_edition
from config.errors import ApiError

from .guard import totp_of
from .models import TariffJob

logger = logging.getLogger(__name__)

# Wrong codes per Hesap: the code is six digits, so guessing must be slow.
MAX_WRONG = 5
WRONG_WINDOW = 15 * 60

NO_EDITION = "Cetvel Sürümü bulunamadı; hiçbir şey değişmedi."
NO_INDEX = "Arama indeksi kurulamadı; hiçbir şey değişmedi."


def _key(user_id: int) -> str:
    return f"yonetim.publish.wrong?user={user_id}"


def is_locked(user_id: int) -> bool:
    return cache.get(_key(user_id), 0) >= MAX_WRONG


def code_is_good(user, code: str) -> bool:
    """A code of the Hesap's authenticator, one that was not used before.

    The login's code counts as used, so the Yönetici waits for the next one.
    """
    totp = totp_of(user)
    if totp is not None and TOTP(totp).validate_code(code.strip()):
        cache.delete(_key(user.pk))
        return True
    key = _key(user.pk)
    cache.add(key, 0, timeout=WRONG_WINDOW)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=WRONG_WINDOW)
    return False


def require_code(user, code: str) -> None:
    """Raise unless ``code`` is good. Call it last of the checks: it spends it."""
    if is_locked(user.pk):
        raise ApiError(
            HTTPStatus.TOO_MANY_REQUESTS,
            "too_many_codes",
            "Çok fazla yanlış kod girildi; biraz sonra yeniden deneyin.",
        )
    if not code_is_good(user, code):
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "bad_code",
            "Kod geçersiz ya da daha önce kullanılmış. Doğrulayıcı uygulamadaki "
            "yeni kodu bekleyip yeniden girin.",
        )


def publish_for(tariff: TariffJob) -> str:
    """Run in the worker. Returns the report; raises ``Refused`` with the reason."""
    try:
        edition = publish_edition(tariff.year)
    except Edition.DoesNotExist as exc:
        raise Refused(NO_EDITION) from exc
    except PublishError as exc:
        raise Refused(str(exc)) from exc
    except SearchIndexError as exc:
        logger.warning("publish %s: the search index failed", tariff.year)
        raise Refused(NO_INDEX) from exc
    # The Hesap's id only.
    logger.info(
        "edition %s is current (%s) by account %s, job %s",
        edition.year,
        tariff.kind,
        tariff.actor_id,
        tariff.job_id,
    )
    if tariff.kind == TariffJob.Kind.ROLLBACK:
        return f"{edition.year} Cetvel Sürümü yeniden Geçerli."
    return f"{edition.year} Cetvel Sürümü yayında."


class Refused(Exception):  # noqa: N818
    """Nothing was changed; the message is for the panel."""
