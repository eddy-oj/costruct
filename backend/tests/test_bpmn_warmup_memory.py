import asyncio
from types import SimpleNamespace
import weakref

import pytest


@pytest.mark.asyncio
async def test_startup_does_not_retain_the_temporary_process_graph(monkeypatch):
    import app.main as main
    references = []

    class TemporaryDocument:
        normative_document = None

    def parse(_payload):
        document = TemporaryDocument()
        references.append(weakref.ref(document))
        return document

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def execute(self, _query):
            return SimpleNamespace(first=lambda: ({"process": {}}, "<definitions/>"))

    async def noop(): pass
    async def refresh(stop): await stop.wait()
    monkeypatch.setattr(main, "SessionLocal", Session)
    monkeypatch.setattr(main, "BpmnProcessDocument", SimpleNamespace(model_validate=parse))
    monkeypatch.setattr(main, "normative_xsd_registry", lambda: SimpleNamespace(inventory_sha256="ready"))
    monkeypatch.setattr(main, "validate_document", lambda _doc: None)
    monkeypatch.setattr(main, "validate_bpmn_xml", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "connections", SimpleNamespace(start=noop, close=noop))
    monkeypatch.setattr(main, "mcp_asgi_app", SimpleNamespace(close=noop))
    monkeypatch.setattr(main, "run_model_object_count_refresh", refresh)
    async with main.lifespan(main.app):
        await asyncio.sleep(0)
        assert len(references) == 1
        assert references[0]() is None
