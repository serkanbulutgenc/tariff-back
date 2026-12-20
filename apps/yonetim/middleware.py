"""What does not exist for someone who is not a Yönetici: 404, for any method."""

from typing import TYPE_CHECKING

from allauth.headless.internal.sessionkit import authenticate_by_x_session_token
from django.conf import settings

from config.errors import unknown_api_path

from .guard import is_staff
from .guard import is_yonetici
from .guard import totp_of

if TYPE_CHECKING:
    from django.http import HttpRequest

# Every management endpoint lives under this, so none can forget the check.
API_PREFIX = "/api/v1/yonetim/"
# allauth's: setting up and removing the authenticator app.
AUTHENTICATORS_PREFIX = "/api/auth/app/v1/account/authenticators/"
# allauth's: entering the code.
CODE_PREFIX = "/api/auth/app/v1/auth/2fa/"


def _oturum(request: HttpRequest):
    token = request.headers.get("X-Session-Token")
    result = authenticate_by_x_session_token(token) if token else None
    return (result.user, result.session) if result else (None, None)


def _hidden(request: HttpRequest, path: str) -> bool:
    if path.startswith(API_PREFIX):
        return not (settings.ADMIN_PANEL_ENABLED and is_yonetici(*_oturum(request)))
    if path.startswith(AUTHENTICATORS_PREFIX):
        if not settings.ADMIN_PANEL_ENABLED:
            return True
        user, session = _oturum(request)
        if not is_staff(user):
            return True
        # Once set up, only an Oturum opened with the code may change it.
        return totp_of(user) is not None and not is_yonetici(user, session)
    if path.startswith(CODE_PREFIX):
        # Also with the panel off: /admin staff log in to the site with it. Before
        # the code there is no user yet.
        user, _ = _oturum(request)
        return user is not None and user.is_authenticated and not is_staff(user)
    return False


class YonetimMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        # With a slash added, so that the bare prefix is covered too.
        path = f"{request.path_info.rstrip('/')}/"
        if _hidden(request, path):
            response = unknown_api_path(request)
        else:
            response = self.get_response(request)
        if path.startswith(API_PREFIX):
            response["Cache-Control"] = "private, no-store"
        return response
