from pathlib import Path

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.tariff.importer import TariffImportError
from apps.tariff.importer import import_tariff


class Command(BaseCommand):
    help = "Load a tariff tree JSON file as the draft edition of a year."

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--edition", type=int, required=True)

    def handle(self, *args, file: Path, edition: int, **options):
        try:
            count = import_tariff(file, edition)
        except TariffImportError as exc:
            msg = f"Import reddedildi, hiçbir şey yazılmadı:\n{exc}"
            raise CommandError(msg) from exc
        self.stdout.write(f"{edition} Taslak Sürüm: {count} satır yüklendi.")
