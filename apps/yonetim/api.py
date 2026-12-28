"""The management API. apps.yonetim.middleware decides who reaches it."""

from http import HTTPStatus

from django.http import HttpRequest
from ninja import Router
from ninja import Schema

from apps.me.auth import XSessionToken
from apps.tariff.schemas import ErrorOut

from .dosyalar import router as dosyalar_router
from .kalemler import router as kalemler_router
from .tarife import router as tarife_router
from .uyeler import router as uyeler_router
from .uyelik import router as uyelik_router

router = Router(auth=XSessionToken(), tags=["yonetim"])
router.add_router("uyeler/", uyeler_router)
router.add_router("dosyalar/", dosyalar_router)
router.add_router("tarife/", tarife_router)
router.add_router("tarife/kalemler/", kalemler_router)
router.add_router("tarife/uyelik/", uyelik_router)


class YoneticiOut(Schema):
    email: str


@router.get(
    "oturum/",
    response={HTTPStatus.OK: YoneticiOut, HTTPStatus.NOT_FOUND: ErrorOut},
    operation_id="get_admin_session",
)
def admin_session(request: HttpRequest):
    """Who the Yönetici is. 404 to everyone else."""
    return {"email": request.auth.email}
