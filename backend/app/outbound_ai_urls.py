"""Fail-closed validation for organisation-configured AI endpoints."""

from __future__ import annotations

import socket
from typing import Any
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit, urlunsplit

import httpx

from .config import settings


class UnsafeAIEndpointError(ValueError):
    pass


def _normalized_hosts(values: list[str] | tuple[str, ...]) -> set[str]:
    return {str(value).strip().casefold().rstrip(".") for value in values if str(value).strip()}


def _allowed_networks(values: list[str] | tuple[str, ...]):
    try:
        return tuple(ip_network(str(value).strip(), strict=False) for value in values if str(value).strip())
    except ValueError as error:
        raise UnsafeAIEndpointError("The platform AI CIDR allowlist is invalid") from error


def validate_outbound_ai_endpoint(
    value: str,
    *,
    allowed_hosts: list[str] | tuple[str, ...] = (),
    allowed_cidrs: list[str] | tuple[str, ...] = (),
) -> str:
    raw = str(value or "").strip()
    try:
        parsed = urlsplit(raw)
    except ValueError as error:
        raise UnsafeAIEndpointError("The AI endpoint URL is invalid") from error
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeAIEndpointError("The AI endpoint must use HTTP or HTTPS")
    if settings.environment == "production" and parsed.scheme != "https":
        raise UnsafeAIEndpointError("The AI endpoint must use HTTPS in production")
    if parsed.username or parsed.password:
        raise UnsafeAIEndpointError("The AI endpoint URL cannot contain credentials")
    if parsed.query or parsed.fragment:
        raise UnsafeAIEndpointError("The AI endpoint URL cannot contain a query or fragment")
    if not parsed.hostname:
        raise UnsafeAIEndpointError("The AI endpoint must include a hostname")
    hostname = parsed.hostname.casefold().rstrip(".")
    allowed_host_set = _normalized_hosts(allowed_hosts)
    networks = _allowed_networks(allowed_cidrs)
    try:
        addresses = {
            ip_address(item[4][0].split("%", 1)[0])
            for item in socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as error:
        raise UnsafeAIEndpointError("The AI endpoint hostname could not be resolved") from error
    if not addresses:
        raise UnsafeAIEndpointError("The AI endpoint hostname returned no addresses")
    host_is_allowed = hostname in allowed_host_set
    for address in addresses:
        cidr_allowed = any(address in network for network in networks)
        if host_is_allowed or cidr_allowed:
            continue
        if not address.is_global:
            raise UnsafeAIEndpointError("The AI endpoint resolves to a private or reserved address")
    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, netloc, path, "", ""))


def enforce_response_size(content: bytes, *, maximum_bytes: int = 2_000_000) -> None:
    if len(content) > maximum_bytes:
        raise ValueError("The AI endpoint response exceeded the permitted size")


async def bounded_ai_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    maximum_bytes: int = 2_000_000,
    **kwargs: Any,
) -> httpx.Response:
    """Read one decoded response incrementally and stop at the hard size cap.

    ``httpx.Response.aiter_bytes`` deliberately yields decoded bytes.  A
    reconstructed response must therefore not retain the original transfer
    encoding headers: doing so asks HTTPX to decode the already-decoded body a
    second time (and real gzip/zstd provider responses fail with
    ``httpx.DecodingError``).  The public response keeps all semantic headers
    while dropping only representation-length/encoding headers that no longer
    describe its in-memory body.
    """
    async with client.stream(method, url, **kwargs) as streamed:
        raw_length = streamed.headers.get("content-length", "").strip()
        if raw_length:
            try:
                declared_length = int(raw_length)
            except ValueError as error:
                raise ValueError("The AI endpoint returned an invalid content length") from error
            if declared_length < 0:
                raise ValueError("The AI endpoint returned an invalid content length")
            if declared_length > maximum_bytes:
                raise ValueError("The AI endpoint response exceeded the permitted size")
        chunks: list[bytes] = []
        total = 0
        async for chunk in streamed.aiter_bytes():
            total += len(chunk)
            if total > maximum_bytes:
                raise ValueError("The AI endpoint response exceeded the permitted size")
            chunks.append(chunk)
        decoded_headers = [
            (name, value)
            for name, value in streamed.headers.multi_items()
            if name.casefold() not in {
                "content-encoding",
                "content-length",
                "transfer-encoding",
            }
        ]
        return httpx.Response(
            streamed.status_code,
            headers=decoded_headers,
            content=b"".join(chunks),
            request=streamed.request,
            extensions=streamed.extensions,
        )
