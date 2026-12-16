"""Search the current edition: by code prefix, or by Turkish words."""

from __future__ import annotations

import re

from elasticsearch import ApiError
from elasticsearch import TransportError

from .client import get_client
from .index import alias_name

PAGE_SIZE = 20
# A visitor is waiting: give up quickly and say that search is unavailable.
SEARCH_TIMEOUT = 3

CODE_QUERY = re.compile(r"[0-9\s.\-]+")
WORD = re.compile(r"\w+(?:['’]\w+)*")

# What a word is worth where it is found: its own name counts three times the
# path, and a stemmed match twice a folded one.
FIELD_WEIGHTS = {"name": 6, "name.folded": 3, "path": 2, "path.folded": 1}


class SearchUnavailableError(Exception):
    pass


def search(text: str, page: int) -> dict:
    """One page of matches: ``{count, page, page_size, results}``."""
    request = _request(text.strip())
    count, hits = 0, []
    if request:
        try:
            with get_client(
                request_timeout=SEARCH_TIMEOUT,
                max_retries=0,
            ) as client:
                response = client.search(
                    index=alias_name(),
                    from_=(page - 1) * PAGE_SIZE,
                    size=PAGE_SIZE,
                    track_total_hits=True,
                    **request,
                )
        except (ApiError, TransportError) as exc:
            raise SearchUnavailableError from exc
        count = response["hits"]["total"]["value"]
        hits = [hit["_source"] for hit in response["hits"]["hits"]]
    return {
        "count": count,
        "page": page,
        "page_size": PAGE_SIZE,
        "results": [
            {
                "code": hit["code"] or str(hit["no"]),
                "level": hit["level"],
                "name": hit["name"],
                "path": hit["path"],
                "edition": hit["edition"],
            }
            for hit in hits
        ],
    }


def _request(text: str) -> dict | None:
    """The query and sort for ``text``, or None if it cannot match anything."""
    if CODE_QUERY.fullmatch(text):
        digits = re.sub(r"[^0-9]", "", text)
        if not digits:
            return None
        return {"query": {"prefix": {"code": digits}}, "sort": [{"code": "asc"}]}
    words = WORD.findall(text)
    if not words:
        return None
    return {
        "query": {"bool": {"must": [_word(word) for word in words]}},
        # Equal scores go by code; sections, which have none, by number.
        "sort": ["_score", {"code": {"order": "asc", "missing": "_first"}}, "no"],
    }


def _word(word: str) -> dict:
    """The word must be in the name or the path; its best field sets the score."""
    return {
        "dis_max": {
            "queries": [
                {
                    "constant_score": {
                        "filter": {"match": {field: word}},
                        "boost": weight,
                    },
                }
                for field, weight in FIELD_WEIGHTS.items()
            ],
        },
    }
