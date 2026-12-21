from django.conf import settings
from django.contrib import admin
from django.urls import include
from django.urls import path
from django.urls import re_path
from django.views import defaults as default_views
from django.views.generic import TemplateView

from apps.dosya.files import NAME_PATTERN
from apps.dosya.views import serve as serve_media
from apps.members.views import reset_password

from .api import api
from .errors import unknown_api_path
from .health import health
from .health import redis_health

urlpatterns = [
    path("", TemplateView.as_view(template_name="pages/home.html"), name="home"),
    # Django Admin, use {% url 'admin:index' %}
    path(settings.ADMIN_URL, admin.site.urls),
    # User management
    # Your stuff: custom urls includes go here
    # ...
    # Uploaded pictures and attachments. static() only serves in DEBUG.
    re_path(rf"^media/(?P<name>{NAME_PATTERN})$", serve_media, name="media"),
]


# API URLS
urlpatterns += [
    # API base url
    path("api/health/", health),
    path("api/health/redis/", redis_health),
    # 404 while MEMBERSHIP_ENABLED is off (apps.members.middleware).
    # Ahead of allauth's own, which it replaces.
    path("api/auth/app/v1/auth/password/reset", reset_password),
    path("api/auth/", include("allauth.headless.urls")),
    path("api/v1/", api.urls),
    # Only with a trailing slash, so that APPEND_SLASH keeps working.
    re_path(r"^api/v1/(?:.*/)?$", unknown_api_path),
]

if settings.DEBUG:
    # This allows the error pages to be debugged during development, just visit
    # these url in browser to see how these error pages look like.
    urlpatterns += [
        path(
            "400/",
            default_views.bad_request,
            kwargs={"exception": Exception("Bad Request!")},
        ),
        path(
            "403/",
            default_views.permission_denied,
            kwargs={"exception": Exception("Permission Denied")},
        ),
        path(
            "404/",
            default_views.page_not_found,
            kwargs={"exception": Exception("Page not Found")},
        ),
        path("500/", default_views.server_error),
    ]
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
            *urlpatterns,
        ]
