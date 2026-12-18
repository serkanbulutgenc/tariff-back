from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.utils import timezone

from apps.members.cleanup import clean_up_accounts


class Command(BaseCommand):
    help = "Delete unverified and long unused Hesaps, warning the latter first."

    def handle(self, *args, **options):
        if not settings.MEMBERSHIP_ENABLED:
            self.stdout.write("MEMBERSHIP_ENABLED is off; nothing is deleted or sent.")
        result = clean_up_accounts(timezone.now())
        self.stdout.write(
            f"Deleted: {result.deleted_unverified} unverified, "
            f"{result.deleted_inactive} unused. Warned: {result.warned}.",
        )
        if result.failed_warnings:
            # A failed run is not pinged, so someone looks.
            msg = f"{result.failed_warnings} inactivity warning(s) could not be sent."
            raise CommandError(msg)
