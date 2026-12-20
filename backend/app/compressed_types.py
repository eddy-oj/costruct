from __future__ import annotations

import hashlib
import zlib
from typing import Any

import orjson
from sqlalchemy.types import LargeBinary, TypeDecorator


_MAGIC = b"CSTZ1"
_DIGEST_BYTES = 32


def compress_bytes(raw: bytes, *, level: int = 6) -> bytes:
    """Return a self-validating compressed value suitable for database storage."""

    return _MAGIC + hashlib.sha256(raw).digest() + zlib.compress(raw, level=level)


def decompress_bytes(value: bytes) -> bytes:
    if not value.startswith(_MAGIC) or len(value) < len(_MAGIC) + _DIGEST_BYTES:
        # This keeps rolling deployments and pre-migration SQLite rows readable.
        return value
    digest_start = len(_MAGIC)
    payload_start = digest_start + _DIGEST_BYTES
    raw = zlib.decompress(value[payload_start:])
    if hashlib.sha256(raw).digest() != value[digest_start:payload_start]:
        raise ValueError("Compressed database value checksum mismatch")
    return raw


class CompressedText(TypeDecorator[str]):
    """UTF-8 text stored as a checksummed zlib blob."""

    impl = LargeBinary
    cache_ok = True

    @property
    def python_type(self) -> type[str]:
        return str

    def process_bind_param(self, value: str | bytes | None, dialect: Any) -> bytes | None:
        del dialect
        if value is None:
            return None
        if isinstance(value, bytes):
            return value if value.startswith(_MAGIC) else compress_bytes(value)
        return compress_bytes(value.encode("utf-8"))

    def process_result_value(self, value: str | bytes | None, dialect: Any) -> str | None:
        del dialect
        if value is None or isinstance(value, str):
            return value
        return decompress_bytes(bytes(value)).decode("utf-8")


class CompressedJSON(TypeDecorator[Any]):
    """JSON stored canonically in a checksummed zlib blob."""

    impl = LargeBinary
    cache_ok = True

    @property
    def python_type(self) -> type[dict[str, Any]]:
        return dict

    def process_bind_param(self, value: Any, dialect: Any) -> bytes | None:
        del dialect
        if value is None:
            return None
        if isinstance(value, bytes):
            return value if value.startswith(_MAGIC) else compress_bytes(value)
        return compress_bytes(orjson.dumps(value, option=orjson.OPT_SORT_KEYS))

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        del dialect
        if value is None or isinstance(value, (dict, list, int, float, bool)):
            return value
        raw = value.encode("utf-8") if isinstance(value, str) else bytes(value)
        return orjson.loads(decompress_bytes(raw))
