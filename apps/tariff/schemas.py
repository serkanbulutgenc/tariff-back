from typing import Literal

from ninja import Schema

# ninja reads it at runtime.
from .models import Unit  # noqa: TC001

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
    # Açıklama, markdown; null while there is none.
    description: str | None
    children: list[Child]


class RateGroup(Schema):
    code: str
    name: str
    description: str


class Member(Schema):
    """An Ülke of a Menşe Grubu; ``note`` is such as a sector exclusion."""

    country: str
    note: str | None


class Country(Schema):
    code: str
    name: str


class CountryList(Schema):
    edition: int
    countries: list[Country]


class Rate(Schema):
    """Percentages are decimal text. ``raw`` explains a non-calculable rate."""

    group: RateGroup
    calculable: bool
    rate: str | None
    raw: str | None
    emy_rate: str | None
    members: list[Member]


class NodeIndexEntry(Schema):
    code: str


class NodeIndex(Schema):
    """One page of the coded nodes; ``count`` is the total across pages."""

    edition: int
    count: int
    page: int
    page_size: int
    results: list[NodeIndexEntry]


class NodeDetail(Schema):
    edition: int
    code: str
    level: CodedLevel
    name: str
    # Açıklama, markdown; null while there is none.
    description: str | None
    is_leaf: bool
    # From the section down to the parent.
    ancestors: list[Ancestor]
    children: list[Child]
    # Only a GTİP has this field.
    rates: list[Rate] | None = None
    # Only a GTİP has these two; null while not filled in. "Birim yok" is a value.
    unit: Unit | None = None
    # Kanuni Vergi Haddi, percent as decimal text. Information only.
    legal_limit: str | None = None
    # Only a GTİP. False: the edition has no Ülke membership to pick from.
    has_membership: bool | None = None


class AtifCode(Schema):
    """Where the digits of one mention lead; ``code`` may differ from ``asked``."""

    asked: str
    code: str
    name: str
    # From the Fasıl down to the parent.
    parents: list[str]


class AtifSection(Schema):
    no: int
    name: str


class AtifList(Schema):
    """A mention with no target is left out."""

    edition: int
    codes: list[AtifCode]
    sections: list[AtifSection]


class CalculationIn(Schema):
    """Amounts and percentages are decimal text, with a point."""

    code: str
    group: str
    cif: str
    kdv_rate: str
    igv_rate: str = "0"


class CalculationLine(Schema):
    """``excluded`` lines have no amount: they are not part of any total."""

    key: Literal[
        "cif",
        "gv",
        "igv",
        "kdv_base",
        "kdv",
        "total_tax",
        "total_cost",
        "emy",
        "stamp_duty",
    ]
    label: str
    rate: str | None
    amount: str | None
    source: Literal["data", "selection", "input", "computed", "excluded"]


class Calculation(Schema):
    """Without a calculable rate there are no lines, and ``raw`` explains why."""

    edition: int
    disclaimer: str
    calculable: bool
    raw: str | None
    lines: list[CalculationLine]
    warnings: list[str]


class Meta(Schema):
    edition: int
    disclaimer: str
    kdv_rates: list[str]
    default_kdv_rate: str
