import pytest
from django.core import mail

from config.mail import sender


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("bilgi@example.org", "GTİP Tarife Bilgi <bilgi@example.org>"),
        ("Other <bilgi@example.org>", "GTİP Tarife Bilgi <bilgi@example.org>"),
        # Compose passes an unset value as an empty one.
        ("", "GTİP Tarife Bilgi <noreply@example.com>"),
    ],
)
def test_mail_is_from_the_product_name_on_the_configured_address(
    configured,
    expected,
):
    assert sender(configured) == expected


def test_the_name_survives_the_mail_headers(settings):
    settings.DEFAULT_FROM_EMAIL = sender("bilgi@example.org")

    mail.send_mail("Konu", "Metin", None, ["uye@example.org"])

    header = mail.outbox[0].message()["From"]
    assert str(header) == "GTİP Tarife Bilgi <bilgi@example.org>"
