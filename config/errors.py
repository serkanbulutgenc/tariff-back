"""Every API error has the shape ``{code, message, details}``."""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING

from django.http import Http404
from django.http import HttpRequest
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from ninja.errors import AuthenticationError
from ninja.errors import HttpError
from ninja.errors import ValidationError

if TYPE_CHECKING:
    from ninja import NinjaAPI

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def _body(code: str, message: str, details: list | None = None) -> dict:
    return {"code": code, "message": message, "details": details}


@csrf_exempt
def unknown_api_path(request: HttpRequest) -> JsonResponse:
    return JsonResponse(
        _body("not_found", "Kaynak bulunamadı."),
        status=HTTPStatus.NOT_FOUND,
    )


def register_error_handlers(api: NinjaAPI) -> None:
    def respond(request, status, code, message, details=None):
        body = _body(code, message, details)
        return api.create_response(request, body, status=status)

    @api.exception_handler(ApiError)
    def api_error(request, exc):
        return respond(request, exc.status, exc.code, exc.message, exc.details)

    @api.exception_handler(AuthenticationError)
    def not_authenticated(request, exc):
        return respond(
            request,
            HTTPStatus.UNAUTHORIZED,
            "not_authenticated",
            "Oturum açmanız gerekiyor.",
        )

    @api.exception_handler(ValidationError)
    def validation_error(request, exc):
        message = "Gönderilen bilgiler geçersiz."
        return respond(
            request,
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "validation_error",
            message,
            exc.errors,
        )

    @api.exception_handler(Http404)
    def not_found(request, exc):
        return respond(request, HTTPStatus.NOT_FOUND, "not_found", "Kaynak bulunamadı.")

    @api.exception_handler(HttpError)
    def http_error(request, exc):
        return respond(request, exc.status_code, "request_error", "İstek işlenemedi.")

    @api.exception_handler(Exception)
    def server_error(request, exc):
        logger.error("Unhandled API error", exc_info=exc)
        return respond(
            request,
            HTTPStatus.INTERNAL_SERVER_ERROR,
            "server_error",
            "Beklenmeyen bir hata oluştu.",
        )
