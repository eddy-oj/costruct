from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..canvas_placement import CanvasPlacementPolicy
from .common import DomainValidationError, DomainValidationIssue


GENERIC_CANVAS_NODE_TYPES = frozenset({
    "rect",
    "circle",
    "icon",
    "image",
    "text",
    "code",
    "container",
})

SPECIALIST_CANVAS_NODE_TYPES = frozenset({
    "timeline",
    "combinedTimelineView",
    "dbmlDatabase",
    "dbmlTable",
    "dbmlTableGroup",
    "bpmnContainer",
    "bpmnStartEvent",
    "bpmnTask",
    "bpmnIntermediateEvent",
    "bpmnEndEvent",
    "bpmnGateway",
    "bpmnDataObject",
    "bpmnAnnotation",
})

# Role remains intentionally generic/reusable: an existing role may be placed
# in an organisation chart without changing its semantic identity.
MANAGED_MODEL_OBJECT_TYPES = frozenset({
    "timeline",
    "activity",
    "organization_chart",
    "organisation_chart",
    "orgchart",
    "document",
    "documentation",
    "project_document",
    "dbmlDatabase",
    "dbmlTable",
    "dbmlTableGroup",
    "bpmnContainer",
    "bpmnStartEvent",
    "bpmnTask",
    "bpmnIntermediateEvent",
    "bpmnEndEvent",
    "bpmnGateway",
    "bpmnDataObject",
    "bpmnAnnotation",
})

_MANAGED_CASEFOLD = {value.casefold() for value in MANAGED_MODEL_OBJECT_TYPES}


def is_managed_model_object_type(object_type: str) -> bool:
    clean = object_type.strip().casefold()
    return clean in _MANAGED_CASEFOLD or clean.startswith("bpmn") or clean.startswith("dbml")


def assert_generic_model_object_type(object_type: str) -> str:
    clean = object_type.strip()
    if not clean:
        raise DomainValidationError("object_type must not be empty")
    if len(clean) > 32:
        raise DomainValidationError("object_type must be at most 32 characters")
    if is_managed_model_object_type(clean):
        raise DomainValidationError(
            "This object_type is managed by a specialised project authoring workflow"
        )
    return clean.casefold()


def _validation_issues(error: Exception) -> list[DomainValidationIssue]:
    if isinstance(error, ValidationError):
        return [DomainValidationIssue(
            path=".".join(str(part) for part in item.get("loc", ())) or "$",
            code=str(item.get("type") or "invalid_payload"),
            message=str(item.get("msg") or "Invalid domain payload"),
        ) for item in error.errors(include_url=False, include_context=False)]
    return [DomainValidationIssue(code="invalid_semantics", message=str(error))]


def _unsupported(operation: str) -> list[DomainValidationIssue]:
    return [DomainValidationIssue(
        path="operation",
        code="unsupported_operation",
        message=f'Unsupported specialist operation "{operation}"; expected create, patch, or delete',
    )]


def validate_org_chart_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    from .org_chart import OrgChartCreate, OrgChartPatch, apply_org_chart_patch, build_org_chart_graph
    try:
        if operation == "create":
            build_org_chart_graph(OrgChartCreate.model_validate(payload))
        elif operation == "patch":
            patch = OrgChartPatch.model_validate(payload)
            if current is not None:
                build_org_chart_graph(apply_org_chart_patch(current, patch))
        else:
            return _unsupported(operation)
    except (ValidationError, DomainValidationError, ValueError) as exc:
        return _validation_issues(exc)
    return []


def validate_dbml_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    from .dbml import DbmlSchemaCreate, DbmlSchemaPatch, apply_dbml_schema_patch, build_dbml_graph
    try:
        if operation == "create":
            build_dbml_graph(DbmlSchemaCreate.model_validate(payload))
        elif operation == "patch":
            patch = DbmlSchemaPatch.model_validate(payload)
            if current is not None:
                build_dbml_graph(apply_dbml_schema_patch(current, patch))
        else:
            return _unsupported(operation)
    except (ValidationError, DomainValidationError, ValueError) as exc:
        return _validation_issues(exc)
    return []


def validate_timeline_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    from .timeline import TimelineCreate, TimelineDelete, TimelinePatch, apply_timeline_patch, build_timeline_plan
    try:
        if operation == "create":
            build_timeline_plan(TimelineCreate.model_validate(payload))
        elif operation == "patch":
            patch = TimelinePatch.model_validate(payload)
            if current is not None:
                build_timeline_plan(apply_timeline_patch(current, patch))
        elif operation == "delete":
            TimelineDelete.model_validate(payload)
        else:
            return _unsupported(operation)
    except (ValidationError, DomainValidationError, ValueError) as exc:
        return _validation_issues(exc)
    return []


