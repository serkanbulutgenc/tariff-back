from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.search.index import SearchIndexError
from apps.tariff.models import Edition
from apps.tariff.publishing import PublishError
from apps.tariff.publishing import publish_edition


class Command(BaseCommand):
    help = "Make an imported edition the current one."

    def add_arguments(self, parser):
        parser.add_argument("year", type=int)

    def handle(self, *args, year: int, **options):
        try:
            publish_edition(year)
        except Edition.DoesNotExist as exc:
            msg = f"{year} Cetvel Sürümü bulunamadı."
            raise CommandError(msg) from exc
        except PublishError as exc:
            raise CommandError(str(exc)) from exc
        except SearchIndexError as exc:
            msg = f"Arama indeksi kurulamadı; yayın iptal edildi: {exc}"
            raise CommandError(msg) from exc
        self.stdout.write(f"{year} Cetvel Sürümü yayında.")
