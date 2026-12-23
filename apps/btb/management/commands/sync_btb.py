from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.btb import gtb
from apps.btb import sync
from apps.btb.models import Outcome


def make_client() -> gtb.GtbClient:
    return gtb.GtbClient()


class Command(BaseCommand):
    help = (
        "Walk GTB's BTB list, store new and changed BTBs, hide the ones that "
        "have gone. Meant for daily cron; does not depend on BTB_ENABLED."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Read and report; write nothing.",
        )
        parser.add_argument(
            "--max-pages",
            type=int,
            default=None,
            help="Read only this many list pages; such a run is never complete.",
        )

    def handle(self, *args, **options):
        max_pages = options["max_pages"]
        if max_pages is not None and max_pages < 1:
            msg = "--max-pages must be at least 1."
            raise CommandError(msg)
        try:
            result = sync.run_sync(
                make_client(),
                dry_run=options["dry_run"],
                max_pages=max_pages,
            )
        except (gtb.UnrecognisedPageError, gtb.RobotsDisallowedError, OSError) as error:
            # Only the kind of error: it is also in the SyncRun and in Sentry.
            msg = f"The BTB sync failed ({type(error).__name__})."
            raise CommandError(msg) from error
        self.stdout.write(
            f"Pages: {result.pages_read}, New: {result.new}, "
            f"Changed: {result.changed}, Hidden: {result.hidden}, "
            f"Failed details: {result.failed_details}",
        )
        if result.outcome == Outcome.INCOMPLETE and max_pages is None:
            # An unbelievable walk (under half the rows of the last complete
            # one) is written as incomplete and is not a success: cron must not
            # ping. A --max-pages run is incomplete on purpose and exits 0.
            msg = "The BTB walk was not believed (too few rows); nothing was hidden."
            raise CommandError(msg)
