from datetime import datetime
import importlib.util
from pathlib import Path
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.bpmn.canvas_query import process_descendant_ids
from app.models import CanvasNode


def test_parent_lookup_migration_uses_index_and_preserves_exact_process_scope():
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    nodes = sa.Table("canvas_nodes", metadata,
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("parent_node_id", sa.Uuid(native_uuid=False)),
        sa.Column("deleted_at", sa.DateTime()),
    )
    sa.Index("ix_canvas_nodes_board_active", nodes.c.board_id, nodes.c.deleted_at)
    metadata.create_all(engine)
    board, other_board = uuid4(), uuid4()
    root, child, grandchild, removed, under_removed, foreign_child = [uuid4() for _ in range(6)]
    rows = [(root, board, None, None), (child, board, root, None),
            (grandchild, board, child, None), (removed, board, root, datetime(2026, 1, 1)),
            (under_removed, board, removed, None), (foreign_child, other_board, root, None)]
    rows += [(uuid4(), board, None, None) for _ in range(300)]
    module_path = Path(__file__).parents[1] / "alembic/versions/j7e8f9a0b1c2_index_canvas_parent_lookup.py"
    spec = importlib.util.spec_from_file_location("canvas_parent_index_migration", module_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        connection.execute(nodes.insert(), [dict(zip(("id", "board_id", "parent_node_id", "deleted_at"), row)) for row in rows])
        descendants = process_descendant_ids()
        parameters = {"bpmn_scope_process_id": root, "bpmn_scope_board_id": board}
        query = sa.select(descendants.c.id)
        assert set(connection.scalars(query, parameters)) == {root, child, grandchild}
        # Reusing the SQL structure must never reuse the previous request's
        # board/process IDs. Return to the first scope after a different one.
        other_parameters = {"bpmn_scope_process_id": foreign_child, "bpmn_scope_board_id": other_board}
        assert set(connection.scalars(query, other_parameters)) == {foreign_child}
        assert set(connection.scalars(query, parameters)) == {root, child, grandchild}
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
        sql = str(query.params(**parameters).compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True}))
        plan = " ".join(row[3] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql))
        assert "ix_canvas_nodes_parent_board_active" in plan
        assert "parent_node_id=? AND board_id=? AND deleted_at=?" in plan
        assert set(connection.scalars(query, parameters)) == {root, child, grandchild}
        with Operations.context(context):
            migration.downgrade()
        indexes = {row[1] for row in connection.exec_driver_sql("PRAGMA index_list(canvas_nodes)")}
        assert "ix_canvas_nodes_parent_board_active" not in indexes
        assert "ix_canvas_nodes_board_active" in indexes
        assert set(connection.scalars(query, parameters)) == {root, child, grandchild}
    engine.dispose()
    model_index = next(index for index in CanvasNode.__table__.indexes if index.name == "ix_canvas_nodes_parent_board_active")
    assert [column.name for column in model_index.columns] == ["parent_node_id", "board_id", "deleted_at"]


def test_postgres_retains_the_normal_recursive_join():
    descendants = process_descendant_ids()
    compiled = str(sa.select(descendants.c.id).compile(dialect=postgresql.dialect()))
    assert "JOIN canvas_nodes ON true" in compiled
    assert "canvas_nodes.parent_node_id = bpmn_descendant_ids.id" in compiled
    assert "CROSS JOIN" not in compiled


async def test_read_snapshots_avoid_orm_tracking_and_attach_only_changed_nodes():
    from types import SimpleNamespace
    import pytest
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.bpmn.canvas_query import CanvasReadRow, read_canvas_rows
    from app.bpmn.schemas import BpmnDomainError
    from app.bpmn.service import _load_bpmn_model_objects, _materialize_canvas_rows
    from app.models import ModelObject
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(ModelObject.__table__.create)
        await connection.run_sync(CanvasNode.__table__.create)
    board, project = uuid4(), uuid4()
    models = [uuid4(), uuid4()]
    ids = [uuid4(), uuid4()]
    async with sessions() as session:
        for index in range(2):
            session.add(ModelObject(id=models[index], project_id=project, name=f"Task {index}", object_type="bpmnTask", metadata_values={"bpmn_semantic_key": f"T{index}"}))
            session.add(CanvasNode(id=ids[index], board_id=board, model_object_id=models[index], node_type="bpmnTask", x=index*100, label={"text": f"Task {index}"}, payload={"bpmn_semantic_key": f"T{index}"}))
        await session.commit()
    async with sessions() as session:
        snapshots = await read_canvas_rows(session, sa.select(CanvasNode).order_by(CanvasNode.x), CanvasNode, read_only=True)
        assert all(isinstance(row, CanvasReadRow) for row in snapshots)
        assert not session.identity_map
        catalogue = await _load_bpmn_model_objects(session, nodes=snapshots, edges=[], lock=True)
        assert not session.identity_map
        assert catalogue[models[0]]["name"] == "Task 0"
        state = SimpleNamespace(nodes_by_key={f"T{i}": row for i, row in enumerate(snapshots)}, edges_by_key={})
        await _materialize_canvas_rows(session, state, {"T0"})
        assert isinstance(state.nodes_by_key["T0"], CanvasNode)
        assert isinstance(state.nodes_by_key["T1"], CanvasReadRow)
        assert len(session.identity_map) == 1
        await session.execute(sa.update(CanvasNode).where(CanvasNode.id == ids[1]).values(x=999).execution_options(synchronize_session=False))
        with pytest.raises(BpmnDomainError) as drift:
            await _materialize_canvas_rows(session, state, {"T1"})
        assert drift.value.code == "bpmn_normative_authority_snapshot_conflict"
        assert isinstance(state.nodes_by_key["T1"], CanvasReadRow)
        await session.execute(sa.update(ModelObject).where(ModelObject.id == models[1]).values(deleted_at=datetime(2026, 1, 1)).execution_options(synchronize_session=False))
        with pytest.raises(BpmnDomainError) as missing:
            await _load_bpmn_model_objects(session, nodes=snapshots, edges=[], lock=False)
        assert missing.value.code == "bpmn_canvas_model_object_missing"
    await engine.dispose()


