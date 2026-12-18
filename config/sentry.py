"""Sentry settings: errors are reported, the visitor is not.

The counterpart of ``scrubEvent`` in the front end.
"""

from typing import Any

from sentry_sdk.integrations.django import DjangoIntegration

from .redaction import FILTERED
from .redaction import redact

# Values under these names are dropped whatever they look like.
_SECRET_KEYS = frozenset(
    {"authorization", "code", "cookie", "email", "ip", "ip_address", "otp"},
)
_SECRET_SUFFIXES = ("token", "password", "secret", "sessionid")
# Our own source code and package versions, which hold no visitor data.
_UNTOUCHED_KEYS = frozenset({"context_line", "pre_context", "post_context", "modules"})


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list | tuple):
        return [_scrub(item) for item in value]
    if not isinstance(value, dict):
        return value
    scrubbed = {}
    for key, item in value.items():
        name = str(key).lower()
        if name in _UNTOUCHED_KEYS:
            scrubbed[key] = item
        elif name in ("vars", "http.query", "http.fragment"):
            continue
        elif name in _SECRET_KEYS or name.endswith(_SECRET_SUFFIXES):
            scrubbed[key] = FILTERED
        else:
            scrubbed[redact(str(key))] = _scrub(item)
    return scrubbed


def scrub_event(event: Any, hint: Any) -> Any:
    """``before_send``: drop the visitor and the request, mask every text."""
    event.pop("user", None)
    if request := event.get("request"):
        for part in ("cookies", "data", "headers", "env", "query_string"):
            request.pop(part, None)
        if url := request.get("url"):
            request["url"] = url.partition("?")[0]
    return _scrub(event)


def sentry_options(dsn: str) -> dict[str, Any]:
    return {
        "dsn": dsn,
        "integrations": [DjangoIntegration()],
        # Personal data stays off: no user IPs, cookies or request bodies.
        "send_default_pii": False,
        # Local variables hold addresses, tokens and codes under any name.
        "include_local_variables": False,
        "before_send": scrub_event,
    }
