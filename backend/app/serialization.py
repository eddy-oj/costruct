from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID


def json_value(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return value


def model_dict(model: Any, *fields: str) -> dict[str, Any]:
    return {field: json_value(getattr(model, field)) for field in fields}
