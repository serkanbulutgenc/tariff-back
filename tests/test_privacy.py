"""No personal data in logs or in Sentry events (tariff-infra#61)."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import sentry_sdk
from django.conf import settings
from sentry_sdk.transport import Transport

from config.redaction import RedactingFormatter
from config.redaction import redact
from config.sentry import scrub_event
from config.sentry import sentry_options

EMAIL = "uye@example.com"


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        (f"Key (email)=({EMAIL}) already exists.", EMAIL),
        ("to <şükrü.o'neil+etiket@posta.örnek.com.tr>", "örnek"),
        ("GET /x/uye%40example.com", "example.com"),
        ("Invalid request from ip=203.0.113.7: bad", "203.0.113.7"),
        ("client 2001:db8::8a2e:370:7334: closed", "8a2e"),
        ("client ::ffff:203.0.113.7", "203.0.113"),
        ("Authorization: Bearer abc.def-123", "abc.def-123"),
        ("X-Session-Token: s3ss10nk3y", "s3ss10nk3y"),
        ("{'session_token': 's3ss10nk3y'}", "s3ss10nk3y"),
        ('{"code": "483920"}', "483920"),
        ("password=hunter2&x=1", "hunter2"),
        ("Not Found: /accounts/password/reset/key/1-abc-def/", "1-abc-def"),
        ("Error handling request /api/v1/search?q=gizli", "gizli"),
    ],
)
def test_redact_removes_personal_data(text, secret):
    assert secret not in redact(text)


@pytest.mark.parametrize(
    "text",
    [
        "Unhandled API error",
        "2026-12-18 12:34:56,789 worker 4242 booted",
        "GTİP 8471.30.00.00.00 not found",
        "tariff-code@1.2.3",
        "Is the request valid? status=200",
    ],
)
def test_redact_leaves_ordinary_text(text):
    assert redact(text) == text


def test_scrub_event_drops_what_identifies_a_visitor():
    event = {
        "user": {"id": 7, "ip_address": "203.0.113.7"},
        "request": {
            "method": "POST",
            "url": "https://api.example.com/api/v1/search?q=gizli",
            "query_string": "q=gizli",
            "cookies": {"sessionid": "abc"},
            "headers": {"Authorization": "Bearer abc"},
            "data": {"email": EMAIL},
            "env": {"REMOTE_ADDR": "203.0.113.7"},
        },
    }

    assert scrub_event(event, {}) == {
        "request": {
            "method": "POST",
            "url": "https://api.example.com/api/v1/search",
        },
    }


def test_scrub_event_masks_every_text_in_the_event():
    event = {
        "message": EMAIL,
        "logentry": {"message": "to %s", "params": [EMAIL], "formatted": EMAIL},
        "exception": {
            "values": [
                {
                    "type": "IntegrityError",
                    "value": f"duplicate {EMAIL}",
                    "stacktrace": {"frames": [{"vars": {"email": EMAIL}}]},
                },
            ],
        },
        "breadcrumbs": {
            "values": [
                {
                    "message": EMAIL,
                    "data": {
                        "url": "http://elasticsearch:9200/gtip/_search",
                        "http.query": "q=gizli",
                        "http.fragment": "gizli",
                        "code": "483920",
                    },
                },
            ],
        },
        "extra": {EMAIL: "key", "token": "s3ss10nk3y"},
    }

    text = json.dumps(scrub_event(event, {}))

    for secret in (EMAIL, "gizli", "483920", "s3ss10nk3y", '"vars"'):
        assert secret not in text


def test_scrub_event_accepts_an_event_without_those_parts():
    assert scrub_event({"level": "error"}, {}) == {"level": "error"}


def fail(message):
    raise ValueError(message)


class Captured(Transport):
    def __init__(self):
        super().__init__()
        self.events = []
        self.sent = b""

    def capture_envelope(self, envelope):
        self.sent += envelope.serialize()
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)


@pytest.fixture
def sentry():
    transport = Captured()
    with sentry_sdk.isolation_scope():
        client = sentry_sdk.Client(
            **sentry_options("https://key@sentry.invalid/1"),
            transport=transport,
        )
        with sentry_sdk.new_scope() as scope:
            scope.set_client(client)
            yield transport
        client.close()


def test_no_personal_data_leaves_through_the_sdk(sentry):
    sentry_sdk.set_user({"id": 7, "email": EMAIL})
    sentry_sdk.add_breadcrumb(message=f"mail to {EMAIL}", data={"to": EMAIL})
    email = EMAIL
    try:
        fail(f"duplicate {email}")
    except ValueError:
        logging.getLogger("tests.privacy").exception("failed for %s", email)

    sentry_sdk.flush()
    (event,) = sentry.events
    # Whatever else the SDK sends by itself must be clean too.
    assert EMAIL.encode() not in sentry.sent
    assert "user" not in event
    assert EMAIL not in json.dumps(event)
    assert "duplicate [email]" in json.dumps(event)


def test_console_log_masks_message_and_traceback(capsys):
    formatters: Any = settings.LOGGING["formatters"]
    assert formatters["verbose"]["class"] == "config.redaction.RedactingFormatter"
    try:
        fail(f"duplicate {EMAIL}")
    except ValueError:
        exc_info = sys.exc_info()
    args = ("203.0.113.7",)
    record = logging.LogRecord("x", 40, __file__, 1, "from %s", args, exc_info)

    text = RedactingFormatter("%(message)s").format(record)

    assert EMAIL not in text
    assert "203.0.113.7" not in text
    assert "duplicate [email]" in text
    # The record itself is left for the other handlers.
    assert record.args == ("203.0.113.7",)


PRODUCTION_PROBE = """
import json, logging, sys
import django
django.setup()
import sentry_sdk
from django.conf import settings

for name in ("django.request", "gunicorn.error", "config.errors"):
    logging.getLogger(name).error("probe uye@example.com")
options = sentry_sdk.get_client().options
logger, mail = logging.getLogger("django.request"), []
while logger:
    mail += [type(h).__name__ for h in logger.handlers if "Email" in type(h).__name__]
    logger = logger.parent if logger.propagate else None
print(json.dumps({
    "before_send": options["before_send"].__name__,
    "pii": options["send_default_pii"],
    "locals": options["include_local_variables"],
    "mail": mail,
}), file=sys.__stdout__)
sentry_sdk.get_client().close(timeout=0)
"""


def test_production_settings_use_the_scrubbers():
    env = os.environ | {
        "DJANGO_SETTINGS_MODULE": "config.settings.production",
        "DJANGO_SECRET_KEY": "x" * 50,
        "DJANGO_ADMIN_URL": "admin/",
        "DATABASE_URL": "postgres://u:p@localhost/x",
        "SENTRY_DSN": "https://key@sentry.invalid/1",
    }

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", PRODUCTION_PROBE],
        cwd=Path(__file__).parent.parent,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    assert json.loads(result.stdout.splitlines()[-1]) == {
        "before_send": "scrub_event",
        "pii": False,
        "locals": False,
        "mail": [],
    }
    assert result.stderr.count("probe [email]") == 3
    assert EMAIL not in result.stderr
