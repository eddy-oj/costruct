from __future__ import annotations

from copy import deepcopy
from typing import Any

from .types import ContextPack, IntentKey


class ContextBroker:
    """Build bounded, read-only context packs from a leased project snapshot."""

    MAX_MODEL_OBJECTS = 100
    MAX_BOARD_NODES = 50
    MAX_BOARD_EDGES = 120
    MAX_DOCUMENTS = 50
    MAX_DOMAIN_ITEMS = 100

    def __init__(self, project_context: dict[str, Any], *, active_board_id: str | None = None) -> None:
        self.project_context = project_context if isinstance(project_context, dict) else {}
        self.active_board_id = str(active_board_id or "").strip()

    def build(self, intent: IntentKey) -> ContextPack:
        board = self._active_board()
        snapshot = self._active_board_snapshot(board)
        nodes = self._items(snapshot, "nodes", maximum=self.MAX_BOARD_NODES)
        edges = self._items(snapshot, "edges", maximum=self.MAX_BOARD_EDGES)
        object_limit = 500 if "itemFolderAssignmentCount" in self.project_context else self.MAX_MODEL_OBJECTS
        objects = self._items(
            self.project_context,
            "modelObjects",
            "model_objects",
            maximum=object_limit,
        )
        data: dict[str, Any] = {
            "project": self._mapping(self.project_context.get("project")),
            "active_board": board,
            "authoring_model": str(
                self.project_context.get("authoringModel")
                or self.project_context.get("authoring_model")
                or ""
            )[:4000],
        }

        if intent == "org_chart":
            data["actors"] = self._filter_objects(objects, {
                "actor", "businessactor", "role", "rolegroup", "role_group", "team", "department", "organization",
            })
            data["nodes"] = self._filter_nodes(nodes, prefixes=("org",), object_types={
                "actor", "businessactor", "role", "rolegroup", "role_group", "team", "department", "organization",
            })
            data["edges"] = self._edges_for_nodes(edges, data["nodes"])
        elif intent == "bpmn":
            data["nodes"] = self._filter_nodes(nodes, prefixes=("bpmn",))
            data["edges"] = self._edges_for_nodes(edges, data["nodes"])
            definitions = self._items(snapshot, "bpmnDefinitions", "bpmn_definitions", maximum=20)
            data["definitions"] = [{
                key: value
                for key, value in item.items()
                if key not in {"canonicalXml", "canonical_xml"}
            } for item in definitions]
        elif intent == "timeline":
            for output_key, source_keys in {
                "timelines": ("timelines",),
                "lanes": ("lanes", "timelineLanes", "timeline_lanes"),
                "timeline_tasks": ("timelineTasks", "timeline_tasks"),
                "dependencies": ("timelineDependencies", "timeline_dependencies"),
                "tasks": ("tasks",),
            }.items():
                data[output_key] = self._items(snapshot, *source_keys, maximum=self.MAX_DOMAIN_ITEMS)
            data["model_objects"] = self._filter_objects(objects, {"timeline", "activity", "task", "milestone"})
        elif intent == "dbml":
            data["databases"] = self._domain_collection("dbml", "databases", "databaseModels", "database_models")
            shared_audit = self._mapping(self.project_context.get("sharedTableAudit"))
            data["shared_table_audit"] = {
                "projectId": str(shared_audit.get("projectId") or ""),
                "contracts": self._items(shared_audit, "contracts", maximum=self.MAX_DOMAIN_ITEMS),
            }
            data["model_objects"] = self._filter_objects(objects, {
                "database", "databaseinstance", "database_instance", "dbml", "table", "column",
            })
        elif intent == "docs":
            data["documents"] = self._items(
                self.project_context,
                "documents",
                maximum=self.MAX_DOCUMENTS,
            )
            data["model_objects"] = objects
        else:
            data["model_objects"] = objects
            data["nodes"] = nodes
            data["edges"] = edges
            data["boards"] = self._items(self.project_context, "boards", maximum=500)
            data["board_folders"] = self._items(
                self.project_context, "boardFolders", "board_folders", maximum=100
            )
            data["item_folders"] = self._items(
                self.project_context, "modelObjectFolders", "model_object_folders", maximum=100
            )
            data["item_folder_assignment_count"] = int(
                self.project_context.get("itemFolderAssignmentCount") or 0
            )
            data["item_folder_limit_exceeded"] = bool(
                self.project_context.get("itemFolderLimitExceeded")
            )

        included_counts = {
            key: len(value)
            for key, value in data.items()
            if isinstance(value, list)
        }
        metadata = {
            "intent": intent,
            "active_board_id": str((board or {}).get("id") or ""),
            "included_keys": sorted(data),
            "included_counts": included_counts,
        }
        return ContextPack(intent=intent, data=deepcopy(data), metadata=metadata)

    def _active_board(self) -> dict[str, Any] | None:
        boards = self._items(self.project_context, "boards", maximum=500)
        if self.active_board_id:
            return next(
                (item for item in boards if str(item.get("id") or "") == self.active_board_id),
                None,
            )
        return boards[0] if boards else None

    def _active_board_snapshot(self, board: dict[str, Any] | None) -> dict[str, Any]:
        direct = self.project_context.get("activeBoardSnapshot") or self.project_context.get("active_board_snapshot")
        requested_board_id = self.active_board_id or str((board or {}).get("id") or "")
        if isinstance(direct, dict):
            direct_board = direct.get("board")
            direct_board_id = str(direct_board.get("id") or "") if isinstance(direct_board, dict) else ""
            if (
                (not requested_board_id and not direct_board_id)
                or (requested_board_id and direct_board_id == requested_board_id)
            ):
                return direct
        snapshots = self.project_context.get("boardSnapshots") or self.project_context.get("board_snapshots")
        if isinstance(snapshots, dict):
            candidate = snapshots.get(requested_board_id)
            if isinstance(candidate, dict):
                return candidate
        if isinstance(snapshots, list):
            for candidate in snapshots:
                if not isinstance(candidate, dict):
                    continue
                candidate_board = candidate.get("board")
                candidate_id = str(candidate_board.get("id") or "") if isinstance(candidate_board, dict) else ""
                if requested_board_id and candidate_id == requested_board_id:
                    return candidate
        return {}

    def _domain_collection(self, *keys: str) -> list[dict[str, Any]]:
        for container in (self.project_context, self._mapping(self.project_context.get("domainContext"))):
            result = self._items(container, *keys, maximum=self.MAX_DOMAIN_ITEMS)
            if result:
                return result
        return []

    @staticmethod
    def _mapping(value: Any) -> dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    @staticmethod
    def _items(container: dict[str, Any], *keys: str, maximum: int) -> list[dict[str, Any]]:
        for key in keys:
            value = container.get(key)
            if isinstance(value, list):
                return [dict(item) for item in value[:maximum] if isinstance(item, dict)]
        return []

    @staticmethod
    def _object_type(item: dict[str, Any]) -> str:
        return str(item.get("object_type") or item.get("objectType") or item.get("type") or "").replace("-", "_").lower()

    @classmethod
    def _filter_objects(
        cls,
        objects: list[dict[str, Any]],
        accepted_types: set[str],
    ) -> list[dict[str, Any]]:
        accepted = {value.replace("-", "_").lower() for value in accepted_types}
        return [item for item in objects if cls._object_type(item) in accepted]

    @classmethod
    def _filter_nodes(
        cls,
        nodes: list[dict[str, Any]],
        *,
        prefixes: tuple[str, ...],
        object_types: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        accepted_types = {value.lower() for value in (object_types or set())}
        result = []
        for item in nodes:
            node_type = str(item.get("node_type") or item.get("nodeType") or "").lower()
            model_type = cls._object_type(item)
            if node_type.startswith(prefixes) or model_type in accepted_types:
                result.append(item)
        return result

    @staticmethod
    def _edges_for_nodes(
        edges: list[dict[str, Any]],
        nodes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        node_ids = {str(item.get("id") or item.get("node_id") or "") for item in nodes}
        if not node_ids:
            return []
        result = []
        for edge in edges:
            source = str(edge.get("source_node_id") or edge.get("sourceNodeId") or edge.get("source") or "")
            target = str(edge.get("target_node_id") or edge.get("targetNodeId") or edge.get("target") or "")
            if source in node_ids and target in node_ids:
                result.append(edge)
        return result