def validate_documentation_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    from .documentation import (
        DocumentationCreate,
        DocumentationDelete,
        DocumentationPatch,
        apply_documentation_patch,
    )
    try:
        if operation == "create":
            DocumentationCreate.model_validate(payload)
        elif operation == "patch":
            patch = DocumentationPatch.model_validate(payload)
            if current is not None:
                apply_documentation_patch(current, patch)
        elif operation == "delete":
            DocumentationDelete.model_validate(payload)
        else:
            return _unsupported(operation)
    except (ValidationError, DomainValidationError, ValueError) as exc:
        return _validation_issues(exc)
    return []


def validate_board_guide_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    from .board_guides import BoardGuideCreate, BoardGuideRevise
    try:
        if operation == "create":
            BoardGuideCreate.model_validate(payload)
        elif operation == "revise":
            BoardGuideRevise.model_validate(payload)
        else:
            return _unsupported(operation)
    except (ValidationError, DomainValidationError, ValueError) as exc:
        return _validation_issues(exc)
    return []


def validate_generic_canvas_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    from .generic_canvas import GenericCanvasCreate, GenericCanvasPatch, apply_generic_canvas_patch, build_generic_canvas_graph
    try:
        if operation == "create":
            build_generic_canvas_graph(GenericCanvasCreate.model_validate(payload))
        elif operation == "patch":
            patch = GenericCanvasPatch.model_validate(payload)
            if current is not None:
                build_generic_canvas_graph(apply_generic_canvas_patch(current, patch))
        else:
            return _unsupported(operation)
    except (ValidationError, DomainValidationError, ValueError) as exc:
        return _validation_issues(exc)
    return []


SPECIALIST_OPERATION_NAMES = frozenset({
    "create_org_chart",
    "patch_org_chart",
    "create_dbml_database",
    "apply_dbml_schema_patch",
    "create_timeline",
    "patch_timeline",
    "delete_timeline",
    "create_document",
    "patch_document",
    "delete_document",
    "create_board_guide",
    "revise_board_guide",
    "create_generic_canvas",
    "patch_generic_canvas",
    "organize_board_folders",
    "organize_item_folders",
})

_EXTERNAL_OPERATION_ROUTE = {
    "create_org_chart": ("org_chart", "create"),
    "patch_org_chart": ("org_chart", "patch"),
    "create_dbml_database": ("dbml", "create"),
    "apply_dbml_schema_patch": ("dbml", "patch"),
    "create_timeline": ("timeline", "create"),
    "patch_timeline": ("timeline", "patch"),
    "delete_timeline": ("timeline", "delete"),
    "create_document": ("documentation", "create"),
    "patch_document": ("documentation", "patch"),
    "delete_document": ("documentation", "delete"),
    "create_board_guide": ("board_guides", "create"),
    "revise_board_guide": ("board_guides", "revise"),
    "create_generic_canvas": ("generic_canvas", "create"),
    "patch_generic_canvas": ("generic_canvas", "patch"),
    "organize_board_folders": ("board_folders", "organize"),
    "organize_item_folders": ("item_folders", "organize"),
}


def specialist_payload_model(operation: str):
    if operation == "organize_board_folders":
        from .board_folders import OrganizeBoardFolders
        return OrganizeBoardFolders
    if operation == "organize_item_folders":
        from .item_folders import OrganizeItemFolders
        return OrganizeItemFolders
    if operation == "create_org_chart":
        from .org_chart import OrgChartCreate
        return OrgChartCreate
    if operation == "patch_org_chart":
        from .org_chart import OrgChartPatch
        return OrgChartPatch
    if operation == "create_dbml_database":
        from .dbml import DbmlSchemaCreate
        return DbmlSchemaCreate
    if operation == "apply_dbml_schema_patch":
        from .dbml import DbmlSchemaPatch
        return DbmlSchemaPatch
    if operation == "create_timeline":
        from .timeline import TimelineCreate
        return TimelineCreate
    if operation == "patch_timeline":
        from .timeline import TimelinePatch
        return TimelinePatch
    if operation == "delete_timeline":
        from .timeline import TimelineDelete
        return TimelineDelete
    if operation == "create_document":
        from .documentation import DocumentationCreate
        return DocumentationCreate
    if operation == "patch_document":
        from .documentation import DocumentationPatch
        return DocumentationPatch
    if operation == "delete_document":
        from .documentation import DocumentationDelete
        return DocumentationDelete
    if operation == "create_board_guide":
        from .board_guides import BoardGuideCreate
        return BoardGuideCreate
    if operation == "revise_board_guide":
        from .board_guides import BoardGuideRevise
        return BoardGuideRevise
    if operation == "create_generic_canvas":
        from .generic_canvas import GenericCanvasCreate
        return GenericCanvasCreate
    if operation == "patch_generic_canvas":
        from .generic_canvas import GenericCanvasPatch
        return GenericCanvasPatch
    raise DomainValidationError(f'unsupported specialist operation "{operation}"')


