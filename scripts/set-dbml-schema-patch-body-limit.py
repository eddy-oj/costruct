"""Allow bounded, atomic DBML schema updates through the public nginx edge.

Run on the Costruct host against the mounted nginx configuration. The caller
must verify the active configuration digest before changing it, then run
``nginx -t`` and reload or restore the backup.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
from datetime import datetime, timezone
from pathlib import Path


ANCHOR = """    location / {
        limit_req zone=mylimit burst=7;
        proxy_pass http://costruct2_app;
"""
MCP_ANCHOR = """    location ^~ /mcp/ {
        limit_req zone=mylimit burst=7;
"""
MCP_PATCH = """    location ^~ /mcp/ {
        # Canonical DBML mutations send one revision-checked model payload.
        client_max_body_size 8m;
        limit_req zone=mylimit burst=7;
"""
PATCH = """    # Atomic DBML updates carry the complete reviewed model. Limit only this
    # route to 8 MB; other application requests retain nginx's default limit.
    location ~ ^/api/v1/projects/[0-9a-f-]+/dbml-databases/[0-9a-f-]+/(schema-patch|versions)$ {
        client_max_body_size 8m;
        limit_req zone=mylimit burst=7;
        proxy_pass http://costruct2_app;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        proxy_http_version 1.1;
        proxy_read_timeout 300s;
    }

"""
CANVAS_PATCH = """    # DBML example rows are stored on a table node. Allow one bounded
    # 10,000-row board update while retaining the default limit elsewhere.
    location ~ ^/api/v1/boards/[0-9a-f-]+/operations$ {
        client_max_body_size 8m;
        limit_req zone=mylimit burst=7;
        proxy_pass http://costruct2_app;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        proxy_http_version 1.1;
        proxy_read_timeout 300s;
    }

"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--expected-sha256", required=True)
    args = parser.parse_args()
    original = args.config.read_bytes()
    observed = hashlib.sha256(original).hexdigest()
    if observed != args.expected_sha256:
        raise SystemExit(f"Refusing changed nginx configuration: {observed}")
    source = original.decode()
    updated = source
    if "# Atomic DBML updates carry the complete reviewed model." not in updated:
        if updated.count(ANCHOR) != 1:
            raise SystemExit("Expected exactly one unmodified Costruct proxy location")
        updated = updated.replace(ANCHOR, PATCH + ANCHOR, 1)
    if "# DBML example rows are stored on a table node." not in updated:
        if updated.count(ANCHOR) != 1:
            raise SystemExit("Expected exactly one unmodified Costruct proxy location")
        updated = updated.replace(ANCHOR, CANVAS_PATCH + ANCHOR, 1)
    if "location ^~ /mcp/ {\n        # Canonical DBML mutations" not in updated:
        if updated.count(MCP_ANCHOR) != 1:
            raise SystemExit("Expected exactly one unmodified project MCP location")
        updated = updated.replace(MCP_ANCHOR, MCP_PATCH, 1)
    if updated == source:
        raise SystemExit("Bounded DBML request limits are already installed")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = args.config.with_name(f"{args.config.name}.before-dbml-{stamp}")
    shutil.copy2(args.config, backup)
    args.config.write_text(updated)
    print(f"Backup: {backup}")
    print(f"Updated SHA-256: {hashlib.sha256(updated.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
