"""A dump of the database, taken before a tariff import writes anything.

The same format as deploy.sh's and backup.sh's, so ``scripts/restore.sh`` loads it.
"""

import logging
import os
import subprocess
from datetime import UTC
from datetime import datetime
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

KEEP = 5
TIMEOUT = 5 * 60


class DumpError(Exception):
    """No dump was made, so nothing may be written."""


def dump_directory() -> Path:
    return Path(settings.TARIFF_SOURCES) / "dumps"


def dump_database(label: str) -> str:
    """Return the dump's file name. Raise ``DumpError``: nothing is left behind."""
    directory = dump_directory()
    name = f"before-{label}-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.dump"
    final = directory / name
    partial = directory / f"{name}.part"
    database = settings.DATABASES["default"]
    env = os.environ | {
        "PGHOST": str(database.get("HOST") or ""),
        "PGPORT": str(database.get("PORT") or ""),
        "PGUSER": str(database.get("USER") or ""),
        "PGPASSWORD": str(database.get("PASSWORD") or ""),
    }
    try:
        directory.mkdir(parents=True, exist_ok=True)
        subprocess.run(  # noqa: S603
            [  # noqa: S607
                "pg_dump",
                "--format",
                "custom",
                "--file",
                str(partial),
                str(database["NAME"]),
            ],
            env={key: value for key, value in env.items() if value},
            check=True,
            capture_output=True,
            timeout=TIMEOUT,
        )
        if partial.stat().st_size == 0:
            msg = "the dump is empty"
            raise DumpError(msg)  # noqa: TRY301
        partial.rename(final)
    except (OSError, subprocess.SubprocessError, DumpError) as exc:
        # What pg_dump said holds no row of data, only why it stopped.
        stderr = getattr(exc, "stderr", b"") or b""
        logger.error(  # noqa: TRY400
            "database dump failed: %s %s",
            type(exc).__name__,
            stderr.decode(errors="replace")[:500],
        )
        partial.unlink(missing_ok=True)
        msg = "Veritabanı dökümü alınamadı."
        raise DumpError(msg) from exc
    _prune(directory)
    return name


def _prune(directory: Path) -> None:
    for old in sorted(directory.glob("before-*.dump"), key=_modified)[:-KEEP]:
        old.unlink(missing_ok=True)


def _modified(path: Path) -> float:
    return path.stat().st_mtime
