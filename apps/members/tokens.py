"""An Oturum ends 30 days after its last use."""

import time

from allauth.headless.tokens.strategies.sessions import SessionTokenStrategy
from django.contrib.auth import SESSION_KEY
from django.contrib.auth import get_user_model
from django.utils import timezone

# Seconds between writes that push the expiry forward.
_REFRESH_AFTER = 24 * 60 * 60


class SlidingSessionTokenStrategy(SessionTokenStrategy):
    """allauth saves a token's session only when it changes, so touch it.

    A used Oturum never ends, so its use also counts as a login: the clean-up
    of unused Hesaps goes by last_login.
    """

    def lookup_session(self, session_token: str):
        session = super().lookup_session(session_token)
        if session is None or not session.get(SESSION_KEY):
            return session
        if time.time() - session.get("seen_at", 0) >= _REFRESH_AFTER:
            session["seen_at"] = int(time.time())
            session.save()
            get_user_model().objects.filter(pk=session[SESSION_KEY]).update(
                last_login=timezone.now(),
            )
        return session
