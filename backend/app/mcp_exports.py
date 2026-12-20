from __future__ import annotations

import asyncio
import hashlib
import io
import json
import math
import re
import textwrap
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Literal
from uuid import UUID, uuid4

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from .canvas_semantics import canvas_node_semantics
from .edge_label_placement import (
    ENCLOSING_NODE_TYPES,
    enclosing_parent_ids,
    EstimatedLabel,
    Placement,
    estimate_label,
    overlap_area,
    place_labels,
    segment_intersects_box,
)
from .database import SessionLocal
from .models import MCPBoardExportArtifact

RENDERER_VERSION = "costruct-canvas-server/1.3.0"
SUPPORTED_FORMATS = ("png", "pdf", "svg", "vsdx", "json")
SUPPORTED_SCOPES = ("full_canvas", "current_view", "selection")
SUPPORTED_THEMES = ("light", "dark")
MAX_PREVIEW_DIMENSION = 4096
MAX_EXPORT_DIMENSION = 10_000
MAX_NODES = 5_000
MAX_EDGES = 10_000
MAX_ARTIFACT_BYTES = 50 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 20 * 1024 * 1024
INLINE_PREVIEW_BYTES = 8 * 1024 * 1024
MAX_PIXEL_AREA = 40_000_000
MAX_PDF_PAGES = 100
MIN_CAMERA_ZOOM = 0.02
ARTIFACT_TTL = timedelta(hours=1)
RENDER_LEASE_TTL = timedelta(minutes=10)

