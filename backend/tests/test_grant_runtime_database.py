import pytest

from app.grant_runtime_database import (
    grant_statements,
    quote_identifier,
    validate_database_identity,
)


def test_runtime_grants_allow_dml_but_not_schema_creation():
    statements = grant_statements("costruct2", "costruct2_app")

    assert any("SELECT, INSERT, UPDATE, DELETE" in statement for statement in statements)
    assert any("ALTER DEFAULT PRIVILEGES" in statement for statement in statements)
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC" in statements
    assert not any("GRANT CREATE" in statement for statement in statements)


def test_agent_worker_gets_only_ai_resolution_read_access():
    statements = grant_statements(
        "costruct2", "costruct2_app", "costruct2_ai_worker"
    )

    worker_statements = tuple(
        statement for statement in statements if '"costruct2_ai_worker"' in statement
    )
    assert worker_statements == (
        'GRANT CONNECT ON DATABASE "costruct2" TO "costruct2_ai_worker"',
        'GRANT USAGE ON SCHEMA public TO "costruct2_ai_worker"',
        (
            "GRANT SELECT ON TABLE public.ai_provider_configurations, "
            "public.ai_model_catalog_entries, public.ai_model_pricing, "
            "public.organization_ai_provider_connections, public.organization_ai_models, "
            "public.organizations, public.projects, public.project_ai_configurations, "
            "public.ai_platform_configurations "
            'TO "costruct2_ai_worker"'
        ),
    )
    assert not any(
        permission in statement
        for statement in worker_statements
        for permission in ("INSERT", "UPDATE", "DELETE", "CREATE")
    )


@pytest.mark.parametrize("value", ["", "public; DROP SCHEMA public", "bad-role", 'bad"role'])
def test_runtime_grants_reject_unsafe_identifiers(value: str):
    with pytest.raises(RuntimeError):
        quote_identifier(value, label="Role")


def test_database_identity_requires_exact_database_owner_and_tls():
    validate_database_identity(
        database="costruct2",
        owner_role="costruct2_owner",
        ssl_enabled=True,
        expected_database="costruct2",
        expected_owner_role="costruct2_owner",
        require_tls=True,
        configured_host="db.example",
        expected_host="db.example",
    )

    for mismatch in (
        {"database": "defaultdb"},
        {"owner_role": "doadmin"},
        {"ssl_enabled": False},
        {"configured_host": "wrong.example"},
    ):
        values = {
            "database": "costruct2",
            "owner_role": "costruct2_owner",
            "ssl_enabled": True,
            "expected_database": "costruct2",
            "expected_owner_role": "costruct2_owner",
            "require_tls": True,
            "configured_host": "db.example",
            "expected_host": "db.example",
            **mismatch,
        }
        with pytest.raises(RuntimeError):
            validate_database_identity(**values)
