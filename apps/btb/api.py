"""BTBs for everyone (tariff-infra#139). apps.btb.middleware answers 404 for all of
it while BTB_ENABLED is off.
"""

import hashlib
import json
from http import HTTPStatus

from django.core.serializers.json import DjangoJSONEncoder
from django.http import HttpRequest
from django.http import HttpResponse
from django.utils.cache import get_conditional_response
from ninja import Path
from ninja import Router

from apps.tariff.models import Node

from .models import Btb
from .models import SyncRun
from .schemas import BtbList

CACHE_CONTROL = "public, max-age=300"
# What a Kod page lists; the count stays the real total.
MAX_RESULTS = 100

router = Router(auth=None, tags=["btb"])


def _in_current_edition(code: str) -> bool:
    return (
        code.isdigit()
        and Node.objects.filter(
            edition__is_current=True,
            code=code,
        ).exists()
    )


def _synced_at():
    return (
        SyncRun.objects.filter(complete=True, finished_at__isnull=False)
        .order_by("-finished_at")
        .values_list("finished_at", flat=True)
        .first()
    )


def _body(code: str) -> dict:
    if not _in_current_edition(code):
        return {"count": 0, "synced_at": _synced_at(), "results": []}
    # Exactly that code: not the ones above it.
    rows = Btb.objects.visible().filter(codes__code=code)
    return {
        "count": rows.count(),
        "synced_at": _synced_at(),
        "results": list(
            rows.order_by("-validity_start", "-no").values(
                "no",
                "validity_start",
                "description",
                "rationale",
            )[:MAX_RESULTS],
        ),
    }


@router.get(
    "kod/{code}/",
    response={HTTPStatus.OK: BtbList},
    operation_id="list_btb_for_code",
)
def list_btb_for_code(
    request: HttpRequest,
    response: HttpResponse,
    code: str = Path(..., max_length=12),
):
    """Visible BTBs citing exactly this code; empty for a code not in the Edition."""
    body = _body(code)
    digest = hashlib.sha256(
        json.dumps(body, cls=DjangoJSONEncoder, sort_keys=True).encode(),
    ).hexdigest()
    etag = f'"{digest}"'
    response["ETag"] = etag
    response["Cache-Control"] = CACHE_CONTROL
    cached = get_conditional_response(request, etag=etag, response=response)
    if cached is not None and cached is not response:
        return cached
    return body
