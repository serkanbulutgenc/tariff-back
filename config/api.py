from django.conf import settings
from django.contrib import admin
from ninja import NinjaAPI
from ninja import Swagger

from apps.btb.api import router as btb_router
from apps.me.account import router as account_router
from apps.me.api import router as me_router
from apps.me.lists import router as lists_router
from apps.me.openapi import without_paths
from apps.search.api import router as search_router
from apps.tariff.api import router as tariff_router
from apps.yazi.api import router as yazi_router
from apps.yazi.public import router as public_yazi_router
from apps.yonetim.api import router as yonetim_router

from .errors import register_error_handlers


class StaffSwagger(Swagger):
    """Interactive docs for staff only.

    NinjaAPI's ``docs_decorator`` would also guard the OpenAPI JSON, which is public.
    """

    def render_page(self, request, api, **kwargs):
        view = admin.site.admin_view(super().render_page)
        return view(request, api, **kwargs)


class Api(NinjaAPI):
    def get_openapi_schema(self, **kwargs):
        """What is switched off is not mentioned in the public schema."""
        schema = super().get_openapi_schema(**kwargs)
        hidden = []
        if not settings.MEMBERSHIP_ENABLED:
            hidden.append("me/")
        if not settings.ADMIN_PANEL_ENABLED:
            hidden.append("yonetim/")
        if not settings.YAZI_ENABLED:
            hidden.append("yazilar/")
        if not settings.BTB_ENABLED:
            hidden.append("btb/")
        return without_paths(schema, hidden) if hidden else schema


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
api.add_router("yonetim/", yonetim_router)
api.add_router("yonetim/yazilar/", yazi_router)
api.add_router("yazilar/", public_yazi_router)
api.add_router("btb/", btb_router)
