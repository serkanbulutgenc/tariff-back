"""Search the current edition: by code prefix, by Turkish words, or both.

The last word may be half typed. If nothing matches, words are tried again
allowing for typos, and the results are called similar ones.
"""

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
# A code before some words: "0901 kahve", "0901.11 kahve". Fewer digits are
# more likely part of a goods name ("50 kg").
LEADING_CODE = re.compile(r"(\d[\d.\-]*)\s+(.+)", re.DOTALL)
MIN_LEADING_CODE_DIGITS = 4

# What a word is worth where it is found: its own name counts three times the
# path, and a stemmed match twice a folded one.
FIELD_WEIGHTS = {"name": 6, "name.folded": 3, "path": 2, "path.folded": 1}
# A word that only begins like a half-typed one is worth less than any whole
# match. Folded fields only: a half-typed word cannot be stemmed reliably.
PREFIX_WEIGHTS = {"name.folded": 0.5, "path.folded": 0.25}
STEMMED_FIELDS = ("name", "path")


class SearchUnavailableError(Exception):
    pass


def search(text: str, page: int) -> dict:
    """One page of matches: ``{count, page, page_size, similar, results}``."""
    count, hits, similar = 0, [], False
    attempts = _attempts(text.strip())
    if attempts:
        try:
            with get_client(
                request_timeout=SEARCH_TIMEOUT,
                max_retries=0,
            ) as client:
                for request, is_similar in attempts:
                    response = client.search(
                        index=alias_name(),
                        from_=(page - 1) * PAGE_SIZE,
                        size=PAGE_SIZE,
                        track_total_hits=True,
                        **request,
                    )
                    # The total, not this page's hits: a page past the end
                    # must not turn into another kind of search.
                    count = response["hits"]["total"]["value"]
                    if count:
                        hits = [hit["_source"] for hit in response["hits"]["hits"]]
                        similar = is_similar
                        break
        except (ApiError, TransportError) as exc:
            raise SearchUnavailableError from exc
    return {
        "count": count,
        "page": page,
        "page_size": PAGE_SIZE,
        "similar": similar,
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


def _attempts(text: str) -> list[tuple[dict, bool]]:
    """The requests to try in turn, each with whether its matches are similar.

    Empty if ``text`` cannot match anything.
    """
    if CODE_QUERY.fullmatch(text):
        digits = _digits(text)
        if not digits:
            return []
        query = {"prefix": {"code": digits}}
        return [({"query": query, "sort": [{"code": "asc"}]}, False)]

    # The ways to read the text: (code prefix or None, words).
    readings = []
    if match := LEADING_CODE.fullmatch(text):
        digits = _digits(match[1])
        words = WORD.findall(match[2])
        if len(digits) >= MIN_LEADING_CODE_DIGITS and words:
            readings.append((digits, words))
    if words := WORD.findall(text):
        readings.append((None, words))

    exact = [(_words_request(code, words), False) for code, words in readings]
    fuzzy = [
        (_words_request(code, words, fuzzy=True), True)
        for code, words in readings
        if any(_may_be_mistyped(word) for word in words)
    ]
    return exact + fuzzy


def _digits(text: str) -> str:
    return re.sub(r"[^0-9]", "", text)


def _may_be_mistyped(word: str) -> bool:
    # A number one digit off is another number, not a typo.
    return not any(char.isdigit() for char in word)


def _words_request(code: str | None, words: list[str], *, fuzzy: bool = False) -> dict:
    """Every word must match; ``code``, if given, narrows to the codes under it."""
    query: dict = {
        "must": [
            _word(word, last=position == len(words), fuzzy=fuzzy)
            for position, word in enumerate(words, start=1)
        ],
    }
    if code:
        query["filter"] = [{"prefix": {"code": code}}]
    return {
        "query": {"bool": query},
        # Equal scores go by code; sections, which have none, by number.
        "sort": ["_score", {"code": {"order": "asc", "missing": "_first"}}, "no"],
    }


def _word(word: str, *, last: bool, fuzzy: bool) -> dict:
    """The word must be in the name or the path; its best field sets the score."""
    queries = [
        _constant({"match": {field: word}}, weight)
        for field, weight in FIELD_WEIGHTS.items()
    ]
    if last:
        queries += [
            _constant({"match_bool_prefix": {field: word}}, weight)
            for field, weight in PREFIX_WEIGHTS.items()
        ]
    if fuzzy and _may_be_mistyped(word):
        # Scored by Elasticsearch, so that a closer word comes first.
        queries += [_fuzzy(field, word) for field in FIELD_WEIGHTS]
        # Also the word as typed against the stems: stemming a misspelling can
        # mangle it, and unstemmed it is too far from a plural goods name.
        queries += [
            _fuzzy(field, word, analyzer="turkish_folded") for field in STEMMED_FIELDS
        ]
    return {"dis_max": {"queries": queries}}


def _fuzzy(field: str, word: str, **options: str) -> dict:
    match = {"query": word, "fuzziness": "AUTO", "boost": FIELD_WEIGHTS[field]}
    return {"match": {field: match | options}}


def _constant(query: dict, weight: float) -> dict:
    return {"constant_score": {"filter": query, "boost": weight}}
