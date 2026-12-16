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
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Check the file and print the report; write nothing.",
        )

    def handle(self, *args, file: Path, edition: int, dry_run: bool, **options):
        try:
            count, report = import_tariff(file, edition, dry_run=dry_run)
        except TariffImportError as exc:
            msg = f"Import reddedildi, hiçbir şey yazılmadı:\n{exc}"
            raise CommandError(msg) from exc
        if report.warnings:
            self.stdout.write(str(report))
        if dry_run:
            msg = f"Deneme: {count} satır geçerli, hiçbir şey yazılmadı."
        else:
            msg = f"{edition} Taslak Sürüm: {count} satır yüklendi."
        self.stdout.write(msg)
