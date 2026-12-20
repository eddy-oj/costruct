from __future__ import annotations

"""XML 1.0 name validation shared by BPMN schemas and reference checks."""


from functools import lru_cache


# Canonical BPMN XML requests are bounded to 2 MB at the public API.  Keeping
# the per-name guard at that same byte ceiling is a resource limit, not a
# restriction of the XML Schema NCName lexical space: no accepted document can
# contain a larger identifier in the first place.
MAX_XML_NCNAME_UTF8_BYTES = 2_000_000


def is_xml_name_start(character: str) -> bool:
    value = ord(character)
    return (
        character == "_"
        or 0x41 <= value <= 0x5A
        or 0x61 <= value <= 0x7A
        or 0xC0 <= value <= 0xD6
        or 0xD8 <= value <= 0xF6
        or 0xF8 <= value <= 0x2FF
        or 0x370 <= value <= 0x37D
        or 0x37F <= value <= 0x1FFF
        or 0x200C <= value <= 0x200D
        or 0x2070 <= value <= 0x218F
        or 0x2C00 <= value <= 0x2FEF
        or 0x3001 <= value <= 0xD7FF
        or 0xF900 <= value <= 0xFDCF
        or 0xFDF0 <= value <= 0xFFFD
        or 0x10000 <= value <= 0xEFFFF
    )


def is_xml_name_character(character: str) -> bool:
    value = ord(character)
    return (
        is_xml_name_start(character)
        or character in {"-", "."}
        or 0x30 <= value <= 0x39
        or value == 0xB7
        or 0x0300 <= value <= 0x036F
        or 0x203F <= value <= 0x2040
    )


def is_ncname(value: str) -> bool:
    # Do not retain document-sized attacker-controlled strings in a cache.
    return _is_ncname_cached(value) if len(value) <= 256 else _is_ncname(value)


@lru_cache(maxsize=8192)
def _is_ncname_cached(value: str) -> bool:
    return _is_ncname(value)


def _is_ncname(value: str) -> bool:
    """Return whether *value* matches XML 1.0 Fifth Edition ``NCName``."""

    return bool(
        value
        and is_xml_name_start(value[0])
        and all(is_xml_name_character(character) for character in value[1:])
    )


def validate_xml_ncname(value: str) -> str:
    """Validate a BPMN XML identifier without narrowing Unicode NCName."""

    if len(value.encode("utf-8")) > MAX_XML_NCNAME_UTF8_BYTES:
        raise ValueError(
            "xml_ncname_resource_limit_exceeded: XML NCName exceeds the "
            f"{MAX_XML_NCNAME_UTF8_BYTES}-byte document resource boundary"
        )
    if not is_ncname(value):
        raise ValueError("Value must be an XML 1.0 NCName")
    return value