MIME_TYPES = {
    "png": "image/png",
    "pdf": "application/pdf",
    "svg": "image/svg+xml",
    "vsdx": "application/vnd.ms-visio.drawing",
    "json": "application/json",
}


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class BoardExportError(ValueError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        self.code = code
        self.details = details
        super().__init__(message)

    def payload(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.details}


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def as_dict(self) -> dict[str, float]:
        return {
            "x": round(self.x, 3), "y": round(self.y, 3),
            "width": round(self.width, 3), "height": round(self.height, 3),
        }


@dataclass(frozen=True)
class Scene:
    board: dict[str, Any]
    nodes: tuple[dict[str, Any], ...]
    edges: tuple[dict[str, Any], ...]
    bounds: Rect
    clipped_node_ids: tuple[str, ...] = ()
    endpoint_nodes: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class RenderedArtifact:
    data: bytes
    mime_type: str
    filename: str
    width: int | None = None
    height: int | None = None
    page_count: int | None = None
    warnings: tuple[str, ...] = ()

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass
class ExportRecord:
    export_id: str
    project_id: UUID
    token_id: UUID
    board_id: str
    board_revision: int
    request_sha256: str
    idempotency_key: str
    format: str
    status: Literal["queued", "rendering", "complete", "failed", "expired"] = "queued"
    progress: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc) + ARTIFACT_TTL)
    artifact: RenderedArtifact | None = None
    error: dict[str, Any] | None = None

    def metadata(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        if now >= self.expires_at and self.status != "expired":
            self.status = "expired"
            self.artifact = None
        result: dict[str, Any] = {
            "exportId": self.export_id,
            "boardId": self.board_id,
            "renderedBoardRevision": self.board_revision,
            "status": self.status,
            "progress": self.progress,
            "format": self.format,
            "rendererVersion": RENDERER_VERSION,
            "createdAt": self.created_at.isoformat(),
            "expiresAt": self.expires_at.isoformat(),
        }
        if self.error:
            result["error"] = self.error
        if self.artifact:
            artifact = self.artifact
            result.update({
                "mimeType": artifact.mime_type,
                "filename": artifact.filename,
                "byteSize": len(artifact.data),
                "sha256": artifact.sha256,
                "width": artifact.width,
                "height": artifact.height,
                "pageCount": artifact.page_count,
                "warnings": list(artifact.warnings),
                "resourceUri": f"project-canvas://exports/{self.export_id}",
            })
        return result


class BoardExportStore:
    """Durable, expiring operational storage shared by API workers.

    Export bytes never enter canonical board state or project-version snapshots.
    """

    async def reserve(
        self,
        *,
        project_id: UUID,
        token_id: UUID,
        board_id: str,
        board_revision: int,
        request_sha256: str,
        idempotency_key: str,
        format: str,
        snapshot: dict[str, Any],
        settings: dict[str, Any],
    ) -> tuple[ExportRecord, bool]:
        key = idempotency_key.strip()
        if not key or len(key) > 100:
            raise BoardExportError("invalid_idempotency_key", "idempotency_key must contain 1 to 100 characters")
        snapshot_size = len(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode())
        if snapshot_size > MAX_SNAPSHOT_BYTES:
            raise BoardExportError(
                "snapshot_too_large", "Immutable export snapshot exceeds the maximum size",
                actualBytes=snapshot_size, maximumBytes=MAX_SNAPSHOT_BYTES,
            )
        now = datetime.now(timezone.utc)
        async with SessionLocal() as session:
            await session.execute(delete(MCPBoardExportArtifact).where(
                MCPBoardExportArtifact.expires_at <= now - ARTIFACT_TTL,
            ))
            existing = await session.scalar(select(MCPBoardExportArtifact).where(
                MCPBoardExportArtifact.token_id == token_id,
                MCPBoardExportArtifact.idempotency_key == key,
            ))
            if existing:
                record = self._from_model(existing)
                if record.request_sha256 != request_sha256:
                    raise BoardExportError(
                        "idempotency_conflict",
                        "This idempotency key was already used with different export settings",
                        exportId=record.export_id,
                    )
                return record, False
            record = ExportRecord(
                export_id=str(uuid4()), project_id=project_id, token_id=token_id,
                board_id=board_id, board_revision=board_revision,
                request_sha256=request_sha256, idempotency_key=key, format=format,
            )
            session.add(MCPBoardExportArtifact(
                id=UUID(record.export_id), project_id=project_id, token_id=token_id,
                board_id=UUID(board_id), board_revision=board_revision,
                request_sha256=request_sha256, request_settings=settings, snapshot=snapshot,
                idempotency_key=key, format=format,
                status="queued", progress=0, renderer_version=RENDERER_VERSION,
                warnings=[], expires_at=record.expires_at,
            ))
            try:
                await session.commit()
                return record, True
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(select(MCPBoardExportArtifact).where(
                    MCPBoardExportArtifact.token_id == token_id,
                    MCPBoardExportArtifact.idempotency_key == key,
                ))
                if existing is None:
                    raise
                concurrent = self._from_model(existing)
                if concurrent.request_sha256 != request_sha256:
                    raise BoardExportError(
                        "idempotency_conflict",
                        "This idempotency key was concurrently used with different export settings",
                        exportId=concurrent.export_id,
                    ) from None
                return concurrent, False

    async def load_render_input(
        self, export_id: str, *, project_id: UUID, token_id: UUID,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            artifact_id = UUID(export_id)
        except (TypeError, ValueError):
            raise BoardExportError("export_not_found", "Export was not found for this project token") from None
        async with SessionLocal() as session:
            item = await session.scalar(select(MCPBoardExportArtifact).where(
                MCPBoardExportArtifact.id == artifact_id,
                MCPBoardExportArtifact.project_id == project_id,
                MCPBoardExportArtifact.token_id == token_id,
            ))
            if item is None:
                raise BoardExportError("export_not_found", "Export was not found for this project token")
            return dict(item.snapshot), dict(item.request_settings)

    async def get(self, export_id: str, *, project_id: UUID, token_id: UUID) -> ExportRecord:
        try:
            artifact_id = UUID(export_id)
        except (TypeError, ValueError):
            raise BoardExportError("export_not_found", "Export was not found for this project token") from None
        async with SessionLocal() as session:
            item = await session.scalar(select(MCPBoardExportArtifact).where(
                MCPBoardExportArtifact.id == artifact_id,
                MCPBoardExportArtifact.project_id == project_id,
                MCPBoardExportArtifact.token_id == token_id,
            ))
            if not item:
                raise BoardExportError("export_not_found", "Export was not found for this project token")
            if _aware(item.expires_at) <= datetime.now(timezone.utc) and item.status != "expired":
                item.status = "expired"
                item.progress = 100
                item.content = None
                item.byte_size = None
                await session.commit()
            elif item.status == "rendering" and _aware(item.updated_at) <= datetime.now(timezone.utc) - RENDER_LEASE_TTL:
                item.status = "queued"
                item.progress = 0
                await session.commit()
            return self._from_model(item)

    async def render(self, record: ExportRecord, snapshot: dict[str, Any], settings: dict[str, Any]) -> bool:
        async with SessionLocal() as session:
            claimed = await session.execute(
                update(MCPBoardExportArtifact)
                .where(
                    MCPBoardExportArtifact.id == UUID(record.export_id),
                    MCPBoardExportArtifact.status == "queued",
                )
                .values(status="rendering", progress=10)
            )
            await session.commit()
        if claimed.rowcount != 1:
            return False
        record.status = "rendering"
        record.progress = 10
        try:
            artifact = await asyncio.to_thread(render_export, snapshot, settings)
            if len(artifact.data) > MAX_ARTIFACT_BYTES:
                raise BoardExportError(
                    "artifact_too_large", "Rendered artifact exceeds the maximum size",
                    maximumBytes=MAX_ARTIFACT_BYTES,
                )
            record.artifact = artifact
            record.progress = 100
            record.status = "complete"
        except BoardExportError as error:
            record.error = error.payload()
            record.status = "failed"
        except Exception:  # noqa: BLE001 - callers receive bounded details; full board content is never logged
            record.error = {"code": "render_failed", "message": "The board renderer could not complete this export"}
            record.status = "failed"
        await self._update(record)
        return True

    async def _update(self, record: ExportRecord) -> None:
        async with SessionLocal() as session:
            item = await session.get(MCPBoardExportArtifact, UUID(record.export_id))
            if item is None:
                return
            item.status = record.status
            item.progress = record.progress
            item.error = record.error
            if record.artifact:
                item.mime_type = record.artifact.mime_type
                item.filename = record.artifact.filename
                item.byte_size = len(record.artifact.data)
                item.width = record.artifact.width
                item.height = record.artifact.height
                item.page_count = record.artifact.page_count
                item.sha256 = record.artifact.sha256
                item.warnings = list(record.artifact.warnings)
                item.content = record.artifact.data
            await session.commit()

    @staticmethod
    def _from_model(item: MCPBoardExportArtifact) -> ExportRecord:
        artifact = None
        if item.content is not None and item.mime_type and item.filename:
            artifact = RenderedArtifact(
                bytes(item.content), item.mime_type, item.filename,
                item.width, item.height, item.page_count, tuple(item.warnings or []),
            )
        return ExportRecord(
            export_id=str(item.id), project_id=item.project_id, token_id=item.token_id,
            board_id=str(item.board_id), board_revision=item.board_revision,
            request_sha256=item.request_sha256, idempotency_key=item.idempotency_key,
            format=item.format, status=item.status, progress=item.progress,
            created_at=_aware(item.created_at), expires_at=_aware(item.expires_at),
            artifact=artifact, error=item.error,
        )


board_export_store = BoardExportStore()


def export_capabilities(board_id: str, board_revision: int) -> dict[str, Any]:
    return {
        "boardId": board_id,
        "boardRevision": board_revision,
        "formats": list(SUPPORTED_FORMATS),
        "scopes": list(SUPPORTED_SCOPES),
        "themes": list(SUPPORTED_THEMES),
        "resolutionMultipliers": [1, 2, 3, 4, 8, 10],
        "limits": {
            "maximumPreviewDimensionPx": MAX_PREVIEW_DIMENSION,
            "maximumExportDimensionPx": MAX_EXPORT_DIMENSION,
            "maximumNodes": MAX_NODES,
            "maximumEdges": MAX_EDGES,
            "maximumArtifactBytes": MAX_ARTIFACT_BYTES,
            "maximumSnapshotBytes": MAX_SNAPSHOT_BYTES,
            "maximumInlinePreviewBytes": INLINE_PREVIEW_BYTES,
            "maximumPixelArea": MAX_PIXEL_AREA,
            "maximumPdfPages": MAX_PDF_PAGES,
        },
        "inlinePreview": True,
        "asynchronousStatus": True,
        "rendererVersion": RENDERER_VERSION,
        "documentMetadataOptions": [
            "title", "author", "header_left", "header_centre", "header_right",
            "footer_left", "footer_centre", "footer_right", "filename",
        ],
        "security": {
            "externalUrlFetches": False,
            "hiddenLayersRequireExplicitOptIn": True,
            "artifactLifetimeSeconds": int(ARTIFACT_TTL.total_seconds()),
        },
    }


def validate_revision(snapshot: dict[str, Any], expected_board_revision: int) -> int:
    revision = int(snapshot.get("board", {}).get("revision", -1))
    if revision != expected_board_revision:
        raise BoardExportError(
            "board_revision_conflict",
            "The board changed; read a fresh snapshot before rendering",
            expectedBoardRevision=expected_board_revision,
            actualBoardRevision=revision,
        )
    return revision


def normalize_settings(
    *,
    format: str = "png",
    scope: str = "full_canvas",
    selection_node_ids: list[str] | None = None,
    theme: str = "light",
    max_dimension_px: int = 2048,
    include_hidden_layers: bool = False,
    background_color: str | None = None,
    resolution: int = 2,
    transparent_background: bool = False,
    page_size: str = "a4",
    orientation: str = "landscape",
    pdf_layout: str = "fit",
    document_title: str | None = None,
    author: str | None = None,
    header_left: str | None = None,
    header_centre: str | None = None,
    header_right: str | None = None,
    footer_left: str | None = None,
    footer_centre: str | None = None,
    footer_right: str | None = None,
    filename: str | None = None,
    include_date: bool = False,
    include_time: bool = False,
    include_version: bool = False,
    date_format: str = "DD-MMM-YYYY",
    document_version: str | None = None,
) -> dict[str, Any]:
    if format not in SUPPORTED_FORMATS:
        raise BoardExportError("unsupported_format", f"format must be one of {', '.join(SUPPORTED_FORMATS)}")
    if scope not in SUPPORTED_SCOPES:
        raise BoardExportError("unsupported_scope", f"scope must be one of {', '.join(SUPPORTED_SCOPES)}")
    if theme not in SUPPORTED_THEMES:
        raise BoardExportError("unsupported_theme", "theme must be light or dark")
    if selection_node_ids is not None and (
        not isinstance(selection_node_ids, list)
        or any(not isinstance(node_id, str) for node_id in selection_node_ids)
    ):
        raise BoardExportError("invalid_selection", "selection_node_ids must be a list of node ID strings")
    if scope == "selection" and not selection_node_ids:
        raise BoardExportError("selection_required", "selection_node_ids is required for selection scope")
    if resolution not in {1, 2, 3, 4, 8, 10}:
        raise BoardExportError("invalid_resolution", "resolution must be 1, 2, 3, 4, 8, or 10")
    if not 64 <= int(max_dimension_px) <= MAX_EXPORT_DIMENSION:
        raise BoardExportError(
            "invalid_dimension", f"max_dimension_px must be between 64 and {MAX_EXPORT_DIMENSION}",
        )
    if background_color is not None and not _HEX.fullmatch(background_color):
        raise BoardExportError("invalid_background", "background_color must be a six-digit hexadecimal colour")
    if page_size not in {"a4", "a3", "letter", "full"}:
        raise BoardExportError("invalid_page_size", "page_size must be a4, a3, letter, or full")
    if orientation not in {"landscape", "portrait"}:
        raise BoardExportError("invalid_orientation", "orientation must be landscape or portrait")
    if pdf_layout not in {"fit", "tiled"}:
        raise BoardExportError("invalid_pdf_layout", "pdf_layout must be fit or tiled")
    metadata = {
        key: _bounded_text(value, 240)
        for key, value in {
            "title": document_title, "author": author,
            "headerLeft": header_left, "headerCentre": header_centre, "headerRight": header_right,
            "footerLeft": footer_left, "footerCentre": footer_centre, "footerRight": footer_right,
            "filename": filename,
        }.items()
    }
    metadata.update({"includeDate": include_date, "includeTime": include_time, "includeVersion": include_version, "dateFormat": date_format, "version": _bounded_text(document_version, 100), "createdAt": datetime.now(timezone.utc).isoformat() if include_date or include_time else ""})
    return {
        "format": format, "scope": scope,
        "selectionNodeIds": sorted(set(selection_node_ids or [])),
        "theme": theme, "maxDimensionPx": int(max_dimension_px),
        "includeHiddenLayers": False,
        "backgroundColor": background_color,
        "resolution": resolution, "transparentBackground": bool(transparent_background),
        "pdf": {"pageSize": page_size, "orientation": orientation, "layout": pdf_layout},
        "document": metadata,
    }


def canonical_request_digest(board_id: str, board_revision: int, settings: dict[str, Any]) -> str:
    payload = {"boardId": board_id, "boardRevision": board_revision, "settings": settings}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def export_requires_async(snapshot: dict[str, Any]) -> bool:
    """Keep ordinary exports immediate while moving unusually large scenes off the request path."""
    return len(snapshot.get("nodes") or []) + len(snapshot.get("edges") or []) > 750


_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def _bounded_text(value: Any, limit: int) -> str:
    return str(value or "").replace("\x00", "")[:limit]


def _number(value: Any, fallback: float) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else fallback
    except (TypeError, ValueError):
        return fallback


def _colour(value: Any, fallback: str) -> str:
    return str(value) if isinstance(value, str) and _HEX.fullmatch(value) else fallback


def _node_rect(node: dict[str, Any]) -> Rect:
    return Rect(
        _number(node.get("x"), 0), _number(node.get("y"), 0),
        max(1, _number(node.get("width"), 160)), max(1, _number(node.get("height"), 80)),
    )


def _is_labelled_header_container(node: dict[str, Any]) -> bool:
    label = node.get("label") if isinstance(node.get("label"), dict) else {}
    return (
        node.get("node_type") == "container"
        and label.get("anchor") == "header"
        and bool(str(label.get("text") or "").strip())
    )


def _container_header_height(node: dict[str, Any]) -> float:
    label = node.get("label") if isinstance(node.get("label"), dict) else {}
    return min(_node_rect(node).height, max(38, _number(label.get("fontSize"), 16) + 22))


def _hidden_layer(board: dict[str, Any], index: int) -> bool:
    layers = board.get("layers") or []
    return 0 <= index < len(layers) and isinstance(layers[index], dict) and layers[index].get("hidden") is True


def build_scene(snapshot: dict[str, Any], settings: dict[str, Any]) -> Scene:
    board = dict(snapshot.get("board") or {})
    raw_nodes = list(snapshot.get("nodes") or [])
    raw_edges = list(snapshot.get("edges") or [])
    if len(raw_nodes) > MAX_NODES or len(raw_edges) > MAX_EDGES:
        raise BoardExportError(
            "board_too_large", "Board exceeds renderer object limits",
            nodeCount=len(raw_nodes), edgeCount=len(raw_edges),
            maximumNodes=MAX_NODES, maximumEdges=MAX_EDGES,
        )
    nodes = [
        dict(node) for node in raw_nodes
        if (
            node.get("hidden") is not True
            and not _hidden_layer(board, int(_number(node.get("layer_index"), 0)))
        )
    ]
    nodes.sort(key=lambda node: (
        int(_number(node.get("layer_index"), 0)), int(_number(node.get("lift"), 0)),
        int(_number(node.get("sort_order"), 0)), str(node.get("id", "")),
    ))
    visible = {str(node.get("id")) for node in nodes}
    by_id = {str(node.get("id")): node for node in raw_nodes}
    def edge_visible(edge):
        style = edge.get("style") or {}
        endpoint_ids = [str(edge[key]) for key in ("source_node_id", "target_node_id") if edge.get(key)]
        if any(key not in visible for key in endpoint_ids):
            return False
        layer = _number(style.get("layerOverride"), float("nan"))
        if not math.isfinite(layer):
            layer = max((int(_number(by_id[key].get("layer_index"), 0)) for key in endpoint_ids), default=int(_number(style.get("layerIndex"), 0)))
        return not _hidden_layer(board, max(0, int(layer))) and not (
            style.get("hierarchyRelationship") is True and edge.get("target_node_id")
            and str(by_id.get(str(edge["target_node_id"]), {}).get("parent_node_id")) == str(edge.get("source_node_id"))
        )
    edges = [dict(edge) for edge in raw_edges if edge_visible(edge)]
    scope = settings["scope"]
    clipped: list[str] = []
    requested_bounds: Rect | None = None
    if scope == "selection":
        selected = set(settings["selectionNodeIds"])
        unknown = sorted(selected - visible)
        if unknown:
            raise BoardExportError("selection_not_found", "Selection contains unavailable node IDs", nodeIds=unknown[:20])
        nodes = [node for node in nodes if str(node.get("id")) in selected]
        selected = {str(node.get("id")) for node in nodes}
        edges = [
            edge for edge in edges
            if edge.get("source_node_id") and edge.get("target_node_id")
            and str(edge["source_node_id"]) in selected and str(edge["target_node_id"]) in selected
        ]
    elif scope == "current_view":
        camera = board.get("camera") if isinstance(board.get("camera"), dict) else {}
        zoom = max(MIN_CAMERA_ZOOM, _number(camera.get("zoom"), 1))
        viewport_width = max(320, _number(camera.get("viewportWidth"), 1600)) / zoom
        viewport_height = max(240, _number(camera.get("viewportHeight"), 1000)) / zoom
        focus_x = _number(camera.get("focusX"), 0) - _number(camera.get("panX"), 0) / zoom
        focus_y = _number(camera.get("focusY"), 0) - _number(camera.get("panY"), 0) / zoom
        requested_bounds = Rect(focus_x - viewport_width / 2, focus_y - viewport_height / 2, viewport_width, viewport_height)
        kept: list[dict[str, Any]] = []
        for node in nodes:
            rect = _node_rect(node)
            if _rects_intersect(rect, requested_bounds):
                kept.append(node)
                if not _contains(requested_bounds, rect):
                    clipped.append(str(node.get("id")))
        nodes = kept
        included = {str(node.get("id")) for node in nodes}
        edges = [edge for edge in edges if str(edge.get("source_node_id")) in included or str(edge.get("target_node_id")) in included]
    points: list[tuple[float, float]] = []
    by_id = {str(node.get("id")): node for node in nodes}
    for node in nodes:
        from .bpmn.spacing import content_bounds
        rect = Rect(*content_bounds(node)) if str(node.get("node_type", "")).startswith("bpmn") else _node_rect(node)
        points.extend(((rect.x, rect.y), (rect.right, rect.bottom)))
    for edge in edges:
        points.extend(_edge_points(edge, by_id))
    if requested_bounds:
        bounds = requested_bounds
    elif points:
        min_x = min(point[0] for point in points)
        min_y = min(point[1] for point in points)
        max_x = max(point[0] for point in points)
        max_y = max(point[1] for point in points)
        top_padding = bottom_padding = 32
        bounds = Rect(
            min_x - 32, min_y - top_padding,
            max(64, max_x - min_x + 64), max(64, max_y - min_y + top_padding + bottom_padding),
        )
    else:
        bounds = Rect(0, 0, 800, 600)
    return Scene(board, tuple(nodes), tuple(edges), bounds, tuple(clipped), tuple(raw_nodes))


def _contains(outer: Rect, inner: Rect) -> bool:
    return outer.x <= inner.x and outer.y <= inner.y and outer.right >= inner.right and outer.bottom >= inner.bottom


def _rects_intersect(left: Rect, right: Rect) -> bool:
    return left.x < right.right and left.right > right.x and left.y < right.bottom and left.bottom > right.y


def _centre(node: dict[str, Any]) -> tuple[float, float]:
    rect = _node_rect(node)
    return rect.x + rect.width / 2, rect.y + rect.height / 2


def _boundary_point(node: dict[str, Any], guide: tuple[float, float], endpoint: dict[str, Any]) -> tuple[float, float]:
    rect = _node_rect(node)
    port = str(endpoint.get("port") or "")
    offset = _number(endpoint.get("offset"), .5)
    if offset not in {.25, .5, .75}:
        offset = .5
    if port == "top":
        return rect.x + rect.width * offset, rect.y
    if port == "right":
        return rect.right, rect.y + rect.height * offset
    if port == "bottom":
        return rect.x + rect.width * offset, rect.bottom
    if port == "left":
        return rect.x, rect.y + rect.height * offset
    cx, cy = _centre(node)
    dx, dy = guide[0] - cx, guide[1] - cy
    if not dx and not dy:
        return cx, cy
    scale = min(
        rect.width / 2 / abs(dx) if dx else math.inf,
        rect.height / 2 / abs(dy) if dy else math.inf,
    )
    return cx + dx * scale, cy + dy * scale


def _edge_points(edge: dict[str, Any], nodes: dict[str, dict[str, Any]]) -> list[tuple[float, float]]:
    waypoints = [
        (_number(point.get("x"), 0), _number(point.get("y"), 0))
        for point in edge.get("waypoints") or [] if isinstance(point, dict)
    ]
    source_node = nodes.get(str(edge.get("source_node_id")))
    target_node = nodes.get(str(edge.get("target_node_id")))
    source_fallback = (
        _number((edge.get("source") or {}).get("x"), 0),
        _number((edge.get("source") or {}).get("y"), 0),
    )
    target_fallback = (
        _number((edge.get("target") or {}).get("x"), 0),
        _number((edge.get("target") or {}).get("y"), 0),
    )
    source_guide = waypoints[0] if waypoints else (_centre(target_node) if target_node else target_fallback)
    target_guide = waypoints[-1] if waypoints else (_centre(source_node) if source_node else source_fallback)
    source = _boundary_point(source_node, source_guide, edge.get("source") or {}) if source_node else source_fallback
    target = _boundary_point(target_node, target_guide, edge.get("target") or {}) if target_node else target_fallback
    return [source, *waypoints, target]


def _label_obstacle_boxes(nodes: Any) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Shapes a connector label must avoid; pools, lanes and other containers are left out."""
    from .bpmn.spacing import content_bounds

    parents = enclosing_parent_ids(nodes)
    boxes: list[tuple[str, tuple[float, float, float, float]]] = []
    for node in nodes:
        node_id, node_type = str(node.get("id")), str(node.get("node_type") or "")
        if node_id in parents or node_type in ENCLOSING_NODE_TYPES:
            continue
        if node_type.startswith("bpmn"):
            x, y, width, height = content_bounds(node)
        else:
            rect = _node_rect(node)
            x, y, width, height = rect.x, rect.y, rect.width, rect.height
        boxes.append((node_id, (x, y, x + width, y + height)))
    return boxes


def _edge_label_layouts(
    nodes: Any,
    edges: Any,
    edge_points: dict[str, list[tuple[float, float]]],
    *,
    allow_chip: bool = False,
) -> dict[str, tuple[Placement, EstimatedLabel]]:
    """Place connector labels with the same rules as the live canvas.

    Previews and exports show full text, so they keep ``allow_chip`` off; the
    layout check turns it on to mirror the canvas.
    """
    estimates: dict[str, EstimatedLabel] = {}
    items = []
    for edge in edges:
        edge_id = str(edge.get("id"))
        label = _bounded_text(edge.get("label"), 500).strip()
        points = edge_points.get(edge_id) or []
        if label and len(points) >= 2:
            estimates[edge_id] = estimate_label(label)
            items.append((edge_id, points, estimates[edge_id].sizes))
    if not items:
        return {}
    shapes = [box for _, box in _label_obstacle_boxes(nodes)]
    placements = place_labels(items, shapes, edge_points, allow_chip=allow_chip)
    return {edge_id: (placement, estimates[edge_id]) for edge_id, placement in placements.items()}


def _palette(settings: dict[str, Any]) -> dict[str, str]:
    if settings["theme"] == "dark":
        return {"background": "#0c0b0a", "surface": "#191a1d", "border": "#7c8797", "text": "#f1ece0", "edge": "#a8b3c2"}
    return {"background": "#ffffff", "surface": "#e8eef5", "border": "#64748b", "text": "#172033", "edge": "#334155"}


def _edge_stroke(style: dict[str, Any], settings: dict[str, Any], fallback: str) -> str:
    theme_key = "strokeDarkTheme" if settings["theme"] == "dark" else "strokeLightTheme"
    return _colour(style.get(theme_key), _colour(style.get("stroke"), fallback))


_LEGACY_AUTO_TEXT_COLOURS = {
    "#0f172a", "#15130e", "#d1fae5", "#dce8f5", "#e2e8f0", "#e9e3d6",
    "#eef4fb", "#f8fafc",
}


def _effective_node_text_colour(
    style: dict[str, Any],
    fill: str,
    settings: dict[str, Any],
) -> str:
    configured = str(style.get("textColor") or "").lower()
    explicit = style.get("textColorExplicit") is True or (
        configured.startswith("#") and configured not in _LEGACY_AUTO_TEXT_COLOURS
    )
    if explicit and configured.startswith("#"):
        return _colour(configured, _palette(settings)["text"])
    theme_text = _palette(settings)["text"]
    if _contrast_ratio(fill, theme_text) >= 4.5:
        return theme_text
    dark, light = "#252a32", "#eef4fb"
    return dark if _contrast_ratio(fill, dark) >= _contrast_ratio(fill, light) else light


def _node_label(node: dict[str, Any]) -> str:
    label = node.get("label") if isinstance(node.get("label"), dict) else {}
    payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
    return _bounded_text(label.get("text") or payload.get("title") or "", 2000)


def _presentation_status(node: dict[str, Any]) -> dict[str, Any] | None:
    payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
    status = payload.get("presentationStatus")
    if not isinstance(status, dict):
        return None
    label = _bounded_text(status.get("label"), 40).strip()
    if not label:
        return None
    return {
        "label": label,
        "fill": _colour(status.get("fill"), "#52606d"),
        "stroke": _colour(status.get("stroke"), "#ffffff"),
        "text": _colour(status.get("textColor"), "#ffffff"),
        "fontSize": max(14, min(24, _number(status.get("fontSize"), 14))),
        "placement": status.get("placement") if status.get("placement") in {"top-left", "top-right", "bottom-left", "bottom-right"} else "bottom-left",
    }


def _scene_with_presentation_status_text(scene: Scene) -> Scene:
    nodes: list[dict[str, Any]] = []
    for source in scene.nodes:
        status = _presentation_status(source)
        if not status:
            nodes.append(source)
            continue
        label = source.get("label") if isinstance(source.get("label"), dict) else {}
        text = _node_label(source)
        status_line = f"Status: {status['label']}"
        nodes.append({
            **source,
            "label": {**label, "text": f"{text}\n{status_line}" if text else status_line},
        })
    return Scene(
        board=scene.board,
        nodes=tuple(nodes),
        edges=scene.edges,
        bounds=scene.bounds,
        clipped_node_ids=scene.clipped_node_ids,
        endpoint_nodes=scene.endpoint_nodes,
    )


def expand_document_text(value: Any, scene: Scene, settings: dict[str, Any]) -> str:
    document = settings.get("document") or {}
    created = document.get("createdAt")
    now = datetime.fromisoformat(created) if created else datetime.now(timezone.utc)
    date = now.strftime("%Y-%m-%d" if document.get("dateFormat") == "YYYY-MM-DD" else "%d-%b-%Y")
    replacements = {"board": scene.board.get("name", ""), "author": document.get("author", ""), "version": document.get("version") or f"V{scene.board.get('revision', 0)}", "date": date, "time": now.strftime("%H:%M")}
    text = _bounded_text(value, 240)
    for key, replacement in replacements.items():
        text = text.replace("{" + key + "}", str(replacement))
    return text


def document_detail_line(scene: Scene, settings: dict[str, Any]) -> str:
    document = settings.get("document") or {}
    parts = [document.get("author", "")]
    parts.extend("{" + token + "}" for token, flag in [("date", "includeDate"), ("time", "includeTime"), ("version", "includeVersion")] if document.get(flag))
    return expand_document_text(" | ".join(part for part in parts if part), scene, settings)


def _document_slots(scene: Scene, settings: dict[str, Any]) -> list[tuple[str, float, float, str]]:
    # Artwork contains only visible scene objects; old document settings are readable.
    return []


def _wrapped_lines(label: str, width: float, font_size: float) -> list[str]:
    if not label:
        return []
    chars = max(1, int((width - 12) / max(3, font_size * .56)))
    lines: list[str] = []
    for paragraph in label.splitlines() or [label]:
        lines.extend(textwrap.wrap(paragraph, width=chars, break_long_words=True, replace_whitespace=False) or [""])
    return lines


def _bounded_wrapped_lines(label: str, width: float, height: float, font_size: float, *, max_lines: int = 3) -> tuple[list[str], bool]:
    lines = _wrapped_lines(label, width, font_size)
    capacity = max(1, min(max_lines, int(max(font_size * 1.2, height) / (font_size * 1.2))))
    if len(lines) <= capacity:
        return lines, False
    visible = lines[:capacity]
    chars = max(1, int((width - 12) / max(3, font_size * .56)))
    visible[-1] = visible[-1][:max(0, chars - 1)].rstrip() + "…"
    return visible, True


def render_svg(scene: Scene, settings: dict[str, Any]) -> bytes:
    if any(str(node.get("node_type", "")).startswith("bpmn") for node in scene.nodes):
        from .bpmn.export_drawing import render_svg as render_bpmn_svg
        return render_bpmn_svg(scene, settings)
    palette = _palette(settings)
    bounds = scene.bounds
    background = "none" if settings["transparentBackground"] else _colour(settings.get("backgroundColor"), palette["background"])
    by_id = {str(node.get("id")): node for node in scene.nodes}
    edge_parts: list[str] = []
    marker_needed = False
    edge_points = {str(edge.get("id")): _edge_points(edge, by_id) for edge in scene.edges}
    label_layouts = _edge_label_layouts(scene.nodes, scene.edges, edge_points)
    for edge in scene.edges:
        style = edge.get("style") if isinstance(edge.get("style"), dict) else {}
        points = " ".join(f"{x:.3f},{y:.3f}" for x, y in _edge_points(edge, by_id))
        marker = ' marker-end="url(#arrow)"' if edge.get("directed") else ""
        line_style = style.get("lineStyle")
        dash = (
            ' stroke-dasharray="7 5"'
            if line_style == "dashed"
            else ' stroke-dasharray="1 5" stroke-linecap="round"'
            if line_style == "dotted"
            else ""
        )
        marker_needed = marker_needed or bool(marker)
        edge_parts.append(
            f'<polyline data-edge-id="{escape(str(edge.get("id", "")))}" points="{points}" fill="none" '
            f'stroke="{_edge_stroke(style, settings, palette["edge"])}" stroke-width="{max(1, _number(style.get("strokeWidth"), 2)):.3f}"{dash}{marker}/>'
        )
        layout = label_layouts.get(str(edge.get("id")))
        if layout:
            placement, estimate = layout
            lines = estimate.lines[placement.variant]
            first_y = placement.y - (len(lines) - 1) * estimate.line_height / 2
            spans = "".join(
                f'<tspan x="{placement.x:.3f}" y="{first_y + index * estimate.line_height:.3f}">{escape(line)}</tspan>'
                for index, line in enumerate(lines)
            )
            edge_parts.append(
                f'<text data-edge-label-id="{escape(str(edge.get("id", "")))}" '
                f'text-anchor="middle" dominant-baseline="middle" fill="{palette["text"]}" font-family="Arial,sans-serif" font-size="11">{spans}</text>'
            )
    container_parts: list[str] = []
    node_parts: list[str] = []
    for node in scene.nodes:
        rect = _node_rect(node)
        style = node.get("style") if isinstance(node.get("style"), dict) else {}
        node_type = str(node.get("node_type") or "rect")
        fill = _colour(style.get("fill"), palette["background"] if node_type == "text" else palette["surface"])
        stroke = _colour(style.get("stroke"), palette["border"])
        fill_opacity = min(1, max(0, _number(style.get("fillOpacity"), 0 if node_type == "text" else 1)))
        stroke_opacity = min(1, max(0, _number(style.get("strokeOpacity"), 1)))
        if node_type in {"circle", "bpmnBoundaryEvent", "bpmnEvent", "bpmnIntermediateCatchEvent"}:
            shape = (
                f'<ellipse cx="{rect.x + rect.width / 2:.3f}" cy="{rect.y + rect.height / 2:.3f}" '
                f'rx="{rect.width / 2:.3f}" ry="{rect.height / 2:.3f}" fill="{fill}" fill-opacity="{fill_opacity:.3f}" '
                f'stroke="{stroke}" stroke-opacity="{stroke_opacity:.3f}"/>'
            )
        else:
            radius = min(12, rect.width / 2, rect.height / 2)
            shape = (
                f'<rect x="{rect.x:.3f}" y="{rect.y:.3f}" width="{rect.width:.3f}" height="{rect.height:.3f}" '
                f'rx="{radius:.3f}" fill="{fill}" fill-opacity="{fill_opacity:.3f}" stroke="{stroke}" stroke-opacity="{stroke_opacity:.3f}"/>'
            )
        label_data = node.get("label") if isinstance(node.get("label"), dict) else {}
        font_size = max(6, min(72, _number(label_data.get("fontSize"), 14)))
        header_container = _is_labelled_header_container(node)
        header_height = _container_header_height(node) if header_container else 0
        label_width = rect.width - 24 if header_container else rect.width
        full_label = _node_label(node)
        status = _presentation_status(node)
        status_inset = max(22, status["fontSize"] + 14) + 16 if status else 0
        top_inset = status_inset if status and status["placement"].startswith("top") else 0
        bottom_inset = status_inset if status and status["placement"].startswith("bottom") else 0
        if node_type == "rect" and not header_container:
            lines, truncated = _bounded_wrapped_lines(
                full_label,
                max(font_size, label_width - 18),
                max(font_size * 1.2, rect.height - top_inset - bottom_inset - 18),
                font_size,
                max_lines=1 if label_data.get("wrapText") is False else 3,
            )
        else:
            lines, truncated = _wrapped_lines(full_label, label_width, font_size), False
        line_height = font_size * 1.2
        first_y = (
            rect.y + header_height / 2 - (len(lines) - 1) * line_height / 2
            if header_container
            else rect.y + top_inset + max(font_size, 14)
            if label_data.get("verticalAlign") == "top"
            else rect.y + top_inset + (rect.height - top_inset - bottom_inset) / 2 - (len(lines) - 1) * line_height / 2
        )
        text_x = rect.x + 12 if header_container else rect.x + rect.width / 2
        text_anchor = "start" if header_container else "middle"
        text = "".join(
            f'<tspan x="{text_x:.3f}" y="{first_y + index * line_height:.3f}">{escape(line)}</tspan>'
            for index, line in enumerate(lines)
        )
        header_fill = _colour(style.get("headerFill"), stroke)
        header_svg = (
            f'<rect x="{rect.x + 1:.3f}" y="{rect.y + 1:.3f}" width="{max(0, rect.width - 2):.3f}" '
            f'height="{header_height:.3f}" rx="{max(0, min(11, rect.width / 2, header_height / 2)):.3f}" '
            f'fill="{header_fill}" fill-opacity="0.980"/>'
            if header_container else ""
        )
        text_surface = header_fill if header_container else fill
        label_svg = (
            f'<text text-anchor="{text_anchor}" dominant-baseline="middle" fill="{_effective_node_text_colour(style, text_surface, settings)}" '
            f'font-family="Arial,sans-serif" font-size="{font_size:.3f}" font-weight="{"700" if header_container else "400"}">{text}</text>' if text else ""
        )
        status_svg = ""
        if status:
            badge_font_size = status["fontSize"]
            badge_height = max(22, badge_font_size + 14)
            payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
            has_links = isinstance(payload.get("contentLinks"), list) and bool(payload["contentLinks"])
            available_width = max(24, rect.width - (86 if has_links else 16))
            badge_label = status["label"]
            chars = max(1, int((available_width - 18) / max(3, badge_font_size * .56)))
            if len(badge_label) > chars:
                badge_label = badge_label[:max(0, chars - 1)].rstrip() + "…"
            badge_width = min(available_width, max(48, len(badge_label) * badge_font_size * .56 + 18))
            right_inset = 86 if status["placement"] == "bottom-right" and has_links else 8
            badge_x = rect.right - badge_width - right_inset if status["placement"].endswith("right") else rect.x + 8
            badge_y = rect.y + 8 if status["placement"].startswith("top") else rect.bottom - badge_height - 8
            status_svg = (
                f'<rect x="{badge_x:.3f}" y="{badge_y:.3f}" width="{badge_width:.3f}" height="{badge_height:.3f}" '
                f'rx="7" fill="{status["fill"]}" stroke="{status["stroke"]}" stroke-width="1.2"/>'
                f'<text x="{badge_x + badge_width / 2:.3f}" y="{badge_y + badge_height / 2:.3f}" text-anchor="middle" '
                f'dominant-baseline="middle" fill="{status["text"]}" font-family="Arial,sans-serif" font-size="{badge_font_size:.3f}" '
                f'font-weight="700"><title>{escape(status["label"])}</title>{escape(badge_label)}</text>'
            )
        rendered_node = (
            f'<g data-node-id="{escape(str(node.get("id", "")))}" data-node-type="{escape(node_type)}">'
            f'{f"<title>{escape(full_label)}</title>" if truncated else ""}{shape}{header_svg}{label_svg}{status_svg}</g>'
        )
        (container_parts if node_type == "container" else node_parts).append(rendered_node)
    metadata = settings.get("document") or {}
    title = escape(metadata.get("title") or scene.board.get("name") or "Costruct board")
    document_svg = "".join(
        f'<text x="{x:.3f}" y="{y:.3f}" text-anchor="{anchor}" fill="{palette["text"]}" '
        f'font-family="Arial,sans-serif" font-size="10">{escape(value)}</text>'
        for value, x, y, anchor in _document_slots(scene, settings)
    )
    display_scale = min(1.0, settings["maxDimensionPx"] / max(bounds.width, bounds.height))
    defs = (
        f'<marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">'
        f'<path d="M0,0 L8,4 L0,8 z" fill="{palette["edge"]}"/></marker>' if marker_needed else ""
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{bounds.x:.3f} {bounds.y:.3f} {bounds.width:.3f} {bounds.height:.3f}" '
        f'width="{math.ceil(bounds.width * display_scale)}" height="{math.ceil(bounds.height * display_scale)}"><title>{title}</title>'
        f'<metadata>{escape(json.dumps({"rendererVersion": RENDERER_VERSION, "boardRevision": scene.board.get("revision")}, sort_keys=True))}</metadata>'
        f'<defs>{defs}</defs><rect x="{bounds.x:.3f}" y="{bounds.y:.3f}" width="{bounds.width:.3f}" height="{bounds.height:.3f}" fill="{background}"/>'
        f'{"".join(container_parts)}{"".join(edge_parts)}{"".join(node_parts)}{document_svg}</svg>'
    ).encode()


def _render_png(scene: Scene, settings: dict[str, Any]) -> RenderedArtifact:
    if any(str(node.get("node_type", "")).startswith("bpmn") for node in scene.nodes):
        from .bpmn.export_drawing import render_png as render_bpmn_png
        return render_bpmn_png(scene, settings)
    bounds = scene.bounds
    maximum = min(MAX_EXPORT_DIMENSION, settings["maxDimensionPx"])
    requested_scale = float(settings.get("resolution", 1))
    scale = min(requested_scale, maximum / max(bounds.width, bounds.height))
    scale = min(scale, math.sqrt(MAX_PIXEL_AREA / max(1, bounds.width * bounds.height)))
    scale = max(1e-9, scale)
    width = max(1, round(bounds.width * scale))
    height = max(1, round(bounds.height * scale))
    palette = _palette(settings)
    background = _colour(settings.get("backgroundColor"), palette["background"])
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0) if settings["transparentBackground"] else background)
    draw = ImageDraw.Draw(image)

    def font(size: float) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
        try:
            return ImageFont.truetype("DejaVuSans.ttf", max(6, round(size)))
        except OSError:
            return ImageFont.load_default()

    metadata_font = font(max(8, 10 * scale))

    def point(value: tuple[float, float]) -> tuple[float, float]:
        return (value[0] - bounds.x) * scale, (value[1] - bounds.y) * scale

    by_id = {str(node.get("id")): node for node in scene.nodes}

    def draw_node(node: dict[str, Any]) -> None:
        rect = _node_rect(node)
        style = node.get("style") if isinstance(node.get("style"), dict) else {}
        box = [*point((rect.x, rect.y)), *point((rect.right, rect.bottom))]
        fill = _colour(style.get("fill"), palette["background"] if node.get("node_type") == "text" else palette["surface"])
        stroke = _colour(style.get("stroke"), palette["border"])
        node_type = str(node.get("node_type") or "rect")
        if node_type in {"circle", "bpmnBoundaryEvent", "bpmnEvent", "bpmnIntermediateCatchEvent"}:
            draw.ellipse(box, fill=fill, outline=stroke, width=max(1, round(scale)))
        else:
            draw.rounded_rectangle(box, radius=max(1, round(min(10, rect.width / 2, rect.height / 2) * scale)), fill=fill, outline=stroke, width=max(1, round(scale)))
        header_container = _is_labelled_header_container(node)
        header_fill = _colour(style.get("headerFill"), stroke)
        header_height = _container_header_height(node) if header_container else 0
        if header_container:
            header_box = [
                *point((rect.x + 1, rect.y + 1)),
                *point((rect.right - 1, rect.y + header_height)),
            ]
            draw.rounded_rectangle(
                header_box,
                radius=max(1, round(min(9, rect.width / 2, header_height / 2) * scale)),
                fill=header_fill,
            )
        label = _node_label(node)
        label_data = node.get("label") if isinstance(node.get("label"), dict) else {}
        if label:
            font_size = max(6, _number(label_data.get("fontSize"), 14))
            status = _presentation_status(node)
            status_inset = max(22, status["fontSize"] + 14) + 16 if status else 0
            top_inset = status_inset if status and status["placement"].startswith("top") else 0
            bottom_inset = status_inset if status and status["placement"].startswith("bottom") else 0
            if node_type == "rect" and not header_container:
                lines, _ = _bounded_wrapped_lines(
                    label,
                    max(font_size, rect.width - 18),
                    max(font_size * 1.2, rect.height - top_inset - bottom_inset - 18),
                    font_size,
                    max_lines=1 if label_data.get("wrapText") is False else 3,
                )
            else:
                lines = _wrapped_lines(label, rect.width - 24 if header_container else rect.width, font_size)
            text = "\n".join(lines)
            node_font = font(font_size * scale)
            align = "left" if header_container else "center"
            text_box = draw.multiline_textbbox((0, 0), text, font=node_font, align=align, spacing=max(1, round(2 * scale)))
            text_width, text_height = text_box[2] - text_box[0], text_box[3] - text_box[1]
            if header_container:
                left, centre_y = point((rect.x + 12, rect.y + header_height / 2))
                text_position = (left, centre_y - text_height / 2)
            elif label_data.get("verticalAlign") == "top":
                cx, top = point((rect.x + rect.width / 2, rect.y + top_inset + 10))
                text_position = (cx - text_width / 2, top)
            else:
                cx, cy = point((rect.x + rect.width / 2, rect.y + top_inset + (rect.height - top_inset - bottom_inset) / 2))
                text_position = (cx - text_width / 2, cy - text_height / 2)
            draw.multiline_text(
                text_position,
                text,
                font=node_font,
                fill=_effective_node_text_colour(style, header_fill if header_container else fill, settings),
                align=align,
                spacing=max(1, round(2 * scale)),
            )
        status = _presentation_status(node)
        if status:
            badge_font_size = status["fontSize"]
            badge_height = max(22, badge_font_size + 14)
            payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
            has_links = isinstance(payload.get("contentLinks"), list) and bool(payload["contentLinks"])
            available_width = max(24, rect.width - (86 if has_links else 16))
            badge_label = status["label"]
            chars = max(1, int((available_width - 18) / max(3, badge_font_size * .56)))
            if len(badge_label) > chars:
                badge_label = badge_label[:max(0, chars - 1)].rstrip() + "…"
            badge_width = min(available_width, max(48, len(badge_label) * badge_font_size * .56 + 18))
            right_inset = 86 if status["placement"] == "bottom-right" and has_links else 8
            badge_x = rect.right - badge_width - right_inset if status["placement"].endswith("right") else rect.x + 8
            badge_y = rect.y + 8 if status["placement"].startswith("top") else rect.bottom - badge_height - 8
            badge_box = [
                *point((badge_x, badge_y)),
                *point((badge_x + badge_width, badge_y + badge_height)),
            ]
            draw.rounded_rectangle(
                badge_box,
                radius=max(1, round(7 * scale)),
                fill=status["fill"],
                outline=status["stroke"],
                width=max(1, round(1.2 * scale)),
            )
            status_font = font(badge_font_size * scale)
            text_box = draw.textbbox((0, 0), badge_label, font=status_font)
            text_width, text_height = text_box[2] - text_box[0], text_box[3] - text_box[1]
            centre_x, centre_y = point((badge_x + badge_width / 2, badge_y + badge_height / 2))
            draw.text(
                (centre_x - text_width / 2, centre_y - text_height / 2),
                badge_label,
                font=status_font,
                fill=status["text"],
            )

    def draw_edge_line(
        points: list[tuple[float, float]],
        *,
        colour: str,
        width: int,
        line_style: Any,
    ) -> None:
        if line_style not in {"dashed", "dotted"}:
            draw.line(points, fill=colour, width=width, joint="curve")
            return
        dash_length = max(1.0, (1 if line_style == "dotted" else 7) * scale)
        gap_length = max(1.0, 5 * scale)
        for start, finish in zip(points, points[1:], strict=False):
            dx, dy = finish[0] - start[0], finish[1] - start[1]
            length = math.hypot(dx, dy)
            if length <= 0:
                continue
            cursor = 0.0
            while cursor < length:
                end = min(length, cursor + dash_length)
                segment = (
                    (start[0] + dx * cursor / length, start[1] + dy * cursor / length),
                    (start[0] + dx * end / length, start[1] + dy * end / length),
                )
                if line_style == "dotted":
                    radius = max(1, width / 2)
                    cx, cy = segment[0]
                    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=colour)
                else:
                    draw.line(segment, fill=colour, width=width)
                cursor += dash_length + gap_length

    for node in scene.nodes:
        if node.get("node_type") == "container":
            draw_node(node)
    edge_points = {str(edge.get("id")): _edge_points(edge, by_id) for edge in scene.edges}
    label_layouts = _edge_label_layouts(scene.nodes, scene.edges, edge_points)
    for edge in scene.edges:
        style = edge.get("style") if isinstance(edge.get("style"), dict) else {}
        points = [point(value) for value in _edge_points(edge, by_id)]
        if len(points) >= 2:
            stroke = _edge_stroke(style, settings, palette["edge"])
            draw_edge_line(
                points,
                colour=stroke,
                width=max(1, round(_number(style.get("strokeWidth"), 2) * scale)),
                line_style=style.get("lineStyle"),
            )
            if edge.get("directed"):
                _draw_arrow(draw, points[-2], points[-1], stroke, scale)
            layout = label_layouts.get(str(edge.get("id")))
            if layout:
                placement, estimate = layout
                edge_font = font(max(7, 11 * scale))
                lines = estimate.lines[placement.variant]
                line_height = estimate.line_height * scale
                centre_x, centre_y = point((placement.x, placement.y))
                widths = [draw.textbbox((0, 0), line, font=edge_font)[2] for line in lines]
                block_height = line_height * len(lines)
                draw.rounded_rectangle(
                    [centre_x - max(widths) / 2 - 3, centre_y - block_height / 2 - 2, centre_x + max(widths) / 2 + 3, centre_y + block_height / 2 + 2],
                    radius=2, fill=background,
                )
                for index, (line, line_width) in enumerate(zip(lines, widths)):
                    draw.text(
                        (centre_x - line_width / 2, centre_y - block_height / 2 + index * line_height),
                        line, font=edge_font, fill=palette["text"],
                    )
    for node in scene.nodes:
        if node.get("node_type") != "container":
            draw_node(node)
    for value, x, y, anchor in _document_slots(scene, settings):
        px, py = point((x, y))
        text_box = draw.textbbox((0, 0), value, font=metadata_font)
        text_width = text_box[2] - text_box[0]
        if anchor == "middle":
            px -= text_width / 2
        elif anchor == "end":
            px -= text_width
        draw.text((px, py - max(8, 10 * scale)), value, font=metadata_font, fill=palette["text"])
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=False, compress_level=9)
    warnings: list[str] = []
    if scale < requested_scale:
        warnings.append(f"scaled_to_maximum_dimension:{maximum}")
    if scene.clipped_node_ids:
        warnings.append(f"current_view_clipped_nodes:{len(scene.clipped_node_ids)}")
    return RenderedArtifact(output.getvalue(), MIME_TYPES["png"], "board.png", width, height, warnings=tuple(warnings))


def _draw_arrow(draw: ImageDraw.ImageDraw, start: tuple[float, float], end: tuple[float, float], colour: str, scale: float) -> None:
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    size = max(5, 7 * scale)
    left = (end[0] - size * math.cos(angle - .5), end[1] - size * math.sin(angle - .5))
    right = (end[0] - size * math.cos(angle + .5), end[1] - size * math.sin(angle + .5))
    draw.polygon([end, left, right], fill=colour)


def _render_pdf(scene: Scene, settings: dict[str, Any]) -> RenderedArtifact:
    from .bpmn.export_drawing import render_pdf
    return render_pdf(_scene_with_presentation_status_text(scene), settings)


def _render_vsdx(scene: Scene, settings: dict[str, Any]) -> RenderedArtifact:
    from .visio_export import write_visio_drawing
    from .visio_scene import prepare_visio_drawing
    status_scene = _scene_with_presentation_status_text(scene)
    return RenderedArtifact(write_visio_drawing(prepare_visio_drawing(status_scene, settings)), MIME_TYPES["vsdx"], "board.vsdx")


def render_export(snapshot: dict[str, Any], settings: dict[str, Any]) -> RenderedArtifact:
    scene = build_scene(snapshot, settings)
    format = settings["format"]
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", settings.get("document", {}).get("filename") or scene.board.get("name") or "board").strip("-.") or "board"
    if format == "png":
        artifact = _render_png(scene, settings)
    elif format == "svg":
        if any(str(node.get("node_type", "")).startswith("bpmn") for node in scene.nodes):
            from .bpmn.export_drawing import drawing_bounds, render_svg as render_bpmn_svg
            rendered_bounds = drawing_bounds(scene)
            artifact = RenderedArtifact(render_bpmn_svg(scene, settings), MIME_TYPES["svg"], "board.svg", math.ceil(rendered_bounds.width), math.ceil(rendered_bounds.height))
        else:
            artifact = RenderedArtifact(render_svg(scene, settings), MIME_TYPES["svg"], "board.svg", math.ceil(scene.bounds.width), math.ceil(scene.bounds.height))
    elif format == "pdf":
        artifact = _render_pdf(scene, settings)
    elif format == "vsdx":
        artifact = _render_vsdx(scene, settings)
    else:
        payload = {
            "format": "costruct.canvas-export.v1",
            "rendererVersion": RENDERER_VERSION,
            "boardRevision": scene.board.get("revision"),
            "settings": settings,
            "board": scene.board,
            "nodes": list(scene.nodes),
            "edges": list(scene.edges),
            "modelObjects": snapshot.get("modelObjects") or [],
        }
        artifact = RenderedArtifact(json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False).encode(), MIME_TYPES["json"], "board.json")
    if len(artifact.data) > MAX_ARTIFACT_BYTES:
        raise BoardExportError(
            "artifact_too_large", "Rendered artifact exceeds the maximum size",
            actualBytes=len(artifact.data), maximumBytes=MAX_ARTIFACT_BYTES,
        )
    return RenderedArtifact(
        artifact.data, artifact.mime_type, f"{safe_name}.{format}",
        artifact.width, artifact.height, artifact.page_count, artifact.warnings,
    )


def render_preview(snapshot: dict[str, Any], settings: dict[str, Any]) -> RenderedArtifact:
    preview = dict(settings)
    preview["format"] = "png"
    preview["resolution"] = 1
    preview["maxDimensionPx"] = min(MAX_PREVIEW_DIMENSION, preview["maxDimensionPx"])
    result = _render_png(build_scene(snapshot, preview), preview)
    if len(result.data) > INLINE_PREVIEW_BYTES:
        raise BoardExportError("preview_too_large", "Preview exceeds the inline MCP image limit", maximumBytes=INLINE_PREVIEW_BYTES)
    return result


def inspect_layout(snapshot: dict[str, Any], settings: dict[str, Any], severity_threshold: str = "info") -> dict[str, Any]:
    if severity_threshold not in {"info", "warning", "error"}:
        raise BoardExportError("invalid_severity", "severity_threshold must be info, warning, or error")
    scene = build_scene(snapshot, settings)
    findings: list[dict[str, Any]] = []
    by_id = {str(node.get("id")): node for node in scene.nodes}

    def add(severity: str, code: str, explanation: str, suggestion: str, *, nodes: list[str] | None = None, edges: list[str] | None = None, rect: Rect | None = None) -> None:
        findings.append({
            "severity": severity, "findingCode": code,
            "nodeIds": nodes or [], "edgeIds": edges or [],
            "boundingRect": (rect or scene.bounds).as_dict(),
            "explanation": explanation, "suggestedRemediation": suggestion,
        })

    # Invisible broken connectors still need a diagnostic, even though they
    # cannot be rendered as visible canvas artwork.
    all_ids = {str(node.get("id")) for node in snapshot.get("nodes", [])}
    for edge in snapshot.get("edges", []):
        if any(edge.get(key) and str(edge[key]) not in all_ids for key in ("source_node_id", "target_node_id")):
            add("error", "orphaned_connector", "A connector refers to a missing canvas object.", "Reconnect or remove this connector.", edges=[str(edge.get("id"))])
    from .bpmn.spacing import spacing_findings
    for finding in spacing_findings(scene.nodes):
        add("warning", finding["code"], "BPMN content overlaps reserved header space.", "Use Auto layout or Repair header spacing.", nodes=[finding["container_id"], finding["node_id"]], rect=_node_rect(by_id[finding["node_id"]]))

    semantics_by_id = {
        str(node.get("id")): canvas_node_semantics(node)
        for node in scene.nodes
    }
    placements_by_object: dict[str, list[str]] = {}
    for node in scene.nodes:
        node_id = str(node.get("id"))
        semantics = semantics_by_id[node_id]
        payload = node.get("payload") if isinstance(node.get("payload"), dict) else {}
        rect = _node_rect(node)
        if semantics == "invalid_hybrid":
            add(
                "error", "canvas_node_masquerading_as_item",
                "This canvas node carries contradictory visual and model-object semantics.",
                "Explicitly convert it to a reusable placement or remove its model-object link.",
                nodes=[node_id], rect=rect,
            )
            if node.get("model_object_id") and (
                payload.get("canvasStockItem") is True or payload.get("canvasAnnotation") is True
            ):
                add(
                    "error", "model_object_id_on_canvas_annotation",
                    "A canvas annotation must not carry model_object_id.",
                    "Clear model_object_id to retain decoration, or promote the node explicitly.",
                    nodes=[node_id], rect=rect,
                )
            add(
                "error", "context_menu_semantics_mismatch",
                "The node's edit affordance cannot agree with its contradictory stored semantics.",
                "Choose one semantic classification before clean export.",
                nodes=[node_id], rect=rect,
            )
        elif semantics == "model_object_placement":
            model_object_id = str(node.get("model_object_id") or "")
            placements_by_object.setdefault(model_object_id, []).append(node_id)
            if node.get("node_type") == "icon" and payload.get("modelObjectReference") is not True:
                add(
                    "error", "context_menu_semantics_mismatch",
                    "A reusable icon placement is missing its item-editing semantic marker.",
                    "Repair the placement so its context menu shows Edit item.",
                    nodes=[node_id], rect=rect,
                )
    for placement_ids in placements_by_object.values():
        if len(placement_ids) > 1:
            add(
                "info", "duplicate_model_object_placement",
                "One model object has multiple placements on this board.",
                "Keep the placements if intentional; the canvas shows a same-object indicator.",
                nodes=placement_ids,
            )
    for edge in scene.edges:
        source_id = str(edge.get("source_node_id") or "")
        target_id = str(edge.get("target_node_id") or "")
        endpoint_semantics = {semantics_by_id.get(source_id), semantics_by_id.get(target_id)}
        style = edge.get("style") if isinstance(edge.get("style"), dict) else {}
        semantic_edge = style.get("semanticRelationship") is True
        if semantic_edge and endpoint_semantics != {"model_object_placement"}:
            add(
                "error", "semantic_relationship_uses_canvas_endpoint",
                "A semantic relationship terminates on canvas-only or invalid content.",
                "Reconnect it between two real model-object placements, or keep it as a visual connector.",
                nodes=[value for value in (source_id, target_id) if value],
                edges=[str(edge.get("id"))],
            )

    for node in scene.nodes:
        node_id = str(node.get("id"))
        rect = _node_rect(node)
        label_data = node.get("label") if isinstance(node.get("label"), dict) else {}
        style = node.get("style") if isinstance(node.get("style"), dict) else {}
        label = _node_label(node)
        font_size = max(1, _number(label_data.get("fontSize"), 14))
        from .bpmn.spacing import EXTERNAL_LABEL_TYPES
        label_width, label_height = rect.width, rect.height
        if node.get("node_type") in EXTERNAL_LABEL_TYPES:
            label_width, label_height = 180, float("inf")
        elif node.get("node_type") == "bpmnLane":
            label_width, label_height = rect.height, 74
        lines = _wrapped_lines(label, label_width, font_size)
        needed_height = len(lines) * font_size * 1.2 + 12
        longest_width = max((len(line) * font_size * .56 + 12 for line in lines), default=0)
        if label and (needed_height > label_height or longest_width > label_width + 1):
            add("error", "text_overflow", "Text does not fit inside the node at its configured font size.", "Increase the node size, shorten the label, or reduce the font size.", nodes=[node_id], rect=rect)
            add("error", "cropped_text_or_shape", "The exported node is likely to crop some of its text.", "Resize the node so all label lines fit within its bounds.", nodes=[node_id], rect=rect)
        fill = _colour(style.get("fill"), _palette(settings)["surface"])
        foreground = _effective_node_text_colour(style, fill, settings)
        if label and _contrast_ratio(fill, foreground) < 4.5:
            add("warning", "low_text_contrast", "Text contrast is below the WCAG 4.5:1 normal-text threshold.", "Choose a more contrasting text or fill colour.", nodes=[node_id], rect=rect)
        if label and font_size < 10:
            add("warning", "minimum_readable_font_size", "The configured font is smaller than 10 px at normal export scale.", "Use a font size of at least 10 px.", nodes=[node_id], rect=rect)
        decorative = isinstance(node.get("payload"), dict) and node["payload"].get("decorative") is True
        if not label and not decorative and node.get("node_type") not in {"image", "line", "freehand"}:
            add("info", "missing_or_ambiguous_label", "This model or canvas shape has no readable label.", "Add a concise label or mark the shape as decorative.", nodes=[node_id], rect=rect)
        if not _contains(scene.bounds, rect):
            add("error", "object_outside_export_bounds", "Part of this object lies outside the requested export bounds.", "Move it inside the view or use full_canvas scope.", nodes=[node_id], rect=rect)
    for node_id in scene.clipped_node_ids:
        add("error", "cropped_text_or_shape", "The current-view export clips this object.", "Pan or zoom to include the object, or export the full canvas.", nodes=[node_id], rect=_node_rect(by_id[node_id]))

    nodes = list(scene.nodes)
    container_types = {"container", "frame", "bpmnContainer", "bpmnPool", "bpmnLane", "lane", "group"}
    def ancestor(ancestor_id: str, child: dict[str, Any]) -> bool:
        seen: set[str] = set()
        parent_id = str(child.get("parent_node_id"))
        while parent_id in by_id and parent_id not in seen:
            if parent_id == ancestor_id:
                return True
            seen.add(parent_id)
            parent_id = str(by_id[parent_id].get("parent_node_id"))
        return False
    for index, left in enumerate(nodes):
        left_id, left_rect = str(left.get("id")), _node_rect(left)
        for right in nodes[index + 1:]:
            right_id, right_rect = str(right.get("id")), _node_rect(right)
            left_decorative = isinstance(left.get("payload"), dict) and left["payload"].get("decorative") is True
            right_decorative = isinstance(right.get("payload"), dict) and right["payload"].get("decorative") is True
            # A BPMN Group is drawn around its tasks; overlap is intended.
            if left_decorative or right_decorative or "bpmnGroup" in {left.get("node_type"), right.get("node_type")}:
                continue
            if not _rects_intersect(left_rect, right_rect):
                continue
            related = ancestor(left_id, right) or ancestor(right_id, left)
            if related:
                direct = str(right.get("parent_node_id")) == left_id or str(left.get("parent_node_id")) == right_id
                if direct:
                    parent, child = (left, right) if str(right.get("parent_node_id")) == left_id else (right, left)
                    if str(parent.get("node_type")) in container_types:
                        heading = Rect(_node_rect(parent).x, _node_rect(parent).y, _node_rect(parent).width, 32)
                        if _rects_intersect(heading, _node_rect(child)):
                            add("warning", "container_heading_collision", "A child object overlaps its container heading.", "Move the child below the heading area.", nodes=[str(parent.get("id")), str(child.get("id"))], rect=heading)
                continue
            overlap = Rect(max(left_rect.x, right_rect.x), max(left_rect.y, right_rect.y), min(left_rect.right, right_rect.right) - max(left_rect.x, right_rect.x), min(left_rect.bottom, right_rect.bottom) - max(left_rect.y, right_rect.y))
            if overlap.width > 2 and overlap.height > 2:
                add("warning", "node_to_node_overlap", "Two peer nodes overlap in the rendered board.", "Separate the nodes or place one inside a deliberate container.", nodes=[left_id, right_id], rect=overlap)

    segments: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    inspected_points: dict[str, list[tuple[float, float]]] = {}
    for edge in scene.edges:
        edge_id = str(edge.get("id"))
        source_id, target_id = str(edge.get("source_node_id") or ""), str(edge.get("target_node_id") or "")
        if source_id not in by_id or target_id not in by_id:
            add("error", "orphaned_connector", "This connector does not have two visible, accessible endpoints.", "Reconnect or remove the orphaned connector.", edges=[edge_id])
        points = _edge_points(edge, by_id)
        inspected_points[edge_id] = points
        segments.extend((edge_id, points[i], points[i + 1]) for i in range(len(points) - 1))
    # Labels are checked where the canvas actually draws them, after it has
    # looked for clear space, rather than at a fixed midpoint.
    label_obstacles = _label_obstacle_boxes(scene.nodes)
    for edge_id, (placement, _) in _edge_label_layouts(scene.nodes, scene.edges, inspected_points, allow_chip=True).items():
        left, top, right, bottom = placement.box
        label_rect = Rect(left, top, right - left, bottom - top)
        if placement.variant == "chip":
            add("info", "connector_label_collapsed", "A connector label has no clear space, so the canvas shows it shortened until someone points at it.", "Give the connector a longer straight run or move nearby objects apart.", edges=[edge_id], rect=label_rect)
            continue
        colliding = [node_id for node_id, box in label_obstacles if overlap_area(placement.box, box) > 0]
        crossed = sorted({other_id for other_id, start, end in segments if other_id != edge_id and segment_intersects_box(start, end, placement.box)})
        if colliding:
            add("warning", "connector_label_overlap", "A connector label overlaps a node.", "Move the nearby objects apart or reroute the connector.", nodes=colliding, edges=[edge_id, *crossed], rect=label_rect)
        elif crossed:
            add("info", "connector_label_crosses_connector", "A connector label sits across another connector line because no clear space is nearby.", "Give the connector a longer straight run if the crossing makes the diagram hard to follow.", edges=[edge_id, *crossed], rect=label_rect)
    crossings: dict[tuple[str, str], tuple[float, float]] = {}
    for index, (left_id, left_start, left_end) in enumerate(segments):
        for right_id, right_start, right_end in segments[index + 1:]:
            if left_id == right_id:
                continue
            intersection = _segment_intersection(left_start, left_end, right_start, right_end)
            if intersection:
                crossings.setdefault(tuple(sorted((left_id, right_id))), intersection)
    for edge_ids, point in crossings.items():
        add("warning", "excessive_connector_crossings", "Connectors cross and reduce diagram legibility.", "Reroute one connector or reposition its endpoints.", edges=list(edge_ids), rect=Rect(point[0] - 3, point[1] - 3, 6, 6))
    for edge_id, start, end in segments:
        edge = next(item for item in scene.edges if str(item.get("id")) == edge_id)
        endpoint_ids = {str(edge.get("source_node_id")), str(edge.get("target_node_id"))}
        endpoint_nodes = [by_id[node_id] for node_id in endpoint_ids if node_id in by_id]
        hidden_by = [
            str(node.get("id"))
            for node in scene.nodes
            if str(node.get("id")) not in endpoint_ids
            and node.get("node_type") != "bpmnGroup"
            and not any(ancestor(str(node.get("id")), endpoint) for endpoint in endpoint_nodes)
            and _segment_rect_intersection(start, end, _node_rect(node))
        ]
        if hidden_by:
            add("warning", "connector_hidden_behind_object", "A connector passes behind another object.", "Add waypoints or move the obstructing object.", nodes=hidden_by, edges=[edge_id])
    if scene.bounds.width / max(1, scene.bounds.height) > 8 or scene.bounds.height / max(1, scene.bounds.width) > 8:
        add("warning", "unreasonable_aspect_ratio", "The export has an extreme aspect ratio.", "Rearrange distant objects or export a smaller scope.")
    occupied = sum(_node_rect(node).width * _node_rect(node).height for node in scene.nodes)
    if scene.nodes and occupied / max(1, scene.bounds.width * scene.bounds.height) < .015:
        add("info", "excessive_empty_space", "Objects occupy less than 1.5% of the export bounds.", "Move distant objects closer or use selection scope.")
    model_count = sum(1 for value in semantics_by_id.values() if value == "model_object_placement")
    decorative_count = len(scene.nodes) - model_count
    ranks = {"info": 0, "warning": 1, "error": 2}
    filtered = [finding for finding in findings if ranks[finding["severity"]] >= ranks[severity_threshold]]
    return {
        "boardId": str(scene.board.get("id")),
        "renderedBoardRevision": int(scene.board.get("revision", 0)),
        "rendererVersion": RENDERER_VERSION,
        "scope": settings["scope"], "theme": settings["theme"],
        "counts": {
            "nodes": len(scene.nodes), "edges": len(scene.edges),
            "modelObjectPlacements": model_count, "decorativeNodes": decorative_count,
            "findings": len(filtered),
        },
        "findings": filtered,
    }


def _rgb(value: str) -> tuple[float, float, float]:
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5))  # type: ignore[return-value]


def _contrast_ratio(left: str, right: str) -> float:
    def luminance(colour: str) -> float:
        channels = [channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4 for channel in _rgb(colour)]
        return channels[0] * .2126 + channels[1] * .7152 + channels[2] * .0722
    a, b = sorted((luminance(left), luminance(right)), reverse=True)
    return (a + .05) / (b + .05)


def _segment_intersection(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> tuple[float, float] | None:
    denominator = (a[0] - b[0]) * (c[1] - d[1]) - (a[1] - b[1]) * (c[0] - d[0])
    if abs(denominator) < 1e-9:
        return None
    t = ((a[0] - c[0]) * (c[1] - d[1]) - (a[1] - c[1]) * (c[0] - d[0])) / denominator
    u = -((a[0] - b[0]) * (a[1] - c[1]) - (a[1] - b[1]) * (a[0] - c[0])) / denominator
    if 1e-6 < t < 1 - 1e-6 and 1e-6 < u < 1 - 1e-6:
        return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
    return None


def _segment_rect_intersection(start: tuple[float, float], end: tuple[float, float], rect: Rect) -> bool:
    if rect.x < start[0] < rect.right and rect.y < start[1] < rect.bottom:
        return True
    if rect.x < end[0] < rect.right and rect.y < end[1] < rect.bottom:
        return True
    corners = ((rect.x, rect.y), (rect.right, rect.y), (rect.right, rect.bottom), (rect.x, rect.bottom))
    return any(_segment_intersection(start, end, corners[index], corners[(index + 1) % 4]) for index in range(4))
