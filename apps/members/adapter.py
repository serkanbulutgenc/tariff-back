"""Where the project's Hesap differs from allauth's default account."""

import uuid

from allauth.account.adapter import DefaultAccountAdapter


class AccountAdapter(DefaultAccountAdapter):
    def populate_username(self, request, user) -> None:
        # Django's user model needs one; a Hesap is only an e-mail and a password,
        # so it says nothing about its owner.
        user.username = uuid.uuid4().hex

    def send_account_already_exists_mail(self, email: str) -> None:
        # Without allauth's links: the mails carry none.
        self.send_mail("account/email/account_already_exists", email, {})
