"""Indexed child traversal without SQLite reordering the recursive scan."""
from functools import lru_cache

from sqlalchemy import String, bindparam, inspect, or_, select, true
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.selectable import Join

from ..models import CanvasEdge, CanvasNode, ModelObject


class _ChildLookupJoin(Join):
    inherit_cache = True


@compiles(_ChildLookupJoin, "sqlite")
def _sqlite_child_lookup_join(join, compiler, **kwargs):
    # SQLite otherwise puts the board scan outside the recursive work table,
    # ignoring the parent index and visiting N rows for every descendant. A
    # CROSS JOIN keeps the work table first. The equality remains in WHERE,
    # so membership, deletion and board-boundary semantics are unchanged.
    kwargs["asfrom"] = True
    return compiler.process(join.left, **kwargs) + " CROSS JOIN " + compiler.process(join.right, **kwargs)


def _descendant_query_template():
    nodes = CanvasNode.__table__.c
    board = bindparam("bpmn_scope_board_id", type_=nodes.board_id.type)
    process = bindparam("bpmn_scope_process_id", type_=nodes.id.type)
    descendants = select(nodes.id).where(
        nodes.id == process,
        nodes.board_id == board,
        nodes.deleted_at.is_(None),
    ).cte("bpmn_descendant_ids", recursive=True)
    child_lookup = _ChildLookupJoin(descendants, CanvasNode.__table__, true())
    return descendants.union_all(
        select(nodes.id).select_from(child_lookup).where(
            nodes.parent_node_id == descendants.c.id,
            nodes.board_id == board,
            nodes.deleted_at.is_(None),
        )
    )


# A recursive SQLAlchemy expression contains internal reference cycles. Build
# its immutable structure once; bind request IDs only at execution, retaining
# neither user data nor a new recursive query graph after every authority read.
_DESCENDANT_IDS = _descendant_query_template()


def process_descendant_ids():
    return _DESCENDANT_IDS


def _read_only(*args, **kwargs):
    raise TypeError("Canvas verification rows must be materialized before editing")


class CanvasReadRow(dict):
    """Request-local verification data with fast field lookup and no ORM state."""
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key) from None

    __setitem__ = __delitem__ = __setattr__ = __delattr__ = clear = pop = popitem = setdefault = update = __ior__ = _read_only


async def read_canvas_rows(session, query, model, *, read_only, parameters=None):
    if not read_only:
        return list(await session.scalars(query, parameters))
    columns = [field.columns[0] for field in inspect(model).column_attrs if not field.deferred]
    rows = (await session.execute(query.with_only_columns(*columns), parameters)).mappings()
    return [CanvasReadRow(row) for row in rows]


@lru_cache(maxsize=8)
def _node_scope_query(node_types, lock):
    nodes = CanvasNode.__table__.c
    process_key = bindparam("bpmn_scope_process_key", type_=String())
    board = bindparam("bpmn_scope_board_id", type_=nodes.board_id.type)
    explicit_scope = nodes.payload["bpmn_process_container_id"].as_string() == process_key
    columns = [field.columns[0] for field in inspect(CanvasNode).column_attrs if not field.deferred]
    query = select(*columns).where(
        nodes.board_id == board,
        nodes.deleted_at.is_(None),
        or_(nodes.id.in_(select(_DESCENDANT_IDS.c.id)), explicit_scope),
        or_(nodes.node_type.in_(node_types), explicit_scope),
    ).order_by(nodes.sort_order, nodes.id)
    return query.with_for_update() if lock else query


@lru_cache(maxsize=2)
def _edge_scope_query(lock):
    edges = CanvasEdge.__table__.c
    columns = [field.columns[0] for field in inspect(CanvasEdge).column_attrs if not field.deferred]
    ids = bindparam("bpmn_scope_node_ids", expanding=True, type_=edges.source_node_id.type)
    query = select(*columns).where(
        edges.board_id == bindparam("bpmn_scope_board_id", type_=edges.board_id.type),
        edges.deleted_at.is_(None),
        or_(edges.source_node_id.in_(ids), edges.target_node_id.in_(ids)),
    ).order_by(edges.sort_order, edges.id)
    return query.with_for_update() if lock else query


@lru_cache(maxsize=4)
def _catalogue_scope_query(lock, include_deleted):
    models = ModelObject.__table__.c
    query = select(models.id, models.project_id, models.object_type, models.name, models.metadata_values).where(
        models.id.in_(bindparam("bpmn_scope_model_ids", expanding=True, type_=models.id.type)),
    ).order_by(models.id)
    if not include_deleted:
        query = query.where(models.deleted_at.is_(None))
    return query.with_for_update() if lock else query


async def read_process_nodes(session, *, process_id, board_id, node_types, lock):
    # Core execution does not auto-flush pending ORM changes. Preserve the
    # previous ORM reader's visibility before issuing the immutable template.
    await session.flush()
    query = _node_scope_query(tuple(sorted(node_types)), lock)
    rows = (await session.execute(query, {
        "bpmn_scope_process_id": process_id, "bpmn_scope_board_id": board_id,
        "bpmn_scope_process_key": str(process_id),
    })).mappings()
    return [CanvasReadRow(row) for row in rows]


async def read_process_edges(session, *, board_id, node_ids, lock):
    if not node_ids:
        return []
    await session.flush()
    rows = (await session.execute(_edge_scope_query(lock), {
        "bpmn_scope_board_id": board_id, "bpmn_scope_node_ids": list(node_ids),
    })).mappings()
    return [CanvasReadRow(row) for row in rows]


async def read_catalogue_rows(session, *, model_ids, lock, include_deleted=False):
    if not model_ids:
        return {}
    await session.flush()
    rows = (await session.execute(_catalogue_scope_query(lock, include_deleted), {
        "bpmn_scope_model_ids": list(model_ids),
    })).mappings()
    return {row["id"]: dict(row) for row in rows}
