#!/usr/bin/env python3
"""Fail CI when tracked source contains a credential-shaped value."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path


PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "GitHub token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
    "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "Stripe live secret": re.compile(r"\bsk_live_[A-Za-z0-9]{20,}\b"),
    "Stripe webhook secret": re.compile(r"\bwhsec_[A-Za-z0-9]{20,}\b"),
    "OpenAI API key": re.compile(
        r"\bsk-(?:(?:proj|svcacct)-[A-Za-z0-9_-]{30,}|[A-Za-z0-9]{40,})\b"
    ),
    "Anthropic API key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{30,}\b"),
}


def tracked_files() -> list[Path]:
    output = subprocess.check_output(["git", "ls-files", "-z"])
    return [Path(value.decode()) for value in output.split(b"\0") if value]


def main() -> int:
    findings: list[str] = []
    for path in tracked_files():
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for name, pattern in PATTERNS.items():
            if pattern.search(content):
                findings.append(f"{path}: credential-shaped {name}")
    if findings:
        print("\n".join(findings))
        return 1
    print(f"Secret-pattern check passed across {len(tracked_files())} tracked files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
