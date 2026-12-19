"""Who the site's mails are from."""

from email.utils import parseaddr

PRODUCT_NAME = "GTİP Tarife Bilgi"


def sender(configured: str) -> str:
    """The product's name on the configured address.

    The server's env file holds a bare address: its values cannot have spaces.
    Without one, mail is from a placeholder that no provider will accept.
    """
    address = parseaddr(configured)[1] or "noreply@example.com"
    return f"{PRODUCT_NAME} <{address}>"