async def test_prepared_readers_keep_scope_boundaries_and_see_pending_writes():
    import pytest
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.bpmn.canvas_query import read_process_nodes, read_process_edges
    from app.models import CanvasEdge
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(CanvasNode.__table__.create)
        await connection.run_sync(CanvasEdge.__table__.create)
    board, other_board = uuid4(), uuid4()
    root, child, claimed, badge, deleted, other_root, other_child, foreign_claim = [uuid4() for _ in range(8)]
    valid_edge, boundary_edge, foreign_edge, deleted_edge = [uuid4() for _ in range(4)]
    async with sessions() as session:
        session.add_all([
            CanvasNode(id=root, board_id=board, node_type="bpmnContainer"),
            CanvasNode(id=child, board_id=board, parent_node_id=root, node_type="bpmnTask"),
            CanvasNode(id=claimed, board_id=board, node_type="bpmnTask", payload={"bpmn_process_container_id": str(root)}),
            CanvasNode(id=badge, board_id=board, parent_node_id=child, node_type="badge"),
            CanvasNode(id=deleted, board_id=board, parent_node_id=root, node_type="bpmnTask", deleted_at=datetime(2026, 1, 1)),
            CanvasNode(id=other_root, board_id=other_board, node_type="bpmnContainer"),
            CanvasNode(id=other_child, board_id=other_board, parent_node_id=other_root, node_type="bpmnTask"),
            CanvasNode(id=foreign_claim, board_id=other_board, node_type="bpmnTask", payload={"bpmn_process_container_id": str(root)}),
            CanvasEdge(id=valid_edge, board_id=board, source_node_id=child, target_node_id=claimed),
            CanvasEdge(id=boundary_edge, board_id=board, source_node_id=child, target_node_id=other_child),
            CanvasEdge(id=foreign_edge, board_id=other_board, source_node_id=child, target_node_id=claimed),
            CanvasEdge(id=deleted_edge, board_id=board, source_node_id=child, target_node_id=claimed, deleted_at=datetime(2026, 1, 1)),
        ])
        await session.commit()
    types = {"bpmnContainer", "bpmnTask"}
    async with sessions() as session:
        first = await read_process_nodes(session, process_id=root, board_id=board, node_types=types, lock=True)
        second = await read_process_nodes(session, process_id=other_root, board_id=other_board, node_types=types, lock=False)
        again = await read_process_nodes(session, process_id=root, board_id=board, node_types=types, lock=True)
        assert {row.id for row in first} == {root, child, claimed}
        assert {row.id for row in second} == {other_root, other_child}
        assert again == first
        assert not session.identity_map
        with pytest.raises(TypeError): first[0].x = 999
        with pytest.raises(TypeError): first[0]["x"] = 999
        with pytest.raises(TypeError): first[0].update({"x": 999})
        edges = await read_process_edges(session, board_id=board, node_ids={row.id for row in first}, lock=True)
        # Boundary candidates must reach the authority checker, which rejects
        # an actual canonical cross-process flow. Silently excluding them
        # would hide a forged persisted connection.
        assert {row.id for row in edges} == {valid_edge, boundary_edge}
        assert not session.identity_map
        assert await read_process_edges(session, board_id=board, node_ids=set(), lock=False) == []
        pending_id = uuid4()
        session.add(CanvasNode(id=pending_id, board_id=board, parent_node_id=root, node_type="bpmnTask"))
        refreshed = await read_process_nodes(session, process_id=root, board_id=board, node_types=types, lock=False)
        assert {row.id for row in refreshed} == {root, child, claimed, pending_id}
    await engine.dispose()
