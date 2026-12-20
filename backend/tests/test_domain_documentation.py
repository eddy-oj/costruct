from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domain_specialists.documentation import (
    MAX_DOCUMENT_CONTENT,
    DocumentationDelete,
    DocumentationPatch,
    DocumentationState,
    apply_documentation_patch,
    serialize_documentation,
)


def test_documentation_normalizes_newlines_and_appends_with_one_separator() -> None:
    current = DocumentationState(title=" Runbook ", content="First\r\nline\n")
    patch = DocumentationPatch(
        document_id=uuid4(),
        content="\r\nSecond line\r\n",
        content_mode="append",
    )
    updated = apply_documentation_patch(current, patch)
    assert updated.title == "Runbook"
    assert updated.content == "First\nline\n\nSecond line\n"
    assert "\\r" not in serialize_documentation(updated)


def test_documentation_patch_distinguishes_unlink_from_omitted_field() -> None:
    linked = DocumentationState(title="Spec", model_object_id=uuid4())
    patch = DocumentationPatch(document_id=uuid4(), model_object_id=None)
    updated = apply_documentation_patch(linked, patch)
    assert updated.model_object_id is None


def test_documentation_rejects_empty_patch_nul_and_content_over_limit() -> None:
    with pytest.raises(ValidationError, match="at least one"):
        DocumentationPatch(document_id=uuid4())
    with pytest.raises(ValidationError, match="NUL"):
        DocumentationState(title="Spec", content="unsafe\x00value")
    with pytest.raises(ValidationError):
        DocumentationState(title="Spec", content="x" * (MAX_DOCUMENT_CONTENT + 1))


def test_document_delete_requires_revision_and_exact_user_intent_proof() -> None:
    value = {
        "document_id": uuid4(),
        "expected_updated_at": datetime.now(timezone.utc),
        "confirmed_user_intent": "delete_document",
        "confirm_delete": True,
        "deletion_reason": "The user explicitly requested deletion of this obsolete document.",
    }
    assert DocumentationDelete.model_validate(value).confirm_delete is True
    with pytest.raises(ValidationError, match="Field required"):
        DocumentationDelete.model_validate({
            key: item for key, item in value.items() if key != "expected_updated_at"
        })
    with pytest.raises(ValidationError, match="delete_document"):
        DocumentationDelete.model_validate({**value, "confirmed_user_intent": "archive"})
