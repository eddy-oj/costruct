"""Bounded authenticated API concurrency smoke test.

This is deliberately a small delivery gate, not a capacity claim. Run a
production-shaped soak separately before launch.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import sys
from dataclasses import dataclass
from itertools import cycle
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx


WRITE_CONFIRMATION = "create-and-delete-temporary-boards"


@dataclass(frozen=True)
class Sample:
    operation: str
    status: int
    duration_ms: float
    error: str = ""

    @property
    def succeeded(self) -> bool:
        return 200 <= self.status < 300 and not self.error


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * quantile
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def summary(samples: list[Sample]) -> dict[str, float | int]:
    durations = [sample.duration_ms for sample in samples]
    failures = sum(not sample.succeeded for sample in samples)
    return {
        "requests": len(samples),
        "failures": failures,
        "error_rate": failures / len(samples) if samples else 1.0,
        "median_ms": statistics.median(durations) if durations else 0.0,
        "p95_ms": percentile(durations, 0.95),
        "max_ms": max(durations, default=0.0),
    }


async def measured_request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    operation: str,
    *,
    payload: dict[str, Any] | None = None,
) -> tuple[Sample, httpx.Response | None]:
    started = perf_counter()
    try:
        response = await client.request(method, path, json=payload)
        duration = (perf_counter() - started) * 1000
        error = "" if 200 <= response.status_code < 300 else response.text[:300]
        return Sample(operation, response.status_code, duration, error), response
    except Exception as exc:
        duration = (perf_counter() - started) * 1000
        return Sample(operation, 0, duration, f"{type(exc).__name__}: {exc}"), None


async def bounded_reads(
    client: httpx.AsyncClient,
    paths: list[tuple[str, str]],
    *,
    requests: int,
    concurrency: int,
) -> list[Sample]:
    semaphore = asyncio.Semaphore(concurrency)
    path_iterator = cycle(paths)

    async def one() -> Sample:
        operation, path = next(path_iterator)
        async with semaphore:
            sample, _response = await measured_request(client, "GET", path, operation)
            return sample

    return list(await asyncio.gather(*(one() for _ in range(requests))))


async def temporary_board_cycle(
    client: httpx.AsyncClient,
    project_id: str,
    index: int,
) -> list[Sample]:
    samples: list[Sample] = []
    board_id: str | None = None
    create, response = await measured_request(
        client,
        "POST",
        "/api/v1/boards",
        "write.board_create",
        payload={"project_id": project_id, "name": f"Load smoke {index}-{uuid4().hex[:8]}"},
    )
    samples.append(create)
    if response is None or not create.succeeded:
        return samples
    board = response.json()
    board_id = board["id"]
    node_id = str(uuid4())
    operation, _ = await measured_request(
        client,
        "POST",
        f"/api/v1/boards/{board_id}/operations",
        "write.board_operation",
        payload={
            "clientRequestId": f"load-smoke-{uuid4()}",
            "baseRevision": int(board.get("revision", 0)),
            "operations": [{
                "entity": "node",
                "action": "create",
                "id": node_id,
                "data": {
                    "node_type": "rect",
                    "x": 0,
                    "y": 0,
                    "width": 120,
                    "height": 72,
                    "style": {},
                    "label": {"text": "Load smoke"},
                    "layer_index": 0,
                    "lift": 0,
                    "locked": False,
                    "hidden": False,
                    "payload": {"loadSmoke": True},
                    "sort_order": 0,
                },
            }],
        },
    )
    samples.append(operation)
    cleanup, _ = await measured_request(
        client, "DELETE", f"/api/v1/boards/{board_id}", "write.board_cleanup"
    )
    samples.append(cleanup)
    return samples


async def bounded_writes(
    client: httpx.AsyncClient,
    project_id: str,
    *,
    cycles: int,
    concurrency: int,
) -> list[Sample]:
    semaphore = asyncio.Semaphore(concurrency)

    async def one(index: int) -> list[Sample]:
        async with semaphore:
            return await temporary_board_cycle(client, project_id, index)

    groups = await asyncio.gather(*(one(index) for index in range(cycles)))
    return [sample for group in groups for sample in group]


async def run(args: argparse.Namespace) -> int:
    if args.read_requests < 1 or args.read_concurrency < 1 or args.write_cycles < 0 or args.write_concurrency < 1:
        raise SystemExit("Request counts must be non-negative and concurrency must be at least one")
    if not 0 <= args.max_error_rate <= 1 or args.max_p95_ms <= 0:
        raise SystemExit("Budgets require max-error-rate in [0, 1] and positive max-p95-ms")
    if args.write_cycles and args.confirm_writes != WRITE_CONFIRMATION:
        raise SystemExit(
            f"--confirm-writes {WRITE_CONFIRMATION} is required when --write-cycles is non-zero"
        )
    timeout = httpx.Timeout(args.timeout_seconds)
    limits = httpx.Limits(
        max_connections=max(args.read_concurrency, args.write_concurrency) + 4,
        max_keepalive_connections=max(args.read_concurrency, args.write_concurrency),
    )
    async with httpx.AsyncClient(base_url=args.base_url.rstrip("/"), timeout=timeout, limits=limits) as client:
        login = await client.post("/api/v1/auth/login", json={"email": args.email, "password": args.password})
        login.raise_for_status()
        token = login.json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        projects_response = await client.get("/api/v1/projects")
        projects_response.raise_for_status()
        projects = projects_response.json()
        if not projects:
            raise SystemExit("The load identity cannot access a project")
        project_id = str(projects[0]["id"])
        boards_response = await client.get(f"/api/v1/projects/{project_id}/boards")
        boards_response.raise_for_status()
        boards = boards_response.json()
        if not boards:
            raise SystemExit("The selected project has no active board")
        board_id = str(boards[0]["id"])

        read_paths = [
            ("read.projects", "/api/v1/projects"),
            ("read.boards", f"/api/v1/projects/{project_id}/boards"),
            ("read.snapshot", f"/api/v1/boards/{board_id}/snapshot"),
        ]
        for operation, path in read_paths:
            warmup, _ = await measured_request(client, "GET", path, operation)
            if not warmup.succeeded:
                raise SystemExit(f"Warm-up failed for {operation}: HTTP {warmup.status} {warmup.error}")

        started = perf_counter()
        reads = await bounded_reads(
            client, read_paths, requests=args.read_requests, concurrency=args.read_concurrency
        )
        writes = await bounded_writes(
            client,
            project_id,
            cycles=args.write_cycles,
            concurrency=args.write_concurrency,
        ) if args.write_cycles else []
        elapsed = perf_counter() - started

    samples = reads + writes
    result = summary(samples)
    throughput = len(samples) / elapsed if elapsed else 0.0
    print(
        f"requests={result['requests']} failures={result['failures']} "
        f"error_rate={result['error_rate']:.3%} median_ms={result['median_ms']:.1f} "
        f"p95_ms={result['p95_ms']:.1f} max_ms={result['max_ms']:.1f} "
        f"throughput_rps={throughput:.1f}"
    )
    failures = [sample for sample in samples if not sample.succeeded]
    for sample in failures[:10]:
        print(
            f"failure operation={sample.operation} status={sample.status} error={sample.error}",
            file=sys.stderr,
        )
    if float(result["error_rate"]) > args.max_error_rate:
        print(f"Error-rate budget exceeded: {result['error_rate']:.3%} > {args.max_error_rate:.3%}", file=sys.stderr)
        return 1
    if float(result["p95_ms"]) > args.max_p95_ms:
        print(f"p95 budget exceeded: {result['p95_ms']:.1f}ms > {args.max_p95_ms:.1f}ms", file=sys.stderr)
        return 1
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--base-url", default=os.getenv("LOAD_TEST_BASE_URL", "http://127.0.0.1:8010"))
    result.add_argument("--email", default=os.getenv("LOAD_TEST_EMAIL", "demo@example.com"))
    result.add_argument("--password", default=os.getenv("LOAD_TEST_PASSWORD", "demo-password"))
    result.add_argument("--read-requests", type=int, default=180)
    result.add_argument("--read-concurrency", type=int, default=12)
    result.add_argument("--write-cycles", type=int, default=0)
    result.add_argument("--write-concurrency", type=int, default=4)
    result.add_argument("--confirm-writes", default="")
    result.add_argument("--timeout-seconds", type=float, default=10.0)
    result.add_argument("--max-error-rate", type=float, default=0.0)
    result.add_argument("--max-p95-ms", type=float, default=1000.0)
    return result


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parser().parse_args())))
