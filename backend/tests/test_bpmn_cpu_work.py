import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from collections import OrderedDict
from threading import Event, get_ident
from types import SimpleNamespace
import time

import pytest

from app.bpmn.cpu_work import run_bpmn_cpu
from app.bpmn import compact_metadata as metadata
from app.bpmn import xsd_validation
from app.bpmn.normative_document import BpmnExpandedNameV1
from app.bpmn.schemas import BpmnDomainError


@pytest.mark.asyncio
async def test_pure_work_yields_request_handling_and_preserves_context():
    started = asyncio.Event()
    release = Event()
    main_thread = get_ident()
    loop = asyncio.get_running_loop()
    marker = ContextVar("test_bpmn_work", default=None)
    marker.set("request-context")

    def work(value, *, extra):
        assert get_ident() != main_thread
        assert marker.get() == "request-context"
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=5)
        return value + extra

    task = asyncio.create_task(run_bpmn_cpu(work, 2, extra=3))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        assert not task.done()
    finally:
        release.set()
    assert await task == 5


@pytest.mark.asyncio
async def test_domain_failure_is_returned_without_reinterpretation():
    error = BpmnDomainError("test_invalid_bpmn", "Correct this diagram")

    def work():
        raise error

    with pytest.raises(BpmnDomainError) as captured:
        await run_bpmn_cpu(work)
    assert captured.value is error


@pytest.mark.asyncio
@pytest.mark.parametrize("worker_fails", [False, True])
async def test_repeated_cancellation_waits_for_worker_before_transaction_cleanup(worker_fails):
    started = asyncio.Event()
    release, finished = Event(), Event()
    loop = asyncio.get_running_loop()

    def work():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=5)
        finished.set()
        if worker_fails:
            raise ValueError("worker failed after cancellation")

    task = asyncio.create_task(run_bpmn_cpu(work))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert not finished.is_set()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()


def test_shared_schema_projections_remain_correct_during_parallel_eviction(monkeypatch):
    monkeypatch.setattr(metadata, "_SCHEMA_PROJECTIONS", OrderedDict())

    def work(worker):
        bindings = []
        for index in range(600):
            binding = BpmnExpandedNameV1(namespace=f"urn:worker:{worker}", local_name=f"Task{index}")
            bindings.append(binding)
            metadata._register_shared_schema(binding)
            result = metadata.shared_schema_projection(
                binding, "name", lambda item: item.model_dump(mode="json"),
            )
            assert result == {"namespace": binding.namespace, "local_name": binding.local_name}
            with pytest.raises(TypeError):
                result["local_name"] = "forged"
        return bindings

    with ThreadPoolExecutor(max_workers=4) as pool:
        retained = list(pool.map(work, range(4)))
    assert sum(map(len, retained)) == 2400
    assert len(metadata._SCHEMA_PROJECTIONS) <= 2048


def test_shared_xsd_diagnostics_cannot_leak_between_parallel_documents(monkeypatch):
    class SharedSchema:
        error_log = []

        def validate(self, document):
            self.error_log = [SimpleNamespace(
                message=document.get("id"), line=1,
                domain_name="SCHEMASV", type_name="TEST", level_name="ERROR",
            )]
            # Expose overlap between validation and reading its shared log.
            time.sleep(.002)
            return False

    schema = SharedSchema()
    monkeypatch.setattr(xsd_validation, "verify_pinned_schema_bundle", lambda: "test-bundle")
    monkeypatch.setattr(xsd_validation, "_compiled_schema", lambda _: schema)

    def check(index):
        identifier = f"Document_{index}_only"
        findings = xsd_validation.PINNED_OMG_BPMN_202_XSD_VALIDATOR.validate(
            f'<invalid id="{identifier}"/>'.encode(),
        )
        assert len(findings) == 1
        assert findings[0].message == f"OMG BPMN 2.0.2 XSD: {identifier}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(check, range(24)))
