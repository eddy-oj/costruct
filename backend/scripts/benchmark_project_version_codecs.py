#!/usr/bin/env python3
"""Benchmark project-version JSON and compression codecs on real local data.

The database is opened read-only. Legacy inline BPMN authority is extracted in
memory so the measured snapshot, diff, and blob match the post-P1 storage shape.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import sqlite3
import statistics
import time
import zlib
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import orjson
import zstandard

BPMN_AUTHORITY_FIELDS = (
    "semantic_document",
    "canonical_xml",
    "validation_report",
)
BPMN_AUTHORITY_BLOB_REF = "authority_blob_sha256"


@dataclass(frozen=True)
class Measurement:
    payload: str
    operation: str
    codec: str
    median_ms: float
    throughput_mib_s: float
    output_bytes: int
    ratio: float


def _apply_diff(state: dict[str, Any], diff: dict[str, Any]) -> None:
    state["schema_version"] = diff.get(
        "schema_version", state.get("schema_version", 1),
    )
    sections = state.setdefault("sections", {})
    for name, changes in diff.get("sections", {}).items():
        rows = sections.setdefault(name, {})
        for key in changes.get("removed", []):
            rows.pop(key, None)
        rows.update(changes.get("added", {}))
        rows.update(changes.get("updated", {}))


def _artifact(con: sqlite3.Connection, version_id: str) -> dict[str, Any]:
    row = con.execute(
        """
        SELECT a.payload, a.checksum
        FROM project_version_artifacts AS a
        WHERE a.version_id = ?
        """,
        (version_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Version {version_id} has no artifact")
    raw = zlib.decompress(row[0])
    if hashlib.sha256(raw).hexdigest() != row[1]:
        raise ValueError(f"Version {version_id} has an invalid artifact checksum")
    value = orjson.loads(raw)
    if not isinstance(value, dict):
        raise TypeError(f"Version {version_id} artifact is not an object")
    return value


def _version_row(
    con: sqlite3.Connection,
    project_id: str,
    sequence: int | None,
) -> sqlite3.Row:
    where = "project_id = ?"
    parameters: list[Any] = [project_id]
    if sequence is not None:
        where += " AND sequence = ?"
        parameters.append(sequence)
    row = con.execute(
        f"""
        SELECT id, project_id, sequence, base_version_id, artifact_kind
        FROM project_versions
        WHERE {where}
        ORDER BY sequence DESC
        LIMIT 1
        """,
        parameters,
    ).fetchone()
    if row is None:
        target = "latest" if sequence is None else str(sequence)
        raise ValueError(f"Project {project_id} has no {target} version")
    return row


def _reconstruct(
    con: sqlite3.Connection,
    project_id: str,
    sequence: int | None = None,
) -> tuple[sqlite3.Row, dict[str, Any]]:
    version = _version_row(con, project_id, sequence)
    base_id = version["base_version_id"] or version["id"]
    base = con.execute(
        "SELECT sequence FROM project_versions WHERE id = ? AND project_id = ?",
        (base_id, project_id),
    ).fetchone()
    if base is None:
        raise ValueError("Version chain has no snapshot base")
    chain = con.execute(
        """
        SELECT id, sequence
        FROM project_versions
        WHERE project_id = ? AND sequence BETWEEN ? AND ?
        ORDER BY sequence
        """,
        (project_id, base["sequence"], version["sequence"]),
    ).fetchall()
    state = _artifact(con, chain[0]["id"])
    for item in chain[1:]:
        _apply_diff(state, _artifact(con, item["id"]))
    return version, state


def _externalize_authority(
    state: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    post_p1 = deepcopy(state)
    rows = post_p1.get("sections", {}).get("bpmn_definitions", {})
    blobs: dict[str, dict[str, Any]] = {}
    for row in rows.values():
        if not isinstance(row, dict) or BPMN_AUTHORITY_BLOB_REF in row:
            continue
        authority = {
            "schema_version": 1,
            **{field: row.get(field) for field in BPMN_AUTHORITY_FIELDS},
        }
        raw = orjson.dumps(authority, option=orjson.OPT_SORT_KEYS)
        checksum = hashlib.sha256(raw).hexdigest()
        blobs[checksum] = authority
        for field in BPMN_AUTHORITY_FIELDS:
            row.pop(field, None)
        row[BPMN_AUTHORITY_BLOB_REF] = checksum
    return post_p1, list(blobs.values())


def _diff_states(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    before_sections = before.get("sections", {})
    after_sections = after.get("sections", {})
    for name in before_sections.keys() | after_sections.keys():
        old_rows = before_sections.get(name, {})
        new_rows = after_sections.get(name, {})
        added = {key: new_rows[key] for key in new_rows.keys() - old_rows.keys()}
        removed = sorted(old_rows.keys() - new_rows.keys())
        updated = {
            key: new_rows[key]
            for key in old_rows.keys() & new_rows.keys()
            if old_rows[key] != new_rows[key]
        }
        if added or removed or updated:
            result[name] = {
                "added": added,
                "updated": updated,
                "removed": removed,
            }
    return {"schema_version": after.get("schema_version", 1), "sections": result}


def _timed(
    function: Callable[[], Any],
    input_bytes: int,
    *,
    samples: int,
) -> tuple[float, float, Any]:
    function()
    timings: list[float] = []
    result: Any = None
    gc.disable()
    try:
        for _ in range(samples):
            started = time.perf_counter_ns()
            result = function()
            timings.append((time.perf_counter_ns() - started) / 1_000_000)
    finally:
        gc.enable()
    median_ms = statistics.median(timings)
    throughput = (input_bytes / (1024 * 1024)) / max(median_ms / 1000, 1e-9)
    return median_ms, throughput, result


def _sample_count(size: int) -> int:
    return max(5, min(31, (64 * 1024 * 1024) // max(size, 1)))


def _benchmark_payload(name: str, value: Any) -> list[Measurement]:
    canonical = orjson.dumps(value, option=orjson.OPT_SORT_KEYS)
    samples = _sample_count(len(canonical))
    results: list[Measurement] = []

    serializers: tuple[tuple[str, Callable[[], bytes]], ...] = (
        ("stdlib-json", lambda: json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")),
        ("orjson", lambda: orjson.dumps(value, option=orjson.OPT_SORT_KEYS)),
    )
    for codec, operation in serializers:
        elapsed, throughput, output = _timed(
            operation, len(canonical), samples=samples,
        )
        results.append(Measurement(
            name, "serialize", codec, elapsed, throughput,
            len(output), len(output) / max(len(canonical), 1),
        ))

    parsers: tuple[tuple[str, Callable[[], Any]], ...] = (
        ("stdlib-json", lambda: json.loads(canonical)),
        ("orjson", lambda: orjson.loads(canonical)),
    )
    for codec, operation in parsers:
        elapsed, throughput, _ = _timed(
            operation, len(canonical), samples=samples,
        )
        results.append(Measurement(
            name, "deserialize", codec, elapsed, throughput,
            len(canonical), 1.0,
        ))

    zstd_compressors = {
        "zstd-1": zstandard.ZstdCompressor(level=1),
        "zstd-3": zstandard.ZstdCompressor(level=3),
        "zstd-6": zstandard.ZstdCompressor(level=6),
    }
    compressed: dict[str, bytes] = {"zlib-6": zlib.compress(canonical, level=6)}
    compressed.update({
        name_: compressor.compress(canonical)
        for name_, compressor in zstd_compressors.items()
    })
    compressors: dict[str, Callable[[], bytes]] = {
        "zlib-6": lambda: zlib.compress(canonical, level=6),
        **{
            name_: (lambda compressor=compressor: compressor.compress(canonical))
            for name_, compressor in zstd_compressors.items()
        },
    }
    for codec, operation in compressors.items():
        elapsed, throughput, output = _timed(
            operation, len(canonical), samples=samples,
        )
        results.append(Measurement(
            name, "compress", codec, elapsed, throughput,
            len(output), len(output) / max(len(canonical), 1),
        ))

    decompressor = zstandard.ZstdDecompressor()
    decompressors: dict[str, Callable[[], bytes]] = {
        "zlib-6": lambda: zlib.decompress(compressed["zlib-6"]),
        "zstd-1": lambda: decompressor.decompress(compressed["zstd-1"]),
        "zstd-3": lambda: decompressor.decompress(compressed["zstd-3"]),
        "zstd-6": lambda: decompressor.decompress(compressed["zstd-6"]),
    }
    for codec, operation in decompressors.items():
        elapsed, throughput, output = _timed(
            operation, len(canonical), samples=samples,
        )
        if output != canonical:
            raise ValueError(f"{codec} failed to round-trip {name}")
        results.append(Measurement(
            name, "decompress", codec, elapsed, throughput,
            len(output), 1.0,
        ))
    return results


def _format_bytes(value: int) -> str:
    units = ("B", "KiB", "MiB", "GiB")
    amount = float(value)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    raise AssertionError("unreachable")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("costruct2.db"))
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--sequence", type=int)
    args = parser.parse_args()

    database = args.database.resolve()
    con = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        version, current = _reconstruct(con, args.project_id, args.sequence)
        current, authority_blobs = _externalize_authority(current)
        payloads: list[tuple[str, Any]] = [("snapshot", current)]
        if version["sequence"] > 1:
            _, previous = _reconstruct(
                con, args.project_id, version["sequence"] - 1,
            )
            previous, _ = _externalize_authority(previous)
            payloads.append(("diff", _diff_states(previous, current)))
        if authority_blobs:
            largest_blob = max(
                authority_blobs,
                key=lambda item: len(orjson.dumps(item)),
            )
            payloads.append(("largest-authority-blob", largest_blob))
    finally:
        con.close()

    measurements = [
        measurement
        for name, payload in payloads
        for measurement in _benchmark_payload(name, payload)
    ]
    print(
        f"Database: {database}\n"
        f"Project: {args.project_id} at version {version['sequence']}\n"
    )
    print("| Payload | Operation | Codec | Median | Throughput | Output | Ratio |")
    print("|---|---|---:|---:|---:|---:|---:|")
    for item in measurements:
        print(
            f"| {item.payload} | {item.operation} | {item.codec} | "
            f"{item.median_ms:.3f} ms | {item.throughput_mib_s:.1f} MiB/s | "
            f"{_format_bytes(item.output_bytes)} | {item.ratio:.3f} |"
        )


if __name__ == "__main__":
    main()
