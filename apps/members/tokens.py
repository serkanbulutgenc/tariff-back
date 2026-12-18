"""An Oturum ends 30 days after its last use."""

import time

from allauth.headless.tokens.strategies.sessions import SessionTokenStrategy
from django.contrib.auth import SESSION_KEY

# Seconds between writes that push the expiry forward.
_REFRESH_AFTER = 24 * 60 * 60


class SlidingSessionTokenStrategy(SessionTokenStrategy):
    """allauth saves a token's session only when it changes, so touch it."""

    def lookup_session(self, session_token: str):
        session = super().lookup_session(session_token)
        if session is None or not session.get(SESSION_KEY):
            return session
        if time.time() - session.get("seen_at", 0) >= _REFRESH_AFTER:
            session["seen_at"] = int(time.time())
            session.save()
        return session
