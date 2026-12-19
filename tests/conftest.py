from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from apps.search.client import get_client

if TYPE_CHECKING:
    from collections.abc import Iterator

    from elasticsearch import Elasticsearch


@pytest.fixture(autouse=True)
def _media_storage(settings, tmp_path) -> None:
    settings.MEDIA_ROOT = str(tmp_path)


@pytest.fixture(autouse=True)
def _deletion_ledger(settings, tmp_path) -> None:
    settings.DELETION_LEDGER = str(tmp_path / "ledger" / "deletions.log")


@pytest.fixture
def es() -> Iterator[Elasticsearch]:
    client = get_client()
    yield client
    client.close()
