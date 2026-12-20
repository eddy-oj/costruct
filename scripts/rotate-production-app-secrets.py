#!/usr/bin/env python3
"""Atomically rotate Costruct2-owned production secrets without printing them."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import stat


ROTATED_KEYS = (
    "COSTRUCT_JWT_SECRET",
    "COSTRUCT_DATABASE_CONNECTION_SECRET",
    "COSTRUCT_AGENT_WORKER_SECRET",
    "COSTRUCT_METRICS_BEARER_TOKEN",
)
CONFIRMATION = "rotate-exposed-production-app-secrets"


def rotate(path: Path) -> tuple[str, ...]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Production environment must be a regular, non-symlink file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise ValueError("Production environment must not be readable by group or other users")

    lines = path.read_text().splitlines(keepends=True)
    seen: dict[str, int] = {key: 0 for key in ROTATED_KEYS}
    rotated: list[str] = []
    output: list[str] = []
    for line in lines:
        key, separator, _value = line.rstrip("\r\n").partition("=")
        if separator and key in seen:
            seen[key] += 1
            if seen[key] > 1:
                raise ValueError(f"Production environment contains duplicate {key}")
            newline = "\r\n" if line.endswith("\r\n") else "\n"
            output.append(f"{key}={secrets.token_urlsafe(48)}{newline}")
            rotated.append(key)
        else:
            output.append(line)

    missing = [key for key, count in seen.items() if count == 0]
    if missing:
        raise ValueError("Production environment is missing: " + ", ".join(missing))

    temporary = path.with_name(f".{path.name}.rotate-{os.getpid()}")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.writelines(output)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if temporary.exists():
            temporary.unlink()
    return tuple(rotated)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--confirm", required=True)
    arguments = parser.parse_args()
    if arguments.confirm != CONFIRMATION:
        raise SystemExit(f"Rotation refused: --confirm must be {CONFIRMATION}")
    rotated = rotate(arguments.env)
    print("Rotated Costruct2-owned secrets: " + ", ".join(rotated))
    print("No secret values were printed. Provider and database credentials still require separate rotation.")


if __name__ == "__main__":
    main()
