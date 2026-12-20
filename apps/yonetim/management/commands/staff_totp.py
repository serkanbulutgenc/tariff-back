"""Set up or remove a staff Hesap's authenticator app, from the server's shell."""

import qrcode
from allauth.mfa.adapter import get_adapter
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal import auth
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import Q


class Command(BaseCommand):
    help = "Set up a staff Hesap's authenticator app, or remove it with --reset."

    def add_arguments(self, parser) -> None:
        parser.add_argument("account", help="E-mail address or username.")
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Remove the authenticator app, for a lost phone.",
        )

    def handle(self, *args, **options) -> None:
        name = options["account"]
        users = list(
            get_user_model().objects.filter(
                Q(email__iexact=name) | Q(username=name),
                is_staff=True,
            ),
        )
        if len(users) != 1:
            message = f"{len(users)} staff Hesaps match {name!r}; need exactly one."
            raise CommandError(message)
        (user,) = users
        current = Authenticator.objects.filter(
            user=user,
            type=Authenticator.Type.TOTP,
        )
        if options["reset"]:
            current.delete()
            self.stdout.write("Removed. Its Oturumlar are no longer let in.")
            return

        secret = auth.generate_totp_secret()
        url = get_adapter().build_totp_url(user, secret)
        code = qrcode.QRCode()
        code.add_data(url)
        code.print_ascii(out=self.stdout)
        self.stdout.write(f"Key: {secret}\n{url}")
        entered = input("Code from the authenticator app: ").strip()
        if not auth.validate_totp_code(secret, entered):
            message = "Wrong code; nothing was changed."
            raise CommandError(message)
        with transaction.atomic():
            current.delete()
            auth.TOTP.activate(user, secret)
        self.stdout.write("Set up. Log in again with a code.")
