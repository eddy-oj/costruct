from __future__ import annotations

import base64
import hashlib
import json
import socket
from datetime import datetime, timezone
from ipaddress import ip_address, ip_network
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .database_connections import decrypt_config
from .database_connections import DatabaseConnectionError
from .config import settings
from .models import (
    Board,
    CanvasNode,
    DefinitionIdentity,
    DefinitionPlacementBinding,
    DefinitionRevision,
    DefinitionSource,
    DefinitionSyncRun,
    ModelObject,
    User,
)


class DefinitionSyncError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value)).hexdigest()


def _decode_public_key(value: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(value + "==")
    except ValueError as error:
        raise DefinitionSyncError("invalid_trusted_key", "The trusted public key is invalid.") from error
    if len(key) != 32:
        raise DefinitionSyncError("invalid_trusted_key", "The trusted public key must contain 32 bytes.")
    return key


def validate_trusted_public_key(value: str) -> str:
    """Validate and normalize a source Ed25519 public key."""
    normalized = value.strip().rstrip("=")
    _decode_public_key(normalized)
    return normalized


def validate_source_endpoint(endpoint_url: str, *, production: bool) -> str:
    parsed = urlparse(endpoint_url.strip())
    if parsed.scheme not in ({"https"} if production else {"http", "https"}):
        raise DefinitionSyncError("invalid_source_url", "Choose an HTTPS definition source.")
    if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise DefinitionSyncError("invalid_source_url", "The definition source URL is invalid.")
    if production:
        try:
            addresses = {
                ip_address(result[4][0].split("%", 1)[0])
                for result in socket.getaddrinfo(
                    parsed.hostname,
                    parsed.port or 443,
                    type=socket.SOCK_STREAM,
                )
            }
            allowed_networks = tuple(
                ip_network(value.strip(), strict=False)
                for value in settings.definition_source_allowed_cidrs.split(",")
                if value.strip()
            )
        except (OSError, ValueError) as error:
            raise DefinitionSyncError(
                "invalid_source_url",
                "The definition source host or CIDR allowlist is invalid.",
            ) from error
        if not addresses or any(
            not address.is_global
            and not any(address in network for network in allowed_networks)
            for address in addresses
        ):
            raise DefinitionSyncError(
                "source_address_blocked",
                "The definition source resolves to an address that is not permitted.",
            )
    return endpoint_url.strip()


def _verify_feed(payload: dict[str, Any], source: DefinitionSource) -> None:
    if payload.get("schema_version") != 1:
        raise DefinitionSyncError("unsupported_schema", "The definition source schema is not supported.")
    coverage = payload.get("coverage")
    items = payload.get("items")
    signature = payload.get("signature")
    if not isinstance(coverage, dict) or coverage.get("complete") is not True or not isinstance(items, list):
        raise DefinitionSyncError("incomplete_snapshot", "The source did not provide a complete definition snapshot.")
    if not isinstance(signature, dict) or signature.get("key_id") != source.trusted_key_id:
        raise DefinitionSyncError("untrusted_signature", "The definition snapshot signing key is not trusted.")
    unsigned = {
        "schema_version": 1,
        "source_instance": payload.get("source_instance"),
        "snapshot_sequence": payload.get("snapshot_sequence"),
        "previous_snapshot_digest": payload.get("previous_snapshot_digest"),
        "coverage": coverage,
        "items": items,
    }
    if not isinstance(payload.get("snapshot_sequence"), int) or payload["snapshot_sequence"] < 1:
        raise DefinitionSyncError("invalid_snapshot_sequence", "The definition snapshot sequence is invalid.")
    digest = _digest(unsigned)
    if payload.get("snapshot_digest") != digest or payload.get("snapshot_revision") != digest.removeprefix("sha256:"):
        raise DefinitionSyncError("snapshot_digest_mismatch", "The definition snapshot fingerprint does not match its content.")
    try:
        signature_bytes = base64.urlsafe_b64decode(str(signature.get("value") or "") + "==")
        Ed25519PublicKey.from_public_bytes(_decode_public_key(source.trusted_public_key)).verify(
            signature_bytes,
            digest.encode("ascii"),
        )
    except (ValueError, InvalidSignature) as error:
        raise DefinitionSyncError("invalid_signature", "The definition snapshot signature could not be verified.") from error


def _source_metadata(identity: DefinitionIdentity, revision: DefinitionRevision) -> dict[str, Any]:
    lifecycle = identity.source_lifecycle
    available = identity.verification_state == "verified" and lifecycle not in {
        "withdrawn", "superseded", "unrecognised"
    } and not identity.tombstone and identity.successor_identity_id is None
    return {
        "source_id": str(identity.source_id),
        "identity_id": str(identity.id),
        "definition_kind": identity.definition_kind,
        "semantic_key": identity.semantic_key,
        "current_revision_id": str(revision.id),
        "source_revision_id": revision.source_revision_id,
        "source_release_id": revision.source_release_id,
        "source_version": revision.source_version,
        "semantic_digest": revision.semantic_digest,
        "digest_contract_version": revision.digest_contract_version,
        "verification_state": identity.verification_state,
        "source_lifecycle": lifecycle,
        "tombstone": identity.tombstone,
        "available_for_new_placement": available,
        "successor_identity_id": str(identity.successor_identity_id) if identity.successor_identity_id else None,
        "payload": revision.payload,
    }


def _definition_local_caption(node: CanvasNode, canonical_name: str) -> str | None:
    payload = node.payload or {}
    if "definitionLocalCaption" in payload:
        explicit = str(payload.get("definitionLocalCaption") or "").strip()
        return explicit or None
    caption = str((node.label or {}).get("text") or "").strip()
    return caption if caption and caption != canonical_name else None


async def _pin_current_placements(
    session: AsyncSession,
    identity: DefinitionIdentity,
    revision: DefinitionRevision,
) -> int:
    nodes = list(await session.scalars(select(CanvasNode).where(
        or_(
            CanvasNode.model_object_id == identity.model_object_id,
            CanvasNode.source_model_object_id == identity.model_object_id,
        ),
        CanvasNode.deleted_at.is_(None),
    )))
    existing = {
        row.canvas_node_id: row
        for row in await session.scalars(select(DefinitionPlacementBinding).where(
            DefinitionPlacementBinding.canvas_node_id.in_([node.id for node in nodes])
        ))
    } if nodes else {}
    created = 0
    for node in nodes:
        if node.id in existing:
            continue
        explicit_revision_id = (node.payload or {}).get("definitionRevisionId") or (node.payload or {}).get("definition_revision_id")
        pinned = revision
        if explicit_revision_id:
            try:
                candidate = await session.get(DefinitionRevision, UUID(str(explicit_revision_id)))
            except ValueError:
                candidate = None
            if candidate is not None and candidate.identity_id == identity.id:
                pinned = candidate
        caption = _definition_local_caption(node, identity.canonical_name)
        session.add(DefinitionPlacementBinding(
            project_id=identity.project_id,
            canvas_node_id=node.id,
            identity_id=identity.id,
            revision_id=pinned.id,
            semantic_digest=pinned.semantic_digest,
            digest_contract_version=pinned.digest_contract_version,
            canonical_name_at_pin=pinned.canonical_name,
            local_caption=caption,
        ))
        created += 1
    return created


async def pin_definition_placement(
    session: AsyncSession,
    *,
    project_id: UUID,
    node: CanvasNode,
    reject_unavailable: bool = True,
) -> bool:
    """Validate and pin one source-backed placement in the same transaction."""
    model_object_id = node.model_object_id or node.source_model_object_id
    if model_object_id is None:
        return False
    identity = await session.scalar(select(DefinitionIdentity).where(
        DefinitionIdentity.project_id == project_id,
        DefinitionIdentity.model_object_id == model_object_id,
    ))
    binding = await session.scalar(select(DefinitionPlacementBinding).where(
        DefinitionPlacementBinding.canvas_node_id == node.id,
    ))
    if identity is None:
        if binding is not None:
            await session.delete(binding)
        return False
    new_reference = binding is None or binding.identity_id != identity.id
    if reject_unavailable and new_reference and (
        identity.verification_state != "verified"
        or identity.tombstone
        or identity.source_lifecycle in {"withdrawn", "superseded", "unrecognised"}
        or identity.successor_identity_id is not None
    ):
        raise DefinitionSyncError(
            "definition_unavailable_for_placement",
            "This source definition is not available for a new placement.",
        )
    explicit = (node.payload or {}).get("definitionRevisionId") or (node.payload or {}).get("definition_revision_id")
    try:
        explicit_id = UUID(str(explicit)) if explicit else None
    except ValueError as error:
        raise DefinitionSyncError(
            "definition_revision_unavailable",
            "The selected definition revision is invalid.",
        ) from error
    revision_id = explicit_id or identity.current_revision_id
    revision = await session.get(DefinitionRevision, revision_id) if revision_id else None
    if revision is None or revision.identity_id != identity.id:
        raise DefinitionSyncError(
            "definition_revision_unavailable",
            "The selected definition revision is unavailable.",
        )
    caption = _definition_local_caption(node, identity.canonical_name)
    values = {
        "project_id": project_id,
        "identity_id": identity.id,
        "revision_id": revision.id,
        "semantic_digest": revision.semantic_digest,
        "digest_contract_version": revision.digest_contract_version,
        "canonical_name_at_pin": revision.canonical_name,
        "local_caption": caption,
    }
    if binding is None:
        session.add(DefinitionPlacementBinding(canvas_node_id=node.id, **values))
    else:
        for key, value in values.items():
            setattr(binding, key, value)
    return True


async def promote_definition_snapshot(
    session: AsyncSession,
    *,
    source: DefinitionSource,
    payload: dict[str, Any],
    user: User,
) -> DefinitionSyncRun:
    _verify_feed(payload, source)
    snapshot_digest = str(payload["snapshot_digest"])
    snapshot_sequence = int(payload["snapshot_sequence"])
    source_instance = str(payload.get("source_instance") or "")
    if source.source_instance and source.source_instance != source_instance:
        raise DefinitionSyncError(
            "source_instance_mismatch",
            "The signed snapshot belongs to a different source instance.",
        )
    now = datetime.now(timezone.utc)
    if source.last_snapshot_sequence:
        if snapshot_sequence <= source.last_snapshot_sequence and snapshot_digest != source.last_snapshot_digest:
            raise DefinitionSyncError(
                "snapshot_replay",
                "An older or divergent definition snapshot cannot replace the current projection.",
            )
        if snapshot_sequence == source.last_snapshot_sequence + 1 and (
            payload.get("previous_snapshot_digest") != source.last_snapshot_digest
        ):
            raise DefinitionSyncError(
                "snapshot_chain_mismatch",
                "The definition snapshot does not continue the verified chain.",
            )
    # A complete, signed head is also a valid checkpoint. This allows a new
    # project or a client that missed intermediate publications to catch up.
    # Once accepted, its sequence becomes the local rollback boundary.
    # Reconcile even an unchanged signed head. A failed sync invalidates the
    # projected identities, not just the source, and recovery must restore only
    # definitions actually covered by the newly verified response.
    same_snapshot = source.last_snapshot_digest == snapshot_digest
    previously_promoted = await session.scalar(select(DefinitionSyncRun.id).where(
        DefinitionSyncRun.source_id == source.id,
        DefinitionSyncRun.snapshot_digest == snapshot_digest,
        DefinitionSyncRun.status.in_(["succeeded", "not_modified"]),
    ).limit(1))
    if previously_promoted is not None and not same_snapshot:
        raise DefinitionSyncError(
            "snapshot_replay",
            "A previously replaced definition snapshot cannot be promoted again.",
        )

    coverage_scope_fields = (
        "source_boundary", "definition_kinds", "catalogue_keys",
        "role_release_keys", "audience", "complete",
    )
    previous_scope = {key: (source.last_coverage or {}).get(key) for key in coverage_scope_fields}
    current_scope = {key: payload["coverage"].get(key) for key in coverage_scope_fields}
    comparable_coverage = bool(source.last_coverage) and previous_scope == current_scope
    identities = list(await session.scalars(select(DefinitionIdentity).where(
        DefinitionIdentity.project_id == source.project_id,
        DefinitionIdentity.source_id == source.id,
    )))
    identities_by_key = {(row.definition_kind, row.semantic_key): row for row in identities}
    seen: set[UUID] = set()
    renamed = revisions_created = identities_created = placement_pins = 0
    successor_keys: dict[UUID, tuple[str, str]] = {}

    for raw_item in payload["items"]:
        if not isinstance(raw_item, dict):
            raise DefinitionSyncError("invalid_item", "A definition item is malformed.")
        kind = str(raw_item.get("definition_kind") or "")
        semantic_key = str(raw_item.get("semantic_key") or "")
        revisions = raw_item.get("revisions")
        if kind not in {
            "catalogue_item",
            "business_role",
            "application_role",
            "process_role_permission_manifest",
        } or not semantic_key or not isinstance(revisions, list) or not revisions:
            raise DefinitionSyncError("invalid_item", "A definition item is incomplete.")
        current = revisions[-1]
        if not isinstance(current, dict):
            raise DefinitionSyncError("invalid_revision", "A definition revision is malformed.")
        identity = identities_by_key.get((kind, semantic_key))
        canonical_name = str(raw_item.get("display_name") or current.get("display_name") or "").strip()
        if not canonical_name:
            raise DefinitionSyncError("invalid_item_name", "A definition item has no canonical name.")
        if identity is None:
            model_object = ModelObject(
                project_id=source.project_id,
                object_type="role" if kind.endswith("role") else "item",
                name=canonical_name,
                metadata_values={},
            )
            session.add(model_object)
            await session.flush()
            identity = DefinitionIdentity(
                project_id=source.project_id,
                source_id=source.id,
                model_object_id=model_object.id,
                definition_kind=kind,
                semantic_key=semantic_key,
                canonical_name=canonical_name,
                verification_state="verified",
                source_lifecycle=str(current.get("lifecycle") or "unrecognised"),
                tombstone=bool(raw_item.get("tombstone")),
                last_seen_snapshot_digest=snapshot_digest,
            )
            session.add(identity)
            await session.flush()
            identities_by_key[(kind, semantic_key)] = identity
            identities_created += 1
        model_object = await session.get(ModelObject, identity.model_object_id)
        if model_object is None:
            raise DefinitionSyncError("projection_missing", "A projected Model Explorer item is unavailable.")
        previous_name = model_object.name
        identity.verification_state = "verified"
        identity.source_lifecycle = str(current.get("lifecycle") or "unrecognised")
        identity.tombstone = bool(raw_item.get("tombstone"))
        identity.last_seen_snapshot_digest = snapshot_digest
        identity.canonical_name = canonical_name
        if previous_name != canonical_name:
            model_object.name = canonical_name
            renamed_nodes = list(await session.scalars(select(CanvasNode).where(
                or_(
                    CanvasNode.model_object_id == model_object.id,
                    CanvasNode.source_model_object_id == model_object.id,
                ),
                CanvasNode.deleted_at.is_(None),
            )))
            changed_boards: set[UUID] = set()
            for node in renamed_nodes:
                # A BPMN lane label is part of the exact semantic document. Its
                # current source name is presented from the projection instead
                # of rewriting a released or draft BPMN graph during sync.
                if node.node_type == "bpmnLane":
                    continue
                if (node.label or {}).get("text") == previous_name:
                    node.label = {**(node.label or {}), "text": canonical_name}
                    node.revision += 1
                    changed_boards.add(node.board_id)
                    renamed += 1
            if changed_boards:
                boards = list(await session.scalars(select(Board).where(Board.id.in_(changed_boards))))
                for board in boards:
                    board.revision += 1
        current_revision: DefinitionRevision | None = None
        for raw_revision in revisions:
            semantic_digest = str(raw_revision.get("semantic_digest") or "")
            source_revision_id = str(raw_revision.get("source_revision_id") or "")
            current_revision = await session.scalar(select(DefinitionRevision).where(
                DefinitionRevision.identity_id == identity.id,
                DefinitionRevision.source_revision_id == source_revision_id,
                DefinitionRevision.semantic_digest == semantic_digest,
            ))
            if current_revision is None:
                current_revision = DefinitionRevision(
                    identity_id=identity.id,
                    source_revision_id=source_revision_id,
                    source_release_id=str(raw_revision.get("source_release_id") or ""),
                    source_version=str(raw_revision.get("source_version") or ""),
                    lifecycle=str(raw_revision.get("lifecycle") or "unrecognised"),
                    authoritative=bool(raw_revision.get("authoritative")),
                    semantic_digest=semantic_digest,
                    digest_contract_version=int(raw_revision.get("digest_contract_version") or 1),
                    canonical_name=str(raw_revision.get("display_name") or canonical_name),
                    description=str(raw_revision.get("description") or ""),
                    payload=raw_revision.get("payload") if isinstance(raw_revision.get("payload"), dict) else {},
                    snapshot_digest=snapshot_digest,
                )
                session.add(current_revision)
                await session.flush()
                revisions_created += 1
        assert current_revision is not None
        identity.current_revision_id = current_revision.id
        metadata = dict(model_object.metadata_values or {})
        metadata["definition_projection"] = _source_metadata(identity, current_revision)
        model_object.metadata_values = metadata
        placement_pins += await _pin_current_placements(session, identity, current_revision)
        seen.add(identity.id)
        successor = raw_item.get("successor_semantic_key")
        if successor:
            successor_keys[identity.id] = (kind, str(successor))
        else:
            identity.successor_identity_id = None

    for identity in identities_by_key.values():
        if identity.id in seen:
            continue
        identity.verification_state = "source_missing" if comparable_coverage else "cannot_verify"
        model_object = await session.get(ModelObject, identity.model_object_id)
        current_revision = await session.get(DefinitionRevision, identity.current_revision_id) if identity.current_revision_id else None
        if model_object is not None and current_revision is not None:
            metadata = dict(model_object.metadata_values or {})
            metadata["definition_projection"] = _source_metadata(identity, current_revision)
            model_object.metadata_values = metadata

    for identity_id, successor_key in successor_keys.items():
        identity = await session.get(DefinitionIdentity, identity_id)
        successor = identities_by_key.get(successor_key)
        if successor is None or successor.id not in seen:
            raise DefinitionSyncError(
                "successor_missing",
                "A declared successor must exist in the same verified snapshot.",
            )
        if identity is not None:
            identity.successor_identity_id = successor.id
            model_object = await session.get(ModelObject, identity.model_object_id)
            current_revision = await session.get(DefinitionRevision, identity.current_revision_id) if identity.current_revision_id else None
            if model_object is not None and current_revision is not None:
                metadata = dict(model_object.metadata_values or {})
                metadata["definition_projection"] = _source_metadata(identity, current_revision)
                model_object.metadata_values = metadata

    source.source_instance = source_instance
    source.last_attempted_at = now
    source.last_succeeded_at = now
    source.last_snapshot_digest = snapshot_digest
    source.last_snapshot_sequence = snapshot_sequence
    source.last_coverage = payload["coverage"]
    source.verification_state = "verified"
    source.last_error = ""
    receipt = DefinitionSyncRun(
        project_id=source.project_id,
        source_id=source.id,
        requested_by_id=user.id,
        status="not_modified" if same_snapshot else "succeeded",
        snapshot_digest=snapshot_digest,
        coverage=payload["coverage"],
        counts={
            "items": len(payload["items"]),
            "identities_created": identities_created,
            "revisions_created": revisions_created,
            "renamed_placements": renamed,
            "placement_pins_created": placement_pins,
        },
        completed_at=now,
    )
    session.add(receipt)
    return receipt


async def record_failed_sync(
    session: AsyncSession,
    *,
    source: DefinitionSource,
    user: User,
    error: DefinitionSyncError,
) -> DefinitionSyncRun:
    """Retain the projection and record that its current source cannot be verified."""
    now = datetime.now(timezone.utc)
    source.last_attempted_at = now
    source.verification_state = "cannot_verify"
    source.last_error = str(error)
    identities = list(await session.scalars(select(DefinitionIdentity).where(
        DefinitionIdentity.project_id == source.project_id,
        DefinitionIdentity.source_id == source.id,
    )))
    for identity in identities:
        identity.verification_state = "cannot_verify"
        model_object = await session.get(ModelObject, identity.model_object_id)
        revision = await session.get(DefinitionRevision, identity.current_revision_id) if identity.current_revision_id else None
        if model_object is not None and revision is not None:
            metadata = dict(model_object.metadata_values or {})
            metadata["definition_projection"] = _source_metadata(identity, revision)
            model_object.metadata_values = metadata
    receipt = DefinitionSyncRun(
        project_id=source.project_id,
        source_id=source.id,
        requested_by_id=user.id,
        status="failed",
        snapshot_digest=source.last_snapshot_digest,
        coverage=source.last_coverage or {},
        counts={"retained_identities": len(identities)},
        error_code=error.code,
        error_message=str(error),
        completed_at=now,
    )
    session.add(receipt)
    return receipt


async def fetch_definition_snapshot(
    source: DefinitionSource, *, revalidate: bool = False,
) -> tuple[dict[str, Any] | None, bool]:
    validate_source_endpoint(source.endpoint_url, production=settings.environment == "production")
    try:
        config = decrypt_config(source.encrypted_config)
    except DatabaseConnectionError as error:
        raise DefinitionSyncError("source_credentials_unavailable", "The saved source credentials could not be read.") from error
    headers = {"Accept": "application/json"}
    token = str(config.get("bearer_token") or "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if source.last_snapshot_digest and not revalidate and source.verification_state == "verified":
        headers["If-None-Match"] = f'"{source.last_snapshot_digest}"'
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            async with client.stream("GET", source.endpoint_url, headers=headers) as streamed:
                if streamed.status_code == 304:
                    if "If-None-Match" not in headers:
                        raise DefinitionSyncError(
                            "snapshot_revalidation_required",
                            "Recovery requires a complete signed definition snapshot.",
                        )
                    return None, True
                if streamed.status_code in {401, 403}:
                    raise DefinitionSyncError(
                        "source_authentication_failed",
                        "The definition source rejected its credentials.",
                    )
                if streamed.status_code != 200:
                    raise DefinitionSyncError(
                        "source_unavailable",
                        f"The definition source returned HTTP {streamed.status_code}.",
                    )
                declared = streamed.headers.get("content-length")
                maximum_bytes = 25_000_000
                if declared:
                    try:
                        declared_size = int(declared)
                    except ValueError as error:
                        raise DefinitionSyncError(
                            "invalid_snapshot",
                            "The definition source returned an invalid content length.",
                        ) from error
                    if declared_size < 0 or declared_size > maximum_bytes:
                        raise DefinitionSyncError(
                            "snapshot_too_large",
                            "The definition source response exceeded the permitted size.",
                        )
                chunks: list[bytes] = []
                size = 0
                async for chunk in streamed.aiter_bytes():
                    size += len(chunk)
                    if size > maximum_bytes:
                        raise DefinitionSyncError(
                            "snapshot_too_large",
                            "The definition source response exceeded the permitted size.",
                        )
                    chunks.append(chunk)
                response = httpx.Response(
                    streamed.status_code,
                    content=b"".join(chunks),
                    headers=[
                        (name, value)
                        for name, value in streamed.headers.multi_items()
                        if name.casefold() not in {
                            "content-encoding",
                            "content-length",
                            "transfer-encoding",
                        }
                    ],
                )
    except httpx.HTTPError as error:
        raise DefinitionSyncError("source_unavailable", "The definition source could not be reached.") from error
    try:
        payload = response.json()
    except ValueError as error:
        raise DefinitionSyncError("invalid_snapshot", "The definition source returned invalid JSON.") from error
    if not isinstance(payload, dict):
        raise DefinitionSyncError("invalid_snapshot", "The definition source response is not an object.")
    return payload, False
