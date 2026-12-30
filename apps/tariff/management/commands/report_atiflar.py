"""What the site's automatic links will not get right. Reads only."""

import re

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.tariff import atiflar
from apps.tariff.models import Edition
from apps.tariff.models import Level
from apps.yazi.models import PublishedYazi
from apps.yazi.models import Yazi

# A Yönetici's own link to a Kod or a Bölüm.
MANUAL_LINK = re.compile(r"\]\(/(?:tarife|bolum)/[^)\s]*\)")
# A "don't link": an escaped dot between digits or before "Bölüm", or a digit or
# letter written as a character reference inside a mention.
TURNED_OFF = re.compile(
    r"\d\\\.\d|[IVX\d]\\\.\s*(?:Bölüm|[Ff]as)|&#x?[0-9a-fA-F]+;",
)


def _label(node) -> str:
    return f"Bölüm {node.section_no}" if node.level == Level.SECTION else node.code


def _texts(edition):
    """Every text to read, as (where, source, is it an Açıklama)."""
    nodes = edition.nodes.exclude(description_detail="").order_by("path")
    for node in nodes.iterator():
        yield f"Açıklama {_label(node)}", node.description_detail, True
    for yazi in Yazi.objects.order_by("pk"):
        yield f"Yazı {yazi.slug}", yazi.body, False
    published = PublishedYazi.objects.select_related("yazi").order_by("yazi_id")
    for row in published:
        # The working copy was read above; say something only where it differs.
        if row.body != row.yazi.body:
            yield f"Yazı {row.yazi.slug} (yayındaki)", row.body, False


def _report(edition, texts):
    """The mentions that lead nowhere, to a parent, or to a padded Kod, and the
    Açıklamalar a Yönetici has linked or unlinked by hand.
    """
    mentions = [atiflar.find_in_markdown(source) for _, source, _ in texts]
    every = [m for found in mentions for m in found]
    codes = atiflar.resolve_codes(
        edition,
        {m.value for m in every if m.kind != "section"},
    )
    sections = atiflar.resolve_sections(
        edition,
        {int(m.value) for m in every if m.kind == "section"},
    )

    nowhere, parents, padded, by_hand = [], [], [], []
    for (where, source, is_description), found in zip(texts, mentions, strict=True):
        # Each target once per text, as it is first written there.
        first = {}
        for mention in found:
            first.setdefault((mention.kind, mention.value), mention)
        for (kind, value), mention in first.items():
            line = f"{where}: {' '.join(source[mention.start : mention.end].split())}"
            if kind == "section":
                if int(value) not in sections:
                    nowhere.append(line)
            elif value not in codes:
                nowhere.append(line)
            elif codes[value].code != value:
                target = codes[value].code
                # The same Kod with zeros after it is the item the text means.
                same = target == value.ljust(len(target), "0")
                (padded if same else parents).append(f"{line} → {target}")
        if is_description and (marks := _marks(source)):
            by_hand.append(f"{where}: {', '.join(marks)}")
    return nowhere, parents, padded, by_hand


def _marks(source: str) -> list[str]:
    found = (("elle bağlantı", MANUAL_LINK), ("bağlantı kapatma", TURNED_OFF))
    return [label for label, pattern in found if pattern.search(source)]


class Command(BaseCommand):
    help = (
        "List the mentions (Atıf) of the Açıklama and Yazı texts that lead nowhere "
        "or to another Kod than they name. Changes nothing."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--year",
            type=int,
            help="The Cetvel Sürümü to check, a draft too. Default: the Geçerli Sürüm.",
        )

    def handle(self, *args, year: int | None, **options):
        chosen = {"year": year} if year else {"is_current": True}
        edition = Edition.objects.filter(**chosen).first()
        if edition is None:
            msg = "Cetvel Sürümü bulunamadı."
            raise CommandError(msg)

        texts = list(_texts(edition))
        nowhere, parents, padded, by_hand = _report(edition, texts)

        self.stdout.write(f"{edition.year} Cetvel Sürümü, {len(texts)} metin.")
        for heading, lines in (
            ("Hedefi olmayan Atıflar", nowhere),
            ("Üst Koda giden Atıflar", parents),
            ("Sıfırla tamamlanan Koda giden Atıflar", padded),
            ("Elle bağlantı ya da bağlantı kapatma içeren Açıklamalar", by_hand),
        ):
            self.stdout.write(f"\n{heading} ({len(lines)})")
            for line in lines:
                self.stdout.write(f"  {line}")
