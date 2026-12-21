"""Uploading pictures and attachments, for the Yönetici (apps.yonetim.middleware)."""

from http import HTTPStatus

from ninja import File
from ninja import Router
from ninja import Schema
from ninja import Status
from ninja.files import UploadedFile  # noqa: TC002

from apps.dosya.files import MAX_BYTES
from apps.dosya.files import URL_PREFIX
from apps.dosya.files import detect
from apps.dosya.files import store
from apps.me.auth import XSessionToken
from apps.tariff.schemas import ErrorOut
from config.errors import ApiError

router = Router(auth=XSessionToken(), tags=["yonetim"])


class DosyaOut(Schema):
    # A path on this site, for a Yazı's body or cover.
    url: str
    image: bool
    content_type: str
    size: int


@router.post(
    "",
    response={
        HTTPStatus.CREATED: DosyaOut,
        HTTPStatus.NOT_FOUND: ErrorOut,
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE: ErrorOut,
        HTTPStatus.UNPROCESSABLE_ENTITY: ErrorOut,
    },
    operation_id="upload_file",
)
def upload(request, file: File[UploadedFile]):
    """JPEG, PNG, WebP, PDF, DOCX or XLSX, up to 10 MB, judged by what is inside."""
    if file.size > MAX_BYTES:
        raise ApiError(
            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            "file_too_large",
            "Dosya en çok 10 MB olabilir.",
        )
    data = file.read()
    kind = detect(data)
    if kind is None:
        raise ApiError(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "file_type_not_allowed",
            "Yalnızca JPEG, PNG, WebP, PDF, DOCX ve XLSX dosyaları yüklenebilir.",
        )
    name = store(data, kind)
    return Status(
        HTTPStatus.CREATED,
        {
            "url": f"{URL_PREFIX}{name}",
            "image": kind.image,
            "content_type": kind.content_type,
            "size": len(data),
        },
    )
