from pathlib import Path

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.tariff.importer import TariffImportError
from apps.tariff.rates_importer import import_rates


class Command(BaseCommand):
    help = "Load rates.csv and groups.csv into the draft edition of a year."

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path, help="The rates.csv file.")
        parser.add_argument(
            "--groups",
            type=Path,
            help="The groups file. Default: groups.csv next to the rates file.",
        )
        parser.add_argument("--edition", type=int, required=True)
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Check the files and print the report; write nothing.",
        )

    def handle(
        self,
        *args,
        file: Path,
        groups: Path | None,
        edition: int,
        dry_run: bool,
        **options,
    ):
        groups = groups or file.with_name("groups.csv")
        try:
            summary, report = import_rates(file, groups, edition, dry_run=dry_run)
        except TariffImportError as exc:
            msg = f"Import reddedildi, hiçbir şey yazılmadı:\n{exc}"
            raise CommandError(msg) from exc
        if report.warnings:
            self.stdout.write(str(report))
        self.stdout.write(str(summary))
        count = len(summary.rates)
        if dry_run:
            msg = f"Deneme: {count} oran satırı geçerli, hiçbir şey yazılmadı."
        else:
            msg = f"{edition} Taslak Sürüm: {count} oran satırı yüklendi."
        self.stdout.write(msg)
