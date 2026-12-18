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

    def send_notification_mail(
        self,
        template_prefix: str,
        user,
        context: dict | None = None,
        email: str | None = None,
    ) -> None:
        # The only notice there is: to the old address once it has been replaced.
        # allauth's others, and the IP and browser it puts in them, are not sent.
        if template_prefix == "account/email/email_changed" and email:
            self.send_mail(template_prefix, email, context or {})
