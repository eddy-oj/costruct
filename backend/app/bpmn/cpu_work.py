"""Run pure BPMN work without stalling request handling.

A cancelled request waits for its worker before closing the transaction: some
callers pass fully loaded rows whose lifetime belongs to that transaction.
Workers must never use the database session or perform persistence.
"""
import asyncio


async def run_bpmn_cpu(function, /, *args, **kwargs):
    worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Cancelling an await cannot stop a running thread. Keep the caller's
        # loaded inputs alive until it finishes, including repeated cancellation.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        if not worker.cancelled():
            worker.exception()  # Retrieve any failure; preserve request cancellation.
        raise
