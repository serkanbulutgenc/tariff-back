"""Uploading, serving and what is refused (tariff-infra#100)."""

import io
import zipfile
from http import HTTPStatus
from pathlib import Path

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.dosya.files import MAX_BYTES
from tests.test_auth import login
from tests.test_yonetim import account
from tests.test_yonetim import enrol
from tests.test_yonetim import enter_code
from tests.test_yonetim import token_of

pytestmark = pytest.mark.django_db

URL = "/api/v1/yonetim/dosyalar/"


@pytest.fixture(autouse=True)
def _on(settings):
    settings.MEMBERSHIP_ENABLED = True
    settings.ADMIN_PANEL_ENABLED = True
    cache.clear()


@pytest.fixture
def token(client):
    return enter_code(client, enrol(account()))


def picture(fmt):
    out = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(out, format=fmt)
    return out.getvalue()


def package(*names):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name in names:
            archive.writestr(name, "<x/>")
    return out.getvalue()


DOCX = package("[Content_Types].xml", "word/document.xml")
XLSX = package("[Content_Types].xml", "xl/workbook.xml")
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"


def upload(client, token, data, name="x.bin", content_type="application/octet-stream"):
    return client.post(
        URL,
        {"file": SimpleUploadedFile(name, data, content_type=content_type)},
        HTTP_X_SESSION_TOKEN=token,
    )


@pytest.mark.parametrize(
    "case",
    [
        (picture("JPEG"), "jpg", "image/jpeg", True),
        (picture("PNG"), "png", "image/png", True),
        (picture("WEBP"), "webp", "image/webp", True),
        (PDF, "pdf", "application/pdf", False),
        (DOCX, "docx", None, False),
        (XLSX, "xlsx", None, False),
    ],
    ids=["jpeg", "png", "webp", "pdf", "docx", "xlsx"],
)
def test_each_kind_is_stored_and_served(client, token, case):
    data, extension, content_type, image = case
    # The name and the Content-Type sent are not believed.
    response = upload(client, token, data, "kılavuz.exe", "text/html")

    assert response.status_code == HTTPStatus.CREATED, response.content
    body = response.json()
    assert body["image"] is image
    assert body["size"] == len(data)
    assert body["url"].startswith("/media/")
    assert body["url"].endswith(f".{extension}")
    assert "kılavuz" not in body["url"]
    assert content_type is None or body["content_type"] == content_type

    # Public: no session.
    served = client.get(body["url"])
    assert served.status_code == HTTPStatus.OK
    assert b"".join(served.streaming_content) == data
    assert served["Content-Type"] == body["content_type"]
    assert served["X-Content-Type-Options"] == "nosniff"
    disposition = served["Content-Disposition"]
    assert disposition.startswith("inline;" if image else "attachment;")


@pytest.mark.parametrize(
    "data",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b"<html><script>alert(1)</script></html>",
        b"GIF89a\x01\x00\x01\x00\x00\x00\x00;",
        b"MZ\x90\x00",
        b"",
        # A picture's signature with nothing behind it.
        b"\xff\xd8\xff\xe0 junk",
        b"\x89PNG\r\n\x1a\n junk",
        # A plain zip, and a macro-enabled document.
        package("a.txt"),
        package("[Content_Types].xml", "word/document.xml", "word/vbaProject.bin"),
        # Some other package.
        package("[Content_Types].xml", "ppt/presentation.xml"),
        b"PK\x03\x04 not a zip",
    ],
)
def test_other_content_is_refused(client, token, data, settings):
    response = upload(client, token, data, "kapak.png", "image/png")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "file_type_not_allowed"
    assert not list(Path(settings.MEDIA_ROOT).glob("*.*"))


def test_ten_megabytes_at_most(client, token):
    ok = upload(client, token, PDF + b"0" * (MAX_BYTES - len(PDF)))
    assert ok.status_code == HTTPStatus.CREATED

    big = upload(client, token, PDF + b"0" * (MAX_BYTES - len(PDF) + 1))
    assert big.status_code == HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    assert big.json()["code"] == "file_too_large"


def test_only_a_yonetici_uploads(client):
    for token in (None, "yok"):
        extra = {"HTTP_X_SESSION_TOKEN": token} if token else {}
        response = client.post(
            URL,
            {"file": SimpleUploadedFile("a.pdf", PDF)},
            **extra,
        )
        assert response.status_code == HTTPStatus.NOT_FOUND


def test_a_uye_cannot_upload(client):
    account(staff=False, email="uye@example.com")
    token = token_of(login(client, "uye@example.com"))

    response = upload(client, token, PDF)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response["Cache-Control"] == "private, no-store"


def test_panel_off_there_is_no_upload(client, token, settings):
    settings.ADMIN_PANEL_ENABLED = False

    assert upload(client, token, PDF).status_code == HTTPStatus.NOT_FOUND


@pytest.mark.parametrize(
    "path",
    [
        f"/media/{'0' * 32}.png",
        "/media/x.png",
        "/media/../manage.py",
        f"/media/{'0' * 32}.svg",
        f"/media/{'0' * 32}.png/",
        "/media/",
    ],
)
def test_nothing_else_is_served(client, path, settings):
    (Path(settings.MEDIA_ROOT) / "x.png").write_bytes(b"x")
    (Path(settings.MEDIA_ROOT) / f"{'0' * 32}.svg").write_bytes(b"<svg/>")

    assert client.get(path).status_code == HTTPStatus.NOT_FOUND


def test_media_is_read_only(client, token):
    url = upload(client, token, PDF).json()["url"]

    assert client.post(url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert client.delete(url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert client.head(url).status_code == HTTPStatus.OK
