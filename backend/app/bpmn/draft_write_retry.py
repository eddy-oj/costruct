"""Retry only rolled-back, pre-commit SQLite BPMN transactions.

A stale WAL reader cannot upgrade to a writer by waiting. Retry from a fresh
transaction and re-read authorization; never replay an ambiguous commit.
"""
import asyncio
import sqlite3
from contextlib import asynccontextmanager
from threading import RLock
from weakref import WeakKeyDictionary, ref
from sqlalchemy.exc import OperationalError
from fastapi import HTTPException
from ..models import User
from .schemas import BpmnDomainError

MAX_ATTEMPTS=3

# Event loops and engines must not be kept alive by a queue registry. A lock
# is strongly owned only by its current holder and waiting request scopes.
_WRITER_QUEUES = WeakKeyDictionary()
_QUEUE_REGISTRY_LOCK = RLock()


def _sqlite_writer_lock(session):
    loop = asyncio.get_running_loop()
    engine = session.get_bind().engine
    with _QUEUE_REGISTRY_LOCK:
        engines = _WRITER_QUEUES.get(loop)
        if engines is None:
            engines = WeakKeyDictionary()
            _WRITER_QUEUES[loop] = engines
        reference = engines.get(engine)
        lock = reference() if reference is not None else None
        if lock is None:
            lock = asyncio.Lock()
            engines[engine] = ref(lock)
        return lock


@asynccontextmanager
async def draft_writer_queue(session):
    """Keep one in-process SQLite draft writer through commit or rollback.

    Pure preparation and already-committed read-only acknowledgements stay
    outside this scope. External writers still use the bounded SQLite retry.
    PostgreSQL keeps its existing row-level write coordination.
    """
    if session.get_bind().dialect.name != "sqlite":
        yield
        return
    lock = _sqlite_writer_lock(session)
    async with lock:
        try:
            yield
        except BaseException:
            # Do not let another queued writer start before rollback finishes,
            # including when the disconnected request is cancelled again.
            rollback = asyncio.create_task(session.rollback())
            cancelled = False
            while not rollback.done():
                try:
                    await asyncio.shield(rollback)
                except asyncio.CancelledError:
                    cancelled = True
            await rollback
            if cancelled:
                raise asyncio.CancelledError()
            raise


def sqlite_write_busy(session,error):
    code=getattr(error.orig,'sqlite_errorcode',None)
    return (session.get_bind().dialect.name=='sqlite' and isinstance(code,int)
        and code & 0xff in {sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED})


async def _begin_sqlite_write(session):
    if session.get_bind().dialect.name!='sqlite':return
    connection=await session.connection()
    raw=await connection.get_raw_connection()
    driver=raw.driver_connection
    if not driver.in_transaction:
        # Python SQLite's legacy mode need not BEGIN for preceding SELECTs.
        # Establish a real outer transaction before any service SAVEPOINT so
        # releasing a savepoint cannot accidentally commit a failed attempt.
        timeout=(await connection.exec_driver_sql('PRAGMA busy_timeout')).scalar_one()
        try:
            # Do not turn three bounded retries into three 30-second waits.
            # Restore this connection's timeout before it can leave the scope.
            await connection.exec_driver_sql('PRAGMA busy_timeout=0')
            await connection.exec_driver_sql('BEGIN IMMEDIATE')
        finally:
            await connection.exec_driver_sql('PRAGMA busy_timeout='+str(int(timeout)))


async def run_draft_before_commit(session,*,actor_id,write):
    """The callback must not commit. The HTTP caller commits its final result."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            await _begin_sqlite_write(session)
            actor=await session.get(User,actor_id,populate_existing=True)
            if actor is None or not actor.is_active:
                raise HTTPException(401,detail='Inactive user')
            return await write(actor)
        except OperationalError as error:
            if not sqlite_write_busy(session,error):raise
            await session.rollback()
            if attempt+1==MAX_ATTEMPTS:
                raise BpmnDomainError('bpmn_draft_write_busy','Another edit is saving. Please retry shortly.') from None
            await asyncio.sleep(.01*(attempt+1))
