import pytest

from app.mcp_documents import validate_project_document_payload


def test_generated_table_catalogue_fits_bounded_mcp_document():
    payload = {"external_key": "erp-v0003-catalogue", "title": "ERP table catalogue", "markdown": "x" * 50_000}
    assert len(validate_project_document_payload(payload)["markdown"]) == 50_000
    payload["markdown"] = "x" * 100_001
    with pytest.raises(ValueError, match="at most 100000"):
        validate_project_document_payload(payload)
