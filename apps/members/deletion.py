"""The one way a Hesap is deleted."""


def delete_account(user) -> None:
    """Delete a Hesap; everything that belongs to it goes by cascade.

    The deletion ledger (tariff-infra#70) is to be written here, so that a
    restore from a backup can delete the Hesap again.
    """
    user.delete()