def specialist_operation_json_schema(operation: str) -> dict[str, Any]:
    return specialist_payload_model(operation).model_json_schema()


def validate_specialist_operation(
    operation: str,
    payload: dict[str, Any],
    *,
    current: Any = None,
) -> list[DomainValidationIssue]:
    route = _EXTERNAL_OPERATION_ROUTE.get(operation)
    if route is None:
        return [DomainValidationIssue(
            path="operation",
            code="unsupported_specialist_operation",
            message=f'Unsupported specialist operation "{operation}"',
        )]
    domain, action = route
    if domain in {"board_folders", "item_folders"}:
        try:
            specialist_payload_model(operation).model_validate(payload)
        except (ValidationError, DomainValidationError, ValueError) as exc:
            return _validation_issues(exc)
        return []
    validator = {
        "org_chart": validate_org_chart_operation,
        "dbml": validate_dbml_operation,
        "timeline": validate_timeline_operation,
        "documentation": validate_documentation_operation,
        "board_guides": validate_board_guide_operation,
        "generic_canvas": validate_generic_canvas_operation,
    }[domain]
    return validator(action, payload, current=current)


async def apply_org_chart_operation(
    session, *, project_id, user_id, operation, payload,
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
):
    from .operations import apply_org_chart_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
        placement_policy=placement_policy,
    )


async def apply_dbml_operation(
    session, *, project_id, user_id, operation, payload,
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
):
    from .operations import apply_dbml_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
        placement_policy=placement_policy,
    )


async def apply_timeline_operation(
    session, *, project_id, user_id, operation, payload,
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
):
    from .operations import apply_timeline_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
        placement_policy=placement_policy,
    )


async def apply_documentation_operation(session, *, project_id, user_id, operation, payload):
    from .operations import apply_documentation_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
    )


async def apply_board_guide_operation(session, *, project_id, user_id, operation, payload):
    from .operations import apply_board_guide_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
    )


async def apply_generic_canvas_operation(
    session, *, project_id, user_id, operation, payload,
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
):
    from .operations import apply_generic_canvas_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
        placement_policy=placement_policy,
    )


async def apply_board_folder_operation(session, *, project_id, user_id, operation, payload):
    from .operations import apply_board_folder_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
    )


async def apply_item_folder_operation(session, *, project_id, user_id, operation, payload):
    from .operations import apply_item_folder_operation as apply
    return await apply(
        session, project_id=project_id, user_id=user_id, operation=operation, payload=payload,
    )


async def apply_specialist_operation(
    session,
    *,
    project_id,
    user_id,
    operation: str,
    payload: dict[str, Any],
    placement_policy: CanvasPlacementPolicy = CanvasPlacementPolicy.EXACT,
) -> dict[str, Any]:
    route = _EXTERNAL_OPERATION_ROUTE.get(operation)
    if route is None:
        raise DomainValidationError(f'unsupported specialist operation "{operation}"')
    domain, action = route
    handler = {
        "org_chart": apply_org_chart_operation,
        "dbml": apply_dbml_operation,
        "timeline": apply_timeline_operation,
        "documentation": apply_documentation_operation,
        "board_guides": apply_board_guide_operation,
        "generic_canvas": apply_generic_canvas_operation,
        "board_folders": apply_board_folder_operation,
        "item_folders": apply_item_folder_operation,
    }[domain]
    arguments = {
        "project_id": project_id,
        "user_id": user_id,
        "operation": action,
        "payload": payload,
    }
    if domain not in {"documentation", "board_guides", "board_folders", "item_folders"}:
        arguments["placement_policy"] = placement_policy
    return await handler(session, **arguments)


def _named_handler(operation_name: str):
    async def handler(session, *, project_id, user_id, payload):
        return await apply_specialist_operation(
            session,
            project_id=project_id,
            user_id=user_id,
            operation=operation_name,
            payload=payload,
        )
    handler.__name__ = operation_name
    return handler


SPECIALIST_OPERATION_HANDLERS = {
    operation_name: _named_handler(operation_name)
    for operation_name in sorted(SPECIALIST_OPERATION_NAMES)
}
