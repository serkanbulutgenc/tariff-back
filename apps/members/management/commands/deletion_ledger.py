import sys

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.members import ledger
from apps.members.deletion import replay


class Command(BaseCommand):
    help = "The ledger of deleted Hesaps: show, prune, or delete them again."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["show", "prune", "replay"])
        parser.add_argument(
            "--stdin",
            action="store_true",
            help="replay: also take the entries of a ledger from a backup.",
        )

    def handle(self, *args, action, stdin, **options):
        if action == "show":
            self.stdout.write(ledger.text(), ending="")
        elif action == "prune":
            self.stdout.write(f"Pruned: {ledger.prune(timezone.now())}.")
        else:
            extra = ledger.parse(sys.stdin) if stdin else []
            self.stdout.write(f"Deleted again: {replay(extra)}.")
