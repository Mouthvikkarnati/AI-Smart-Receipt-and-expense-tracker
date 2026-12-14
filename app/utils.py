import hashlib
from io import BytesIO
from pathlib import PurePosixPath
from typing import Final

import pymupdf
from PIL import Image, UnidentifiedImageError

ALLOWED_MIME_BY_EXTENSION: Final[dict[str, str]] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


class InvalidUploadError(Exception):
    """The upload is empty, has an unsupported type, or cannot be decoded (HTTP 400)."""

    http_status: int = 400


class FileTooLargeError(InvalidUploadError):
    """The upload exceeds the configured size limit (HTTP 413)."""

    http_status: int = 413


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _matches_signature(mime_type: str, data: bytes) -> bool:
    if mime_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime_type == "application/pdf":
        return data.startswith(b"%PDF-")
    return False


def _is_decodable(mime_type: str, data: bytes) -> bool:
    if mime_type == "application/pdf":
        try:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                return document.page_count >= 1
        except pymupdf.FileDataError:
            return False
    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
        return True
    except (UnidentifiedImageError, OSError, SyntaxError):
        return False


def validate_upload(filename: str, data: bytes, max_bytes: int) -> str:
    """Validate an uploaded file and return its MIME type.

    Raises InvalidUploadError (400) or FileTooLargeError (413).
    """
    if len(data) > max_bytes:
        raise FileTooLargeError(f"File exceeds the {max_bytes // (1024 * 1024)} MB limit")
    if not data:
        raise InvalidUploadError("Uploaded file is empty")

    extension = PurePosixPath(filename.lower()).suffix
    mime_type = ALLOWED_MIME_BY_EXTENSION.get(extension)
    if mime_type is None:
        allowed = ", ".join(sorted(ALLOWED_MIME_BY_EXTENSION))
        raise InvalidUploadError(f"Unsupported file type '{extension}'. Allowed: {allowed}")
    if not _matches_signature(mime_type, data):
        raise InvalidUploadError("File contents do not match its extension")
    if not _is_decodable(mime_type, data):
        raise InvalidUploadError("File is corrupted or cannot be decoded")
    return mime_type
