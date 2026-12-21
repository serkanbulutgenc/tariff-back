"""The YAZI_ENABLED switch: while it is off the public Yazı endpoints do not exist."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings

from config.errors import unknown_api_path

if TYPE_CHECKING:
    from django.http import HttpRequest

PUBLIC_PREFIX = "/api/v1/yazilar/"


class YaziMiddleware:
    """Read per request, not when the URLs are loaded."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        # With a slash added, so that the bare prefix is covered too.
        path = f"{request.path_info.rstrip('/')}/"
        if not settings.YAZI_ENABLED and path.startswith(PUBLIC_PREFIX):
            return unknown_api_path(request)
        return self.get_response(request)
