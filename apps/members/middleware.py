"""The MEMBERSHIP_ENABLED switch, and how authentication fails."""

import logging
from http import HTTPStatus

from django.conf import settings
from django.http import HttpRequest
from django.http import JsonResponse
from redis.exceptions import RedisError

from config.errors import unknown_api_path

logger = logging.getLogger(__name__)

# Everything membership adds to the API lives under these.
AUTH_PREFIX = "/api/auth/"
# The Üye's own data: no cache may keep any answer, errors included.
ME_PREFIX = "/api/v1/me/"
_PREFIXES = (AUTH_PREFIX, ME_PREFIX)


class MembershipMiddleware:
    """While the switch is off, membership paths do not exist.

    It is read per request, not when the URLs are loaded.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        path = request.path_info
        if not settings.MEMBERSHIP_ENABLED and f"{path}/".startswith(_PREFIXES):
            return unknown_api_path(request)
        response = self.get_response(request)
        if path.startswith(ME_PREFIX):
            response["Cache-Control"] = "private, no-store"
        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS and path.startswith(
            AUTH_PREFIX,
        ):
            # Neither the address nor the IP: only what was limited.
            logger.warning("Rate limited: %s %s", request.method, path)
        return response

    def process_exception(self, request: HttpRequest, exception: Exception):
        """Without Redis there are no rate limits, so authentication is refused."""
        if isinstance(exception, RedisError) and request.path_info.startswith(
            AUTH_PREFIX,
        ):
            logger.error("Redis is unreachable; authentication is refused")
            return JsonResponse(
                {"status": HTTPStatus.TOO_MANY_REQUESTS},
                status=HTTPStatus.TOO_MANY_REQUESTS,
            )
        return None
