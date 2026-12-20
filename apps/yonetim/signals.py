from allauth.mfa.base.internal.flows import post_authentication
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver


@receiver(user_logged_in)
def record_code(sender, request, user, **kwargs) -> None:
    """Note in the new session that the admin login entered the code."""
    authenticator = getattr(request, "authenticator", None)
    if authenticator is not None and authenticator.user_id == user.pk:
        post_authentication(request, authenticator)
