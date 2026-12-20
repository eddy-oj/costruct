"""Resolve remaining catalogue references without per-item database queries."""
from sqlalchemy import select,union
from .models import CanvasNode,CanvasEdge


async def referenced_model_object_ids(session,model_ids,*,excluded_node_ids=(),excluded_edge_ids=()):
    if not model_ids:return set()
    node_filter=(CanvasNode.deleted_at.is_(None),CanvasNode.id.not_in(excluded_node_ids))
    edge_filter=(CanvasEdge.deleted_at.is_(None),CanvasEdge.id.not_in(excluded_edge_ids))
    statement=union(
        select(CanvasNode.model_object_id).where(*node_filter,CanvasNode.model_object_id.in_(model_ids)),
        select(CanvasNode.source_model_object_id).where(*node_filter,CanvasNode.source_model_object_id.in_(model_ids)),
        select(CanvasEdge.model_object_id).where(*edge_filter,CanvasEdge.model_object_id.in_(model_ids)),
    )
    return set(await session.scalars(statement))
