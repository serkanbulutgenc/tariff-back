from typing import Literal

from ninja import Schema


class SearchResult(Schema):
    # For a section this is its number.
    code: str
    level: Literal["section", "chapter", "heading", "subheading", "gtip"]
    name: str
    # The names of everything above, grouping rows included; empty for a section.
    path: str
    edition: int


class SearchOut(Schema):
    count: int
    page: int
    page_size: int
    # Nothing matched as typed: these allow for typos.
    similar: bool
    results: list[SearchResult]
