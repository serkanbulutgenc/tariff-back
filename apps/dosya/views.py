"""Serving what was uploaded. Django serves it: ``static()`` only works in DEBUG."""

from django.http import FileResponse
from django.http import Http404
from django.views.decorators.http import require_safe

from .files import kind_of
from .files import root


@require_safe
def serve(request, name: str):
    kind = kind_of(name)
    path = root() / name
    if kind is None or not path.is_file():
        raise Http404
    response = FileResponse(path.open("rb"), content_type=kind.content_type)
    # Whatever the file turns out to hold, the browser must not decide for itself.
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    # The name is random and never reused.
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    disposition = "inline" if kind.image else "attachment"
    response["Content-Disposition"] = f'{disposition}; filename="{name}"'
    return response
