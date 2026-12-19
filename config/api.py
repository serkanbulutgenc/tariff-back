from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from ninja import NinjaAPI
from ninja import Swagger

from apps.me.account import router as account_router
from apps.me.api import router as me_router
from apps.me.lists import router as lists_router
from apps.me.openapi import without_membership
from apps.search.api import router as search_router
from apps.tariff.api import router as tariff_router

from .errors import register_error_handlers


class StaffSwagger(Swagger):
    """Interactive docs for staff only.

    NinjaAPI's ``docs_decorator`` would also guard the OpenAPI JSON, which is public.
    """

    def render_page(self, request, api, **kwargs):
        view = staff_member_required(super().render_page)
        return view(request, api, **kwargs)


class Api(NinjaAPI):
    def get_openapi_schema(self, **kwargs):
        """While membership is off, the public schema does not mention it."""
        schema = super().get_openapi_schema(**kwargs)
        return schema if settings.MEMBERSHIP_ENABLED else without_membership(schema)


api = Api(
    title="GTİP Tarife Bilgi API",
    version="1.0.0",
    urls_namespace="api",
    docs=StaffSwagger(),
)
register_error_handlers(api)
api.add_router("", tariff_router)
api.add_router("", search_router)
api.add_router("me/", me_router)
api.add_router("me/", lists_router)
api.add_router("me/", account_router)
