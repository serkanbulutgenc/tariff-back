from django.contrib.admin.views.decorators import staff_member_required
from ninja import NinjaAPI
from ninja import Swagger


class StaffSwagger(Swagger):
    """Interactive docs for staff only.

    NinjaAPI's ``docs_decorator`` would also guard the OpenAPI JSON, which is public.
    """

    def render_page(self, request, api, **kwargs):
        view = staff_member_required(super().render_page)
        return view(request, api, **kwargs)


api = NinjaAPI(urls_namespace="api", docs=StaffSwagger())
