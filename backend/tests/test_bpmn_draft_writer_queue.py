"""Overlapping real HTTP draft writes wait through commit/rollback safely."""
import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import SessionLocal, engine
from app.models import Board, BpmnDraftEdit, CanvasNode, ProjectMembership
from app.routers import bpmn_drafts as route
from app.bpmn.schemas import BpmnDomainError
from app.bpmn.draft_write_retry import draft_writer_queue
from test_bpmn_draft_api import ready, title_request


def hold_save(monkeypatch, request_id, *, before_wait=None, fail=False):
    original = route.save_draft_operations
    entered, release = asyncio.Event(), asyncio.Event()
    owner = []
    async def held(session, **kwargs):
        result = await original(session, **kwargs)
        if kwargs['client_request_id'] == request_id:
            owner.append(id(session))
            if before_wait is not None:
                await before_wait(session)
            entered.set()
            await release.wait()
            if fail:
                raise BpmnDomainError('stale_board_revision', 'Injected rollback after native write')
        return result
    monkeypatch.setattr(route, 'save_draft_operations', held)
    return entered, release, owner


@pytest.mark.parametrize('waiting_action', ['save', 'validate', 'prepare'])
async def test_other_board_request_waits_for_real_uncommitted_save(client, auth, monkeypatch, waiting_action):
    first = await ready(client, auth, second_editor=True)
    second = await ready(client, auth)
    seeded = None
    seed_request = title_request(second[6], request_id='already-committed')
    if waiting_action == 'validate':
        seeded = await client.post(second[5] + '/operations', headers=second[4], json=seed_request)
        assert seeded.status_code == 200, seeded.text
    entered, release, _owner = hold_save(monkeypatch, 'held-first-save')
    first_task = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
        json=title_request(first[6], name='First committed title', request_id='held-first-save')))
    waiting = None
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        if seeded is not None:
            # This exact committed reply must bypass the held writer queue.
            replay = await asyncio.wait_for(client.post(second[5] + '/operations', headers=second[4], json=seed_request), timeout=2)
            assert replay.status_code == 200 and replay.content == seeded.content
        payload = {'board_id': second[1]['id'], 'process_id': second[2]['process_id']}
        if waiting_action == 'save':
            payload = title_request(second[6], name='Second queued title', request_id='queued-second-save')
        elif waiting_action == 'validate':
            payload.update(base_id=second[6]['base_id'], expected_board_revision=seeded.json()['board_revision'])
        waiting = asyncio.create_task(client.post(second[5] + ('/operations' if waiting_action == 'save' else '/' + waiting_action), headers=second[4], json=payload))
        await asyncio.sleep(.15)
        assert not waiting.done(), 'In-process contention must wait instead of returning a busy refusal'
    finally:
        release.set()
        replies = await asyncio.gather(first_task, *([waiting] if waiting else []), return_exceptions=True)
    assert len(replies) == 2
    assert all(not isinstance(r, BaseException) and r.status_code == 200 for r in replies), replies
    if waiting_action == 'validate':
        assert replies[1].json()['validated']
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(first[1]['id']))).revision == first[6]['board_revision'] + 1
        expected = second[6]['board_revision'] + (1 if waiting_action == 'save' else 3 if waiting_action == 'validate' else 0)
        assert (await session.get(Board, UUID(second[1]['id']))).revision == expected
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == (1 if waiting_action == 'prepare' else 2)


async def test_queue_keeps_rollback_inside_the_boundary_before_next_save(client, auth, monkeypatch):
    first = await ready(client, auth, second_editor=True)
    entered, release, owners = hold_save(monkeypatch, 'rolled-back-first', fail=True)
    rollback_started, finish_rollback = asyncio.Event(), asyncio.Event()
    original_rollback = AsyncSession.rollback
    async def delayed_rollback(self):
        if id(self) in owners:
            rollback_started.set()
            await finish_rollback.wait()
        return await original_rollback(self)
    monkeypatch.setattr(AsyncSession, 'rollback', delayed_rollback)
    first_task = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
        json=title_request(first[6], name='Must roll back', request_id='rolled-back-first')))
    second = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
            json=title_request(first[6], name='Surviving queued title', request_id='after-rollback')))
        release.set()
        await asyncio.wait_for(rollback_started.wait(), 5)
        await asyncio.sleep(.1)
        assert not second.done()
    finally:
        release.set(); finish_rollback.set()
        replies = await asyncio.gather(first_task, *([second] if second else []), return_exceptions=True)
    assert replies[0].status_code == 409
    assert replies[1].status_code == 200, replies[1].text
    async with SessionLocal() as session:
        edits = list(await session.scalars(select(BpmnDraftEdit)))
        assert len(edits) == 1 and edits[0].client_request_id == 'after-rollback'
        node = await session.get(CanvasNode, UUID(replies[1].json()['changed_node_ids'][0]))
        assert node.label['text'] == 'Surviving queued title'
        assert (await session.get(Board, UUID(first[1]['id']))).revision == first[6]['board_revision'] + 1


