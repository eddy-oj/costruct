from contextlib import asynccontextmanager
import asyncio
import ipaddress
import json
import logging
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import select, text
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import GZipMiddleware, GZipResponder
from starlette.types import Receive, Scope, Send

from .config import settings
from .bpmn.xsd_registry import normative_xsd_registry
from .bpmn.agent_classification import classification_only_semantic_document
from .bpmn.schemas import BpmnProcessDocument
from .bpmn.validator import validate_document
from .bpmn.xml_validation import validate_bpmn_xml
from .bpmn.normative_codec import normative_import_catalog
from .database import SessionLocal
from .models import BpmnDefinition
from .mcp_server import mcp_asgi_app
from .metrics import observe_http
from .model_object_counts import run_model_object_count_refresh
from .routers import agent_runs, ai_admin, ai_chat, ai_goals, admin, analytics, auth, billing, board_guides, boards, bpmn_io, combined_timeline_views, content_access, database_instances, dbml_versions, definition_sources, documents, invitations, mcp_tokens, metrics, organization_ai_providers, organizations, privacy, process_release_feeds, project_versions, projects, public, support, table_contracts, task_deliverables, timelines, version_governance, websockets
from .websocket_manager import connections
from .routers import bpmn_drafts

request_logger = logging.getLogger("costruct.request")
COOKIE_AUTH_PATHS = frozenset({"/api/v1/auth/refresh", "/api/v1/auth/logout"})
REFRESH_COOKIE_NAME = "costruct_refresh"


class TimedGZipResponder(GZipResponder):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.compression_timing_recorded = False

    async def apply_compression(self, body: bytes, *, more_body: bool) -> bytes:
        started = perf_counter()
        compressed = await super().apply_compression(body, more_body=more_body)
        if not self.compression_timing_recorded:
            self.compression_timing_recorded = True
            timing = f"compression;dur={(perf_counter() - started) * 1000:.2f}"
            headers = MutableHeaders(raw=self.initial_message["headers"])
            existing = headers.get("Server-Timing")
            headers["Server-Timing"] = f"{existing}, {timing}" if existing else timing
        return compressed


