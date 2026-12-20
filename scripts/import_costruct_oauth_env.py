"""Import only compatible social OAuth credentials from Costruct.

The source is a Django environment and the target is a FastAPI environment,
so copying the entire file would import incompatible signing, callback,
database, billing, and deployment configuration. Values are never written to
stdout. Provider consoles must register Costruct2's native FastAPI callback.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


KEY_MAP = {
    "GOOGLE_AUTH_CLIENT_ID": "GOOGLE_OAUTH_CLIENT_ID",
    "GOOGLE_AUTH_CLIENT_SECRET": "GOOGLE_OAUTH_CLIENT_SECRET",
    "GITHUB_AUTH_CLIENT_ID": "GITHUB_OAUTH_CLIENT_ID",
    "GITHUB_AUTH_CLIENT_SECRET": "GITHUB_OAUTH_CLIENT_SECRET",
    "MICROSOFT_AUTH_CLIENT_ID": "MICROSOFT_OAUTH_CLIENT_ID",
    "MICROSOFT_AUTH_CLIENT_SECRET": "MICROSOFT_OAUTH_CLIENT_SECRET",
}


def entries(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = raw_line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    args = parser.parse_args()
    source = entries(args.source)
    target = entries(args.target)
    imported: set[str] = set()
    for source_key, target_key in KEY_MAP.items():
        value = source.get(source_key, "")
        if value:
            target[target_key] = value
            imported.add(target_key.split("_", 1)[0].title())
    if not imported:
        raise SystemExit("No compatible OAuth credentials were present in the source environment")
    args.target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=args.target.parent, delete=False) as handle:
        for key in sorted(target):
            handle.write(f"{key}={target[key]}\n")
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    temporary.replace(args.target)
    print("Imported configured OAuth providers: " + ", ".join(sorted(imported)))


if __name__ == "__main__":
    main()
