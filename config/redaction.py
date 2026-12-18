"""Masks personal data in text bound for a log or for Sentry.

E-mail addresses, IP addresses, tokens and verification codes are recognised by
their shape or by the name in front of them. A bare secret with neither cannot be
recognised, so do not log one.
"""

import ipaddress
import logging
import re

FILTERED = "[Filtered]"

_EMAIL = re.compile(
    r"(?<![\w.+'%-])[\w.+'%-]+(?:@|%40)(?:[\w-]+\.)+(?:xn--[\w-]+|[^\W\d_]{2,})",
)
_IPV6 = re.compile(
    r"(?<![\w:.])(?:[0-9a-f]{0,4}:){2,7}"
    r"(?:(?:\d{1,3}\.){3}\d{1,3}|[0-9a-f]{0,4})(?!\w)",
    re.IGNORECASE,
)
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\w)")
_BEARER = re.compile(r"\b(bearer\s+)[\w.~+/=-]+", re.IGNORECASE)
_NAMED_SECRET = re.compile(
    r"""(\b(?:[\w-]*(?:token|password|passwd|secret)|sessionid|code|key|otp)"""
    r"""["']?\s*[=:]\s*["']?)[^\s"'&,;(){}\[\]]+""",
    re.IGNORECASE,
)
# allauth's links carry the secret in the path.
_PATH_SECRET = re.compile(r"(/(?:reset/key|confirm-email)/)[^/\s\"'?]+")
_QUERY = re.compile(r"(?<=[^\s?])\?(?=[^\s\"'<>#?]*=)[^\s\"'<>#]+")


def _mask_ipv6(match: re.Match) -> str:
    candidate = match[0]
    if candidate.strip(":"):
        # A colon that ends the sentence is not part of the address.
        for address in (candidate, candidate.removesuffix(":")):
            try:
                ipaddress.ip_address(address)
            except ValueError:
                continue
            return "[ip]" + candidate[len(address) :]
    return candidate


def redact(text: str) -> str:
    text = _EMAIL.sub("[email]", text)
    text = _IPV6.sub(_mask_ipv6, text)
    text = _IPV4.sub("[ip]", text)
    text = _BEARER.sub(rf"\1{FILTERED}", text)
    text = _NAMED_SECRET.sub(rf"\1{FILTERED}", text)
    text = _PATH_SECRET.sub(rf"\1{FILTERED}", text)
    return _QUERY.sub(f"?{FILTERED}", text)


class RedactingFormatter(logging.Formatter):
    """Masks the finished line, so arguments and tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
