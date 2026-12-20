"""The address of a Yazı: ASCII, from its title, fixed once published."""

import re

from django.utils.text import slugify

from .models import Yazi

# Leaves room for a number, within the column.
MAX_BASE = 200
FALLBACK = "yazi"
# slugify drops what has no ASCII decomposition: the dotless ı, and the dashes and
# slashes that separate words.
_PREPARE = str.maketrans({"ı": "i", "/": " ", "\u2013": " ", "\u2014": " "})


def ascii_slug(text: str) -> str:
    """May be empty."""
    return slugify(text.translate(_PREPARE))[:MAX_BASE].strip("-_")


def title_slug(title: str) -> str:
    return ascii_slug(title) or FALLBACK


def follows(slug: str, title: str) -> bool:
    """Whether this is the slug the title gives, numbered or not."""
    return re.fullmatch(rf"{re.escape(title_slug(title))}(-[0-9]+)?", slug) is not None


def is_taken(slug: str, yazi_id: int | None) -> bool:
    return Yazi.objects.filter(slug=slug).exclude(pk=yazi_id).exists()


def free_slug(title: str, yazi_id: int | None = None) -> str:
    base = title_slug(title)
    others = Yazi.objects.filter(slug__startswith=base).exclude(pk=yazi_id)
    taken = set(others.values_list("slug", flat=True))
    slug, number = base, 1
    while slug in taken:
        number += 1
        slug = f"{base}-{number}"
    return slug
