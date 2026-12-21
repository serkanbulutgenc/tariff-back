from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.yazi import gazette


class Command(BaseCommand):
    help = (
        "Open an unpublished Yazı for each new Resmî Gazete index entry about "
        "customs. Meant for daily cron."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=gazette.DEFAULT_DAYS,
            help=f"Days to look at, today included (1-{gazette.MAX_DAYS}).",
        )

    def handle(self, *args, **options):
        days = options["days"]
        if not 1 <= days <= gazette.MAX_DAYS:
            msg = f"--days must be between 1 and {gazette.MAX_DAYS}."
            raise CommandError(msg)
        if not settings.ADMIN_PANEL_ENABLED:
            self.stdout.write("ADMIN_PANEL_ENABLED is off; nothing is fetched.")
            return
        today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
        try:
            result = gazette.fetch_drafts(
                today,
                days,
                fetch=gazette.http_fetch,
                delay=gazette.DELAY_SECONDS,
            )
        except OSError as error:
            # Never the address: it is public, but the message is not needed.
            msg = f"Could not read the Resmî Gazete ({type(error).__name__})."
            raise CommandError(msg) from error
        self.stdout.write(
            f"Pages: {result.pages}. Matching entries: {result.candidates}. "
            f"New suggestions: {result.created}.",
        )
        if result.broken:
            raise CommandError("; ".join(result.broken))
        if result.pages == 0:
            msg = "No index page was found for any of the days; the address changed?"
            raise CommandError(msg)
