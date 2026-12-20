from __future__ import annotations

import hashlib
import re


def guide_sections(content: str) -> list[tuple[str, str, str]]:
    matches = list(re.finditer(r"(?m)^(#{1,6})\s+(.+?)\s*$", content))
    sections: list[tuple[str, str, str]] = []
    for index, match in enumerate(matches):
        heading = match.group(2).strip()
        body_end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
        body = content[match.end():body_end].strip()
        stable_id = hashlib.sha256(
            f"{index}:{heading.casefold()}".encode("utf-8")
        ).hexdigest()[:12]
        sections.append((stable_id, heading, body))
    if not sections and content.strip():
        sections.append((hashlib.sha256(b"guide-body").hexdigest()[:12], "Guide", content.strip()))
    return sections


def matched_guide_sections(
    content: str,
    query: str,
    limit: int = 3,
) -> list[tuple[str, str, str]]:
    terms = set(re.findall(r"[a-z0-9]{3,}", query.casefold()))
    ranked: list[tuple[int, int, tuple[str, str, str]]] = []
    for index, section in enumerate(guide_sections(content)):
        section_terms = set(re.findall(
            r"[a-z0-9]{3,}", f"{section[1]} {section[2]}".casefold()
        ))
        heading_terms = set(re.findall(r"[a-z0-9]{3,}", section[1].casefold()))
        score = len(terms & heading_terms) * 3 + len(terms & section_terms)
        if score:
            ranked.append((-score, index, section))
    ranked.sort()
    return [item[2] for item in ranked[:limit]]
