from pathlib import Path

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.tariff.importer import TariffImportError
from apps.tariff.operations import load_members


class Command(BaseCommand):
    help = "Load members.csv alone into the draft or current edition of a year."

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path, help="CSV: group,country,note.")
        parser.add_argument("--edition", type=int, required=True)
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Check the file and print the report; write nothing.",
        )

    def handle(self, *args, file: Path, edition: int, dry_run: bool, **options):
        try:
            text = load_members(file, edition, dry_run=dry_run)
        except TariffImportError as exc:
            msg = f"Import reddedildi, hiçbir şey yazılmadı:\n{exc}"
            raise CommandError(msg) from exc
        self.stdout.write(text)