class TimedGZipMiddleware(GZipMiddleware):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and "gzip" in Headers(scope=scope).get("Accept-Encoding", ""):
            responder = TimedGZipResponder(
                self.app,
                self.minimum_size,
                compresslevel=self.compresslevel,
                thread_minimum_size=self.thread_minimum_size,
                exclude_content_types=self.exclude_content_types,
            )
            await responder(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


def route_template(request: Request) -> str:
    route = request.scope.get("route")
    value = getattr(route, "path", "")
    return value if isinstance(value, str) and value.startswith("/") else "/unmatched"


def rejects_cookie_auth_origin(request: Request) -> bool:
    """Reject browser cross-site use of the two ambient-cookie auth routes."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return False
    if request.url.path not in COOKIE_AUTH_PATHS or REFRESH_COOKIE_NAME not in request.cookies:
        return False
    origin = request.headers.get("origin")
    if origin is not None:
        return not _is_trusted_frontend_origin(origin)
    return request.headers.get("sec-fetch-site", "").lower() == "cross-site"


LOCAL_ORIGIN_ENVIRONMENTS = frozenset({"development", "test", "demo"})


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_trusted_frontend_origin(origin: str) -> bool:
    """Exact frontend origin, or a loopback alias of it in local environments.

    People open the dev server as localhost, 127.0.0.1 or [::1] interchangeably;
    treating those as different sites blocked session renewal and so every save.
    Deployed environments keep the exact-match rule.
    """
    configured = settings.frontend_origin.rstrip("/")
    candidate = origin.rstrip("/")
    if candidate == configured:
        return True
    if settings.environment not in LOCAL_ORIGIN_ENVIRONMENTS:
        return False
    try:
        expected, actual = urlsplit(configured), urlsplit(candidate)
        expected_port, actual_port = expected.port, actual.port
    except ValueError:
        return False
    return (
        actual.scheme == expected.scheme
        and actual_port == expected_port
        and _is_loopback_host(expected.hostname)
        and _is_loopback_host(actual.hostname)
    )


async def _warm_bpmn_validators() -> None:
    # Keep temporary source graphs out of the lifespan generator's locals:
    # that generator remains suspended for the entire server lifetime.
    # Compile the pinned BPMN schema registry during application startup so the
    # first user's element edit does not pay this one-off cost.
    # Build the cached schema fingerprint too: constructing the registry alone
    # left its expensive inventory walk on the first user's edit request.
    await asyncio.to_thread(lambda: normative_xsd_registry().inventory_sha256)
    async with SessionLocal() as warm_session:
        warm_row = (await warm_session.execute(
            select(BpmnDefinition.semantic_document, BpmnDefinition.canonical_xml)
            .order_by(BpmnDefinition.updated_at.desc())
            .limit(1)
        )).first()
    semantic_document = warm_row[0] if warm_row else None
    canonical_xml = warm_row[1] if warm_row else None
    if isinstance(semantic_document, dict):
        try:
            warm_document = BpmnProcessDocument.model_validate(
                classification_only_semantic_document(semantic_document)
            )
            await asyncio.to_thread(validate_document, warm_document)
            if canonical_xml:
                # Compile and exercise the offline XML validator too. The
                # registry fingerprint alone does not warm its pinned XSDs.
                catalog = normative_import_catalog(warm_document.normative_document) if warm_document.normative_document else None
                await asyncio.to_thread(validate_bpmn_xml, canonical_xml,
                    import_catalog=catalog, normative_authority=warm_document.normative_document is not None)
        except (ValidationError, ValueError, TypeError):
            request_logger.info('{"event":"bpmn_validation_warmup_skipped"}')


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await _warm_bpmn_validators()
    await connections.start()
    model_object_count_stop = asyncio.Event()
    model_object_count_task = asyncio.create_task(run_model_object_count_refresh(model_object_count_stop))
    try:
        yield
    finally:
        model_object_count_stop.set()
        await model_object_count_task
        await connections.close()
        await mcp_asgi_app.close()


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
app.add_middleware(TimedGZipMiddleware, minimum_size=1_024, compresslevel=5)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    supplied_request_id = request.headers.get("X-Request-ID", "")
    request_id = supplied_request_id if (
        0 < len(supplied_request_id) <= 64
        and all(character.isalnum() or character in "-_" for character in supplied_request_id)
    ) else uuid4().hex
    started = perf_counter()
    status_code = 500
    try:
        response = JSONResponse(
            status_code=403,
            content={"detail": {
                "code": "csrf_origin_rejected",
                "message": "Cookie-authenticated requests must originate from the Costruct web application.",
            }},
        ) if rejects_cookie_auth_origin(request) else await call_next(request)
        status_code = response.status_code
    except Exception:
        route_path = route_template(request)
        duration_seconds = perf_counter() - started
        observe_http(request.method, route_path, status_code, duration_seconds)
        request_logger.error(json.dumps({
            "event": "http_request",
            "request_id": request_id,
            "method": request.method,
            "path": route_path,
            "status": status_code,
            "duration_ms": round(duration_seconds * 1000, 2),
        }, separators=(",", ":")))
        raise
    route_path = route_template(request)
    duration_seconds = perf_counter() - started
    observe_http(request.method, route_path, status_code, duration_seconds)
    request_logger.info(json.dumps({
        "event": "http_request",
        "request_id": request_id,
        "method": request.method,
        "path": route_path,
        "status": status_code,
        "duration_ms": round(duration_seconds * 1000, 2),
    }, separators=(",", ":")))
    response.headers["X-Request-ID"] = request_id
    existing_server_timing = response.headers.get("Server-Timing")
    app_timing = f"app;dur={duration_seconds * 1000:.2f}"
    response.headers["Server-Timing"] = f"{existing_server_timing}, {app_timing}" if existing_server_timing else app_timing
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response

app.include_router(auth.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")
app.include_router(definition_sources.router, prefix="/api/v1")
app.include_router(content_access.router, prefix="/api/v1")
app.include_router(version_governance.router, prefix="/api/v1")
app.include_router(project_versions.router, prefix="/api/v1")
app.include_router(boards.router, prefix="/api/v1")
app.include_router(bpmn_io.router, prefix="/api/v1")
app.include_router(bpmn_drafts.router, prefix="/api/v1")
app.include_router(process_release_feeds.router, prefix="/api/v1")
app.include_router(timelines.router, prefix="/api/v1")
app.include_router(combined_timeline_views.router, prefix="/api/v1")
app.include_router(task_deliverables.router, prefix="/api/v1")
app.include_router(mcp_tokens.router, prefix="/api/v1")
app.include_router(agent_runs.router, prefix="/api/v1")
app.include_router(ai_chat.router, prefix="/api/v1")
app.include_router(ai_goals.router, prefix="/api/v1")
app.include_router(ai_admin.router, prefix="/api/v1")
app.include_router(analytics.router, prefix="/api/v1")
app.include_router(privacy.router, prefix="/api/v1")
app.include_router(metrics.router)
app.include_router(documents.router, prefix="/api/v1")
app.include_router(board_guides.router, prefix="/api/v1")
app.include_router(invitations.router, prefix="/api/v1")
app.include_router(organizations.router, prefix="/api/v1")
app.include_router(organization_ai_providers.router, prefix="/api/v1")
app.include_router(billing.router, prefix="/api/v1")
app.include_router(billing.legacy_router)
app.include_router(public.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
app.include_router(support.router, prefix="/api/v1")
app.include_router(database_instances.router, prefix="/api/v1")
app.include_router(dbml_versions.router, prefix="/api/v1")
app.include_router(table_contracts.router, prefix="/api/v1")
app.include_router(websockets.router, prefix="/api/v1")


@app.get("/api/v1/health")
@app.get("/api/v1/health/live")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/health/ready")
async def readiness():
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": "unavailable"})
    return {"status": "ready", "database": "available"}


app.mount("/mcp", mcp_asgi_app, name="mcp")
