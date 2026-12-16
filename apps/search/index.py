"""The search index: one per edition, and an alias on the current one.

Every coded node and section is a document. Nothing keeps an index in step with
the database: it is rebuilt each time its edition is published.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from django.conf import settings
from elasticsearch import ApiError
from elasticsearch import TransportError
from elasticsearch.helpers import BulkIndexError
from elasticsearch.helpers import bulk

from apps.tariff.models import Level

from .client import get_client
from .stopwords import TURKISH_STOPWORDS

if TYPE_CHECKING:
    from collections.abc import Iterator

    from elasticsearch import Elasticsearch

    from apps.tariff.models import Edition

PATH_SEPARATOR = " › "
# The API's last page ends here.
MAX_RESULT_WINDOW = 100_000
BUILD_TIMEOUT = 60

INDEX_SETTINGS = {
    "number_of_shards": 1,
    # A single node has nowhere to put a replica.
    "number_of_replicas": 0,
    "max_result_window": MAX_RESULT_WINDOW,
    "analysis": {
        "filter": {
            "turkish_lowercase": {"type": "lowercase", "language": "turkish"},
            "turkish_stop": {"type": "stop", "stopwords": TURKISH_STOPWORDS},
            "turkish_stemmer": {"type": "stemmer", "language": "turkish"},
        },
        "analyzer": {
            # The built-in "turkish" analyzer, but it keeps "diğer" and folds
            # after stemming, so "diger" finds "Diğerleri" too.
            "turkish_stemmed": {
                "tokenizer": "standard",
                "filter": [
                    "apostrophe",
                    "turkish_lowercase",
                    "turkish_stop",
                    "turkish_stemmer",
                    "asciifolding",
                ],
            },
            # No stemming; "cay" finds "çay", and "I", "İ", "ı" and "i" are one.
            "turkish_folded": {
                "tokenizer": "standard",
                "filter": ["apostrophe", "turkish_lowercase", "asciifolding"],
            },
        },
    },
}


def _text() -> dict:
    return {
        "type": "text",
        "analyzer": "turkish_stemmed",
        "fields": {"folded": {"type": "text", "analyzer": "turkish_folded"}},
    }


INDEX_MAPPINGS = {
    "dynamic": "strict",
    "properties": {
        "edition": {"type": "short"},
        "level": {"type": "keyword"},
        # Coded nodes have a code, sections a number.
        "code": {"type": "keyword"},
        "no": {"type": "short"},
        "name": _text(),
        "path": _text(),
        "description": {"type": "text", "index": False},
    },
}


class SearchIndexError(Exception):
    """Elasticsearch could not build an index or move the alias."""


def alias_name() -> str:
    return f"{settings.SEARCH_INDEX_PREFIX}-current"


def build_index(edition: Edition) -> str:
    """Index ``edition`` under a new name and return it. The alias stays put."""
    name = f"{settings.SEARCH_INDEX_PREFIX}-{edition.year}-{uuid4().hex[:12]}"
    try:
        with get_client(request_timeout=BUILD_TIMEOUT) as client:
            _delete_unused(client, edition.year)
            client.indices.create(
                index=name,
                settings=INDEX_SETTINGS,
                mappings=INDEX_MAPPINGS,
            )
            bulk(client, _documents(edition, name))
            client.indices.refresh(index=name)
    except (ApiError, TransportError, BulkIndexError) as exc:
        raise SearchIndexError(str(exc)) from exc
    return name


def switch_alias(index: str) -> None:
    """Move the alias to ``index`` in one atomic step."""
    alias = alias_name()
    actions: list[dict] = [
        {
            "remove": {
                "index": f"{settings.SEARCH_INDEX_PREFIX}-*",
                "alias": alias,
                "must_exist": False,
            },
        },
        {"add": {"index": index, "alias": alias}},
    ]
    try:
        with get_client() as client:
            client.indices.update_aliases(actions=actions)
    except (ApiError, TransportError) as exc:
        raise SearchIndexError(str(exc)) from exc


def _delete_unused(client: Elasticsearch, year: int) -> None:
    """Drop the year's earlier indexes, except one the alias still points at."""
    pattern = f"{settings.SEARCH_INDEX_PREFIX}-{year}-*"
    found = client.indices.get(index=pattern, allow_no_indices=True)
    for name, index in found.items():
        if alias_name() not in index["aliases"]:
            client.indices.delete(index=name)


def _documents(edition: Edition, index: str) -> Iterator[dict]:
    # Names of the rows above the current one; path order is depth-first.
    names: list[str] = []
    for node in edition.nodes.order_by("path").iterator():
        del names[node.depth - 1 :]
        if node.level != Level.GROUPING:
            yield {
                "_index": index,
                "edition": edition.year,
                "level": node.level,
                "code": node.code or None,
                "no": node.section_no,
                "name": node.name,
                "path": PATH_SEPARATOR.join(names),
                "description": node.description_detail,
            }
        names.append(node.name.rstrip().removesuffix(":").rstrip())
