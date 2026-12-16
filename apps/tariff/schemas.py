from typing import Literal

from ninja import Schema

CodedLevel = Literal["chapter", "heading", "subheading", "gtip"]


class ErrorOut(Schema):
    code: str
    message: str
    details: list[dict] | None


class SectionSummary(Schema):
    no: int
    name: str


class SectionList(Schema):
    edition: int
    sections: list[SectionSummary]


class Ancestor(Schema):
    """``section`` has ``no``; ``node`` has ``code`` and ``level``."""

    kind: Literal["section", "node", "grouping"]
    name: str
    no: int | None
    code: str | None
    level: CodedLevel | None


class Child(Schema):
    """A ``grouping`` row nests the rows under it; a ``node`` row nests nothing."""

    kind: Literal["node", "grouping"]
    name: str
    code: str | None
    level: CodedLevel | None
    is_leaf: bool
    children: list[Child]


Child.model_rebuild()


class SectionDetail(Schema):
    edition: int
    no: int
    name: str
    children: list[Child]


class NodeDetail(Schema):
    edition: int
    code: str
    level: CodedLevel
    name: str
    is_leaf: bool
    # From the section down to the parent.
    ancestors: list[Ancestor]
    children: list[Child]
