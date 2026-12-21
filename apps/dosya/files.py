"""What may be uploaded, how it is told apart and where it is kept.

The type comes from the bytes, never from the name or the Content-Type the
browser sent. SVG is not accepted: it can carry script. A file is kept under a
random name with the extension of its detected type, so nothing the uploader
chose reaches the disk or the address.
"""

import io
import re
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from PIL import Image
from PIL import UnidentifiedImageError

MAX_BYTES = 10 * 1024 * 1024
URL_PREFIX = "/media/"
# What a stored name looks like; anything else is not ours to serve.
NAME_PATTERN = r"[0-9a-f]{32}\.(?:jpg|png|webp|pdf|docx|xlsx)"
IMAGE_NAME_PATTERN = r"[0-9a-f]{32}\.(?:jpg|png|webp)"
_NAME = re.compile(NAME_PATTERN)
# Parts a macro-enabled or otherwise unexpected package has.
_MAX_ZIP_ENTRIES = 10_000
# Largest picture, in pixels, that is taken; Pillow's own limit is a warning.
_MAX_PIXELS = 100_000_000
_OFFICE_ZIP = {
    "docx": "word/document.xml",
    "xlsx": "xl/workbook.xml",
}


@dataclass(frozen=True)
class Kind:
    extension: str
    content_type: str
    image: bool = False


KINDS = {
    "jpg": Kind("jpg", "image/jpeg", image=True),
    "png": Kind("png", "image/png", image=True),
    "webp": Kind("webp", "image/webp", image=True),
    "pdf": Kind("pdf", "application/pdf"),
    "docx": Kind(
        "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    "xlsx": Kind(
        "xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
}
_PILLOW = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


def _image(data: bytes) -> str | None:
    Image.MAX_IMAGE_PIXELS = _MAX_PIXELS
    try:
        with Image.open(io.BytesIO(data)) as image:
            extension = _PILLOW.get(image.format or "")
            if extension is None or image.width * image.height > _MAX_PIXELS:
                return None
            image.verify()
    except UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError:
        return None
    return extension


def _office(data: bytes) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            names = package.namelist()
            if len(names) > _MAX_ZIP_ENTRIES or "[Content_Types].xml" not in names:
                return None
            # Macros make it a different, executable kind of file.
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                return None
            for extension, part in _OFFICE_ZIP.items():
                if part in names:
                    return extension
    except zipfile.BadZipFile, OSError, ValueError, NotImplementedError:
        return None
    return None


def detect(data: bytes) -> Kind | None:
    """The kind of file these bytes are, or None if it is not an allowed one."""
    if data.startswith(b"%PDF-"):
        return KINDS["pdf"]
    zipped = data.startswith(b"PK\x03\x04")
    extension = _office(data) if zipped else _image(data)
    return KINDS.get(extension or "")


def kind_of(name: str) -> Kind | None:
    """The kind of a stored name; None if it is not one."""
    if not _NAME.fullmatch(name):
        return None
    return KINDS[name.rsplit(".", 1)[1]]


def root() -> Path:
    return Path(settings.MEDIA_ROOT)


def store(data: bytes, kind: Kind) -> str:
    """Write the bytes under a new name; returns the name."""
    name = f"{uuid.uuid4().hex}.{kind.extension}"
    root().mkdir(parents=True, exist_ok=True)
    target = root() / name
    partial = root() / f"{name}.part"
    partial.write_bytes(data)
    partial.replace(target)
    return name
