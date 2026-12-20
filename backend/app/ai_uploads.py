from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader

MAX_TEXT_CHARS = 50_000
MAX_PDF_PAGES = 100
MAX_IMAGE_PIXELS = 25_000_000
MAX_IMAGE_DIMENSION = 8_192

MIME_EXTENSIONS = {
    "text/plain": {".txt"},
    "text/markdown": {".md"},
    "text/csv": {".csv"},
    "text/xml": {".xml"},
    "application/xml": {".xml"},
    "application/json": {".json"},
    "application/pdf": {".pdf"},
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/gif": {".gif"},
    "image/webp": {".webp"},
}

FILE_SIGNATURES = {
    "application/pdf": lambda value: value.startswith(b"%PDF-"),
    "image/png": lambda value: value.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda value: value.startswith(b"\xff\xd8\xff"),
    "image/gif": lambda value: value.startswith((b"GIF87a", b"GIF89a")),
    "image/webp": lambda value: len(value) >= 12 and value[:4] == b"RIFF" and value[8:12] == b"WEBP",
}


def safe_filename(filename: str) -> str:
    value = Path(filename.strip()).name[:240]
    if not value or value in {".", ".."}:
        raise ValueError("A valid filename is required")
    return value


def validate_and_scan(filename: str, mime_type: str, content: bytes) -> str:
    """Reject mismatched, executable, active, and well-known malware payloads."""
    extension = Path(filename.lower()).suffix
    if extension not in MIME_EXTENSIONS.get(mime_type, set()):
        raise ValueError("The filename extension does not match the declared file type")
    signature = FILE_SIGNATURES.get(mime_type)
    if signature and not signature(content):
        raise ValueError("The file content does not match its declared file type")
    if content.startswith((b"MZ", b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf")):
        raise ValueError("Executable files cannot be used as AI context")
    upper_sample = content[:256_000].upper()
    if b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in upper_sample:
        raise ValueError("The upload failed the malware safety scan")
    if mime_type.startswith("text/") or mime_type in {"application/json", "application/xml"}:
        if b"\x00" in content:
            raise ValueError("Text context files cannot contain binary data")
        if b"<!ENTITY" in upper_sample or b"<!DOCTYPE" in upper_sample:
            raise ValueError("Active XML declarations cannot be used as AI context")
    return "clean"


def extract_upload(content: bytes, mime_type: str, filename: str) -> tuple[str, str, str]:
    """Return extracted text or a validated, sanitized vision image."""
    if mime_type == "application/pdf":
        try:
            reader = PdfReader(io.BytesIO(content))
        except Exception as error:
            raise ValueError(f"The PDF could not be read: {error}") from error
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError(f"PDFs are limited to {MAX_PDF_PAGES} pages")
        pages: list[str] = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
            if sum(map(len, pages)) >= MAX_TEXT_CHARS:
                break
        return _truncate("\n\f\n".join(pages)), "", "text"

    if mime_type.startswith("text/") or mime_type in {"application/json", "application/xml"}:
        return _truncate(content.decode("utf-8", errors="replace")), "", "text"

    expected_format = {
        "image/png": "PNG", "image/jpeg": "JPEG", "image/gif": "GIF", "image/webp": "WEBP",
    }.get(mime_type)
    if not expected_format:
        raise ValueError("This context file type cannot be extracted")
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.format != expected_format:
                raise ValueError("The image content does not match its declared file type")
            width, height = image.size
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError("Image dimensions exceed the safe processing limit")
            image.load()
            if max(width, height) > MAX_IMAGE_DIMENSION:
                image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION))
            sanitized = image.convert("RGBA" if image.mode in {"RGBA", "LA"} else "RGB")
            output_format = "PNG" if mime_type == "image/gif" else expected_format
            output_mime = "image/png" if mime_type == "image/gif" else mime_type
            if output_format == "JPEG" and sanitized.mode != "RGB":
                sanitized = sanitized.convert("RGB")
            output = io.BytesIO()
            sanitized.save(output, format=output_format, **({"quality": 90, "optimize": True} if output_format in {"JPEG", "WEBP"} else {}))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("The image is invalid or unsafe") from error
    return "", base64.b64encode(output.getvalue()).decode("ascii"), f"vision:{output_mime}"


def _truncate(value: str) -> str:
    if len(value) <= MAX_TEXT_CHARS:
        return value
    return value[:MAX_TEXT_CHARS] + "\n\n[Content truncated at the safe context limit]"