async def test_repeated_owner_cancellation_waits_for_rollback_before_next_writer(client, auth, monkeypatch):
    first = await ready(client, auth, second_editor=True)
    entered, release, owners = hold_save(monkeypatch, 'cancelled-first')
    rollback_started, finish_rollback = asyncio.Event(), asyncio.Event()
    original_rollback = AsyncSession.rollback
    async def delayed_rollback(self):
        if id(self) in owners:
            rollback_started.set()
            await finish_rollback.wait()
        return await original_rollback(self)
    monkeypatch.setattr(AsyncSession, 'rollback', delayed_rollback)
    first_task = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
        json=title_request(first[6], request_id='cancelled-first')))
    second = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
            json=title_request(first[6], name='Saved after cancellation', request_id='after-cancelled-owner')))
        first_task.cancel()
        await asyncio.wait_for(rollback_started.wait(), 5)
        first_task.cancel()
        await asyncio.sleep(.1)
        assert not second.done() and not first_task.done()
    finally:
        release.set(); finish_rollback.set()
        replies = await asyncio.gather(first_task, *([second] if second else []), return_exceptions=True)
    assert isinstance(replies[0], asyncio.CancelledError)
    assert replies[1].status_code == 200, replies[1].text
    async with SessionLocal() as session:
        edits = list(await session.scalars(select(BpmnDraftEdit)))
        assert len(edits) == 1 and edits[0].client_request_id == 'after-cancelled-owner'


async def test_cancelled_waiter_does_not_block_later_request(client, auth, monkeypatch):
    first = await ready(client, auth, second_editor=True)
    second = await ready(client, auth)
    entered, release, _owners = hold_save(monkeypatch, 'held-for-cancelled-waiter')
    first_task = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
        json=title_request(first[6], request_id='held-for-cancelled-waiter')))
    waiting = later = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        waiting = asyncio.create_task(client.post(second[5] + '/operations', headers=second[4],
            json=title_request(second[6], request_id='cancelled-waiter')))
        await asyncio.sleep(.1)
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        later = asyncio.create_task(client.post(second[5] + '/operations', headers=second[4],
            json=title_request(second[6], name='Later edit survives', request_id='after-cancelled-waiter')))
    finally:
        release.set()
        replies = await asyncio.gather(first_task, *([later] if later else []), return_exceptions=True)
    assert len(replies) == 2 and all(r.status_code == 200 for r in replies)
    async with SessionLocal() as session:
        keys = set(await session.scalars(select(BpmnDraftEdit.client_request_id)))
        assert keys == {'held-for-cancelled-waiter', 'after-cancelled-waiter'}


async def test_queued_request_rechecks_access_after_waiting(client, auth, monkeypatch):
    first = await ready(client, auth, second_editor=True)
    second = await ready(client, auth)
    async with SessionLocal() as session:
        session.add(ProjectMembership(project_id=UUID(second[0]['id']), user_id=first[3], role='editor'))
        await session.commit()
    second = (*second[:3], first[3], first[4], *second[5:])
    async def revoke_in_first_writer(session):
        await session.execute(update(ProjectMembership).where(ProjectMembership.project_id == UUID(second[0]['id']),
            ProjectMembership.user_id == second[3]).values(role='viewer'))
    entered, release, _owners = hold_save(monkeypatch, 'writer-revokes-access', before_wait=revoke_in_first_writer)
    first_task = asyncio.create_task(client.post(first[5] + '/operations', headers=first[4],
        json=title_request(first[6], request_id='writer-revokes-access')))
    second_task = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second_task = asyncio.create_task(client.post(second[5] + '/operations', headers=second[4],
            json=title_request(second[6], request_id='revoked-while-queued')))
        await asyncio.sleep(.15)
    finally:
        release.set()
        replies = await asyncio.gather(first_task, *([second_task] if second_task else []), return_exceptions=True)
    assert replies[0].status_code == 200
    assert replies[1].status_code == 403, replies[1].text
    async with SessionLocal() as session:
        assert (await session.get(Board, UUID(second[1]['id']))).revision == second[6]['board_revision']
        assert await session.scalar(select(func.count()).select_from(BpmnDraftEdit)) == 1


async def test_writer_queues_are_separate_across_event_loops():
    async def once():
        order = []
        entered, release = asyncio.Event(), asyncio.Event()
        session = SimpleNamespace(get_bind=lambda: engine.sync_engine)
        async def owner():
            async with draft_writer_queue(session):
                order.append('first'); entered.set(); await release.wait()
        async def waiter():
            async with draft_writer_queue(session): order.append('second')
        first = asyncio.create_task(owner()); await entered.wait()
        second = asyncio.create_task(waiter()); await asyncio.sleep(0)
        assert order == ['first']; release.set(); await asyncio.gather(first, second)
        return order
    def two_loops():
        return [asyncio.run(once()), asyncio.run(once())]
    assert await asyncio.to_thread(two_loops) == [['first', 'second'], ['first', 'second']]


async def test_postgres_requests_do_not_share_a_global_writer_queue():
    entered, release = asyncio.Event(), asyncio.Event()
    database = SimpleNamespace(dialect=SimpleNamespace(name='postgresql'))
    session = SimpleNamespace(get_bind=lambda: database)
    async def owner():
        async with draft_writer_queue(session): entered.set(); await release.wait()
    first = asyncio.create_task(owner())
    try:
        await entered.wait()
        async with asyncio.timeout(2):
            async with draft_writer_queue(session): pass
    finally:
        release.set(); await first
