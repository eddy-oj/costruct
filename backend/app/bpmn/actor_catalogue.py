"""Resolve actor role selections against their exact project catalogue."""
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import select
from ..models import DefinitionRevision,DefinitionIdentity,DefinitionSource
from ..definition_platform import PLATFORM_DEFINITION_KIND


async def resolve_actor_catalogue_operations(session, project_id, operations, *, user_id=None):
    if not any(getattr(operation,"actor_binding",None) is not None for operation in operations):
        return list(operations)
    catalogue_required = await session.scalar(
        select(DefinitionSource.id).where(
            DefinitionSource.project_id == project_id,
            DefinitionSource.deleted_at.is_(None),
            DefinitionSource.state == "active",
            DefinitionSource.role_binding_policy == "catalogue_required",
        ).limit(1)
    ) is not None
    resolved = []
    for operation in operations:
        if getattr(operation, "kind", None) != "edit_element":
            resolved.append(operation)
            continue
        actor = operation.actor_binding
        if actor is None or actor.actor_kind not in {"human", "agent"}:
            resolved.append(operation)
            continue
        revision_id = operation.actor_binding_source_revision_id
        if revision_id is None and actor.source_reference is not None:
            revision_id = actor.source_reference.revision_id
        if revision_id is None:
            if catalogue_required:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "catalogue_role_selection_required",
                        "message": "Choose the human or AI business role from the connected Role Manager catalogue.",
                    },
                )
            resolved.append(operation)
            continue
        row = (
            await session.execute(
                select(DefinitionRevision, DefinitionIdentity, DefinitionSource)
                .join(DefinitionIdentity, DefinitionIdentity.id == DefinitionRevision.identity_id)
                .join(DefinitionSource, DefinitionSource.id == DefinitionIdentity.source_id)
                .where(
                    DefinitionRevision.id == revision_id,
                    DefinitionIdentity.project_id == project_id,
                    DefinitionIdentity.definition_kind == "business_role",
                    DefinitionSource.project_id == project_id,
                    DefinitionSource.deleted_at.is_(None),
                    DefinitionSource.state == "active",
                )
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(
                status_code=409,
                detail={"code": "catalogue_role_revision_unavailable"},
            )
        revision, identity, source = row
        if user_id is not None:
            from ..content_access import require_content_permission
            from ..models import User
            user=await session.get(User,user_id)
            if user is None or not user.is_active:raise HTTPException(403,"This account cannot select a role")
            await require_content_permission(session,project_id,user,"model_object",identity.model_object_id,"view")
        if (
            source.verification_state != "verified"
            or identity.verification_state != "verified"
            or identity.tombstone
            or revision.lifecycle == "withdrawn"
        ):
            raise HTTPException(
                status_code=409,
                detail={"code": "catalogue_role_revision_unavailable"},
            )
        role = revision.payload if isinstance(revision.payload, dict) else {}
        role_kind = str(role.get("kind") or "")
        expected_actor_kind = "agent" if role_kind.endswith("_agent") else "human"
        if actor.actor_kind != expected_actor_kind:
            raise HTTPException(
                status_code=409,
                detail={"code": "catalogue_role_actor_kind_mismatch"},
            )
        supported = role.get("supported_roles") if isinstance(role.get("supported_roles"), list) else []
        if actor.actor_kind == "agent" and len(supported) != 1:
            raise HTTPException(
                status_code=409,
                detail={"code": "catalogue_agent_supported_role_invalid"},
            )
        requested_usage = {
            (item.application_key, item.role_key): item.usage_kind
            for item in actor.application_roles
        }
        canonical_application_roles = []
        for index, item in enumerate(role.get("application_roles") or []):
            if not isinstance(item, dict):
                continue
            application_key = str(item.get("application_key") or "")
            role_key = str(item.get("role_key") or "")
            canonical_application_roles.append({
                "application_key": application_key,
                "application_version_reference": str(item.get("application_version_reference") or ""),
                "role_key": role_key,
                "name": str(item.get("name") or ""),
                "usage_kind": requested_usage.get((application_key, role_key), "required"),
                "mapping_state": "needs_review",
                "display_order": index,
            })
        agent_actor = role.get("agent_actor") if isinstance(role.get("agent_actor"), dict) else None
        canonical = type(actor).model_validate({
            **actor.model_dump(mode="json"),
            "mapping_state": "needs_review",
            "source_reference": {
                "kind": PLATFORM_DEFINITION_KIND,
                "locator": identity.semantic_key,
                "digest": revision.semantic_digest,
                "source_id": source.id,
                "identity_id": identity.id,
                "revision_id": revision.id,
                "semantic_key": identity.semantic_key,
                "source_version": revision.source_version,
                "digest_contract_version": revision.digest_contract_version,
            },
            "role_release": {
                "release_key": role.get("release_key"),
                "version": int(revision.source_version),
                "content_digest": role.get("role_release_digest"),
            },
            "primary_business_role": {
                "role_key": role.get("role_key"),
                "role_version": role.get("role_version"),
                "name": revision.canonical_name,
                "kind": role_kind,
            },
            "supported_business_role_key": (
                str(supported[0].get("role_key")) if actor.actor_kind == "agent" else None
            ),
            "application_roles": canonical_application_roles,
            "secondary_responsibilities": (
                actor.secondary_responsibilities if actor.actor_kind == "human" else []
            ),
            "non_human_actor": agent_actor if actor.actor_kind == "agent" else None,
        })
        resolved.append(operation.model_copy(update={"actor_binding": canonical}))
    return resolved


def draft_actor_binding(binding, *, requested_state=None):
    """Edited native assignments are proposals, never new verification claims."""
    if binding is None:
        return None
    value=binding.model_dump(mode="json")
    state=requested_state or binding.mapping_state
    value["mapping_state"]="needs_review" if state=="verified" else state
    for section in ("application_roles","secondary_responsibilities"):
        for item in value.get(section,[]):
            if item["mapping_state"]=="verified":item["mapping_state"]="needs_review"
    return type(binding).model_validate(value)


async def resolve_actor_draft_operations(session,project_id,operations,*,current_bindings=None,user_id=None):
    result=[]
    for operation in operations:
        actor=getattr(operation,"actor_binding",None)
        if actor is None:
            result.append(operation);continue
        prior=(current_bindings or {}).get(operation.semantic_node_key)
        if prior is not None:
            previous=type(actor).model_validate(prior)
            selected=operation.actor_binding_source_revision_id
            previous_revision=getattr(previous.source_reference,"revision_id",None)
            if actor==previous and (selected is None or selected==previous_revision):
                result.append(operation);continue
        try:
            resolved=(await resolve_actor_catalogue_operations(session,project_id,[operation],user_id=user_id))[0]
        except HTTPException as error:
            code=error.detail.get("code","") if isinstance(error.detail,dict) else ""
            if error.status_code!=409 or not code.startswith("catalogue_"):
                raise
            # An unavailable selection remains a visible, unverified proposal.
            # Its requested revision stays in the signed intent for Validate.
            value=draft_actor_binding(actor,requested_state="retired" if actor.mapping_state=="retired" else "needs_review").model_dump(mode="json")
            value["source_reference"]={"kind":"manual","locator":"Unresolved catalogue selection"}
            actor=type(actor).model_validate(value)
            resolved=operation.model_copy(update={"actor_binding":actor})
        result.append(resolved.model_copy(update={"actor_binding":draft_actor_binding(resolved.actor_binding,requested_state="retired" if actor.mapping_state=="retired" else None)}))
    return result
