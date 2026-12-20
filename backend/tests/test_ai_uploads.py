from __future__ import annotations

import io

import pytest
from PIL import Image
from pypdf import PdfWriter

from app.ai_uploads import extract_upload, safe_filename, validate_and_scan


def test_upload_validation_rejects_active_or_mismatched_content():
    assert safe_filename("../../evidence.txt") == "evidence.txt"
    with pytest.raises(ValueError, match="malware safety scan"):
        validate_and_scan("evidence.txt", "text/plain", b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE")
    with pytest.raises(ValueError, match="does not match"):
        validate_and_scan("diagram.png", "image/png", b"not a png")
    with pytest.raises(ValueError, match="Active XML"):
        validate_and_scan("evidence.xml", "text/xml", b"<!DOCTYPE root><root />")


def test_upload_extraction_handles_pdf_text_and_sanitized_vision_inputs():
    text, image_data, kind = extract_upload(b"release owner: security", "text/plain", "evidence.txt")
    assert text == "release owner: security"
    assert image_data == ""
    assert kind == "text"

    pdf = PdfWriter()
    pdf.add_blank_page(width=100, height=100)
    pdf_bytes = io.BytesIO()
    pdf.write(pdf_bytes)
    validate_and_scan("evidence.pdf", "application/pdf", pdf_bytes.getvalue())
    text, image_data, kind = extract_upload(pdf_bytes.getvalue(), "application/pdf", "evidence.pdf")
    assert text == ""
    assert image_data == ""
    assert kind == "text"

    image = Image.new("RGB", (4, 4), color=(20, 80, 140))
    image_bytes = io.BytesIO()
    image.save(image_bytes, format="PNG")
    validate_and_scan("diagram.png", "image/png", image_bytes.getvalue())
    text, image_data, kind = extract_upload(image_bytes.getvalue(), "image/png", "diagram.png")
    assert text == ""
    assert image_data
    assert kind == "vision:image/png"
