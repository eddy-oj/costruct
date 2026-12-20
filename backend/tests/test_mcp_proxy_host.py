from uuid import uuid4

from mcp.server.transport_security import TransportSecurityMiddleware

from app.mcp_server import MCPAuthContext, build_mcp_app


def test_reverse_proxy_host_is_accepted_without_disabling_rebinding_protection():
    context = MCPAuthContext(
        uuid4(), "Test", uuid4(), uuid4(), "administrator", True, True, frozenset()
    )
    security = build_mcp_app(context).settings.transport_security
    assert security.enable_dns_rebinding_protection
    middleware = TransportSecurityMiddleware(security)
    assert middleware._validate_host("localhost")
    assert middleware._validate_host("localhost:8000")
    assert not middleware._validate_host("untrusted.example")
