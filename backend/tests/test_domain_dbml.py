from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domain_specialists.dbml import (
    DbmlCheck,
    DbmlColumn,
    DbmlExampleRow,
    DbmlRelationship,
    DbmlSchemaPatch,
    DbmlSchemaState,
    DbmlTable,
    DbmlTableGovernance,
    DbmlTableGroup,
    MAX_DBML_EXAMPLE_ROWS_PER_TABLE,
    MAX_DBML_RELATIONSHIPS,
    MAX_DBML_TABLES,
    apply_dbml_schema_patch,
    build_dbml_graph,
    carry_dbml_example_rows,
    normalize_dbml_examples,
    serialize_dbml,
)
from app.domain_specialists.common import DomainValidationError


def test_dbml_examples_allow_ten_thousand_rows_per_table() -> None:
    state = DbmlSchemaState(
        name="Examples",
        tables=[DbmlTable(
            name="records",
            columns=[DbmlColumn(name="id", data_type="bigint", primary_key=True)],
        )],
    )
    rows = [
        DbmlExampleRow(key=f"row-{index}", values={"id": str(index)})
        for index in range(MAX_DBML_EXAMPLE_ROWS_PER_TABLE)
    ]

    assert len(normalize_dbml_examples(state, {"public.records": rows})["public.records"]) == 10_000
    with pytest.raises(DomainValidationError, match='"public.records" may contain at most 10000'):
        normalize_dbml_examples(
            state,
            {"public.records": [*rows, DbmlExampleRow(key="overflow", values={"id": "10000"})]},
        )


def test_dbml_schema_holds_a_large_enterprise_model() -> None:
    # A Client Cell model reached 401 tables and 1000 relationships on 29 Nov 2026.
    assert MAX_DBML_TABLES >= 1_000
    assert MAX_DBML_RELATIONSHIPS >= 3_000
    tables = [
        DbmlTable(name=f"t{index}", columns=[
            DbmlColumn(name="id", data_type="bigint", primary_key=True),
            DbmlColumn(name="parent_id", data_type="bigint"),
        ])
        for index in range(750)
    ]
    relationships = [
        DbmlRelationship(
            from_table=f"public.t{index % 750}", from_columns=["id"],
            to_table=f"public.t{(index % 750 + 1 + 7 * (index // 750)) % 750}", to_columns=["parent_id"],
            cardinality="one_to_many",
        )
        for index in range(1_500)
    ]
    state = DbmlSchemaState(name="Large", tables=tables, relationships=relationships)
    assert len(state.relationships) == 1_500
    with pytest.raises(ValidationError, match="at most 3000"):
        DbmlSchemaState(name="Too large", tables=tables, relationships=relationships * 2 + relationships[:1])


def test_dbml_checks_use_parseable_checks_block() -> None:
    state = DbmlSchemaState(
        name="Checks",
        tables=[DbmlTable(
            name="parties",
            columns=[DbmlColumn(name="id", data_type="uuid")],
            checks=[DbmlCheck(name="party_id_present", expression="id IS NOT NULL")],
        )],
    )
    content = serialize_dbml(state)
    assert "  checks {\n    `id IS NOT NULL` [name: 'party_id_present']\n  }" in content
    assert "Check party_id_present:" not in content


@pytest.mark.parametrize("data_type", ["character varying(180)", "timestamp with time zone", "text[]"])
def test_dbml_quotes_postgres_types_with_structural_tokens(data_type: str) -> None:
    state = DbmlSchemaState(
        name="PostgreSQL types",
        tables=[DbmlTable(name="records", columns=[DbmlColumn(name="value", data_type=data_type)])],
    )
    assert f'  value "{data_type}"' in serialize_dbml(state)


def test_unrelated_legacy_example_survives_a_note_edit() -> None:
    previous = DbmlTable(
        name="release_inbox",
        columns=[
            DbmlColumn(name="id", data_type="uuid", primary_key=True),
            DbmlColumn(name="envelope_id", data_type="uuid", not_null=True),
        ],
    )
    desired = previous.model_copy(update={"note": "Clearer business explanation"})
    row = {"id": "synthetic-1", "values": {"id": str(uuid4())}}
    assert carry_dbml_example_rows(previous, desired, [row]) == [row]


def test_changed_fields_require_complete_carried_examples() -> None:
    previous = DbmlTable(
        name="parties",
        columns=[DbmlColumn(name="id", data_type="uuid", primary_key=True)],
    )
    row = {"id": "synthetic-party", "values": {"id": str(uuid4())}}
    required = previous.model_copy(update={"columns": [
        *previous.columns,
        DbmlColumn(name="party_kind", data_type="varchar", not_null=True),
    ]})
    with pytest.raises(DomainValidationError, match="requires"):
        carry_dbml_example_rows(previous, required, [row])
    optional = previous.model_copy(update={"columns": [
        *previous.columns,
        DbmlColumn(name="reference", data_type="varchar"),
    ]})
    assert carry_dbml_example_rows(previous, optional, [row])[0]["values"]["reference"] == ""


def test_one_to_many_examples_validate_the_child_foreign_key() -> None:
    state = DbmlSchemaState(
        name="Hierarchy",
        tables=[
            DbmlTable(name="parents", columns=[DbmlColumn(name="id", data_type="uuid", primary_key=True)]),
            DbmlTable(name="children", columns=[
                DbmlColumn(name="id", data_type="uuid", primary_key=True),
                DbmlColumn(name="parent_id", data_type="uuid", not_null=True),
            ]),
        ],
        relationships=[DbmlRelationship(
            from_table="public.parents", from_columns=["id"],
            to_table="public.children", to_columns=["parent_id"],
            cardinality="one_to_many",
        )],
    )
    parent_id = str(uuid4())
    parent = DbmlExampleRow(key="parent", values={"id": parent_id})
    child = DbmlExampleRow(key="child", values={"id": str(uuid4()), "parent_id": parent_id})
    assert normalize_dbml_examples(state, {"public.parents": [parent]})["public.parents"]
    assert normalize_dbml_examples(
        state,
        {"public.children": [child]},
        reference_examples={"public.parents": [{"id": "parent", "values": {"id": parent_id}}]},
    )["public.children"]
    with pytest.raises(DomainValidationError, match='missing "public.parents"'):
        normalize_dbml_examples(state, {"public.children": [child]})

    composite = state.model_copy(update={
        "tables": [
            DbmlTable(name="parents", columns=[
                DbmlColumn(name="boundary_id", data_type="uuid", not_null=True),
                DbmlColumn(name="id", data_type="uuid", primary_key=True),
            ]),
            DbmlTable(name="children", columns=[
                DbmlColumn(name="id", data_type="uuid", primary_key=True),
                DbmlColumn(name="boundary_id", data_type="uuid", not_null=True),
                DbmlColumn(name="parent_id", data_type="uuid"),
            ]),
        ],
        "relationships": [DbmlRelationship(
            from_table="public.parents", from_columns=["boundary_id", "id"],
            to_table="public.children", to_columns=["boundary_id", "parent_id"],
            cardinality="one_to_many",
        )],
    })
    boundary_id = str(uuid4())
    optional_child = DbmlExampleRow(
        key="optional-child",
        values={"id": str(uuid4()), "boundary_id": boundary_id, "parent_id": ""},
    )
    assert normalize_dbml_examples(composite, {"public.children": [optional_child]})


def governance(**overrides: object) -> DbmlTableGovernance:
    return DbmlTableGovernance.model_validate({
        "data_category": "master",
        "system_of_record": "client_cell",
        "cell_placement": "client_cells_only",
        "synchronization_to_others": "none",
        "synchronization_method": "none",
        "cell_write_policy": "authoritative_local",
        "local_extensions_allowed": False,
        "upward_policy": "none",
        "classification": "internal",
        "retention_policy_key": "erp-master-active-plus-7y",
        **overrides,
    })


def database_state(*, reverse_tables: bool = False) -> DbmlSchemaState:
    tables = [
        DbmlTable(
            name="users",
            columns=[
                DbmlColumn(name="id", data_type="bigint", primary_key=True, increment=True),
                DbmlColumn(name="email", data_type="varchar(320)", unique=True, not_null=True),
            ],
        ),
        DbmlTable(
            name="posts",
            columns=[
                DbmlColumn(name="id", data_type="bigint", primary_key=True),
                DbmlColumn(name="author_id", data_type="integer", not_null=True),
            ],
        ),
    ]
    if reverse_tables:
        tables.reverse()
    return DbmlSchemaState(
        name="application",
        description="Canonical application schema",
        tables=tables,
        relationships=[DbmlRelationship(
            key="post-author",
            from_table="public.posts",
            from_columns=["author_id"],
            to_table="public.users",
            to_columns=["id"],
            cardinality="many_to_one",
            on_delete="cascade",
        )],
        table_groups=[DbmlTableGroup(name="content", table_names=["public.posts"])],
    )


def test_dbml_serializer_and_geometry_are_deterministic() -> None:
    first = database_state()
    second = database_state(reverse_tables=True)
    assert serialize_dbml(first) == serialize_dbml(second)
    assert "Table public.posts" in serialize_dbml(first)
    assert "Ref: public.posts.author_id > public.users.id [delete: cascade]" in serialize_dbml(first)
    assert 'TableGroup "public.content" {' in serialize_dbml(first)

    first_graph = build_dbml_graph(first)
    second_graph = build_dbml_graph(second)
    assert first_graph.model_dump(mode="json") == second_graph.model_dump(mode="json")
    root = first_graph.nodes[0]
    post = next(node for node in first_graph.nodes if node.payload.get("dbmlTableName") == "posts")
    group = next(node for node in first_graph.nodes if node.node_type == "dbmlTableGroup")
    assert post.parent_key == group.key
    assert group.parent_key == root.key
    assert root.payload["dbmlTableCount"] == 2


def test_table_group_sequence_survives_serialization_and_layout() -> None:
    state = database_state()
    state.table_groups = [
        DbmlTableGroup(name="Party", table_names=["public.users"]),
        DbmlTableGroup(name="Target - not deployed - Party details", table_names=["public.posts"]),
    ]
    content = serialize_dbml(state)
    assert content.index('TableGroup "public.Party"') < content.index(
        'TableGroup "public.Target - not deployed - Party details"'
    )
    groups = [node for node in build_dbml_graph(state).nodes if node.node_type == "dbmlTableGroup"]
    assert [node.payload["dbmlGroupName"] for node in groups] == [
        "Party", "Target - not deployed - Party details",
    ]
    assert [node.payload["dbmlSourceOrder"] for node in groups] == [0, 1]
    assert [node.payload["dbmlQualifiedName"] for node in groups] == [
        "public.Party", "public.Target - not deployed - Party details",
    ]
    assert groups[0].y < groups[1].y


def test_dbml_rejects_ambiguous_unqualified_table_reference() -> None:
    with pytest.raises(ValidationError, match="ambiguous"):
        DbmlSchemaState(
            name="ambiguous",
            tables=[
                DbmlTable(schema_name="public", name="users", columns=[DbmlColumn(name="id", data_type="uuid")]),
                DbmlTable(schema_name="audit", name="users", columns=[DbmlColumn(name="id", data_type="uuid")]),
            ],
            relationships=[DbmlRelationship(
                from_table="users",
                from_columns=["id"],
                to_table="audit.users",
                to_columns=["id"],
            )],
        )


def test_dbml_rejects_missing_and_incompatible_relationship_columns() -> None:
    with pytest.raises(ValidationError, match="incompatible"):
        DbmlSchemaState(
            name="invalid",
            tables=[
                DbmlTable(name="left", columns=[DbmlColumn(name="id", data_type="uuid")]),
                DbmlTable(name="right", columns=[DbmlColumn(name="left_id", data_type="integer")]),
            ],
            relationships=[DbmlRelationship(
                from_table="left",
                from_columns=["id"],
                to_table="right",
                to_columns=["left_id"],
            )],
        )
    with pytest.raises(ValidationError, match="missing target column"):
        DbmlSchemaState(
            name="invalid",
            tables=database_state().tables,
            relationships=[DbmlRelationship(
                from_table="posts",
                from_columns=["author_id"],
                to_table="users",
                to_columns=["missing"],
            )],
        )


def test_dbml_rejects_structural_type_injection_and_unknown_actions() -> None:
    with pytest.raises(ValidationError, match="structural"):
        DbmlColumn(name="id", data_type="int\n}\nTable injected {")
    with pytest.raises(ValidationError, match="referential action"):
        DbmlRelationship(
            from_table="users", from_columns=["id"],
            to_table="posts", to_columns=["user_id"],
            on_delete="cascade] Ref: injected",
        )


def test_dbml_patch_is_bounded_replacement_and_revalidates_references() -> None:
    current = database_state()
    patch = DbmlSchemaPatch(
        database_node_id=uuid4(),
        base_revision=3,
        expected_revision=2,
        relationships=[],
    )
    updated = apply_dbml_schema_patch(current, patch)
    assert len(updated.tables) == 2
    assert updated.relationships == []

    delete_with_cascade = DbmlSchemaPatch(
        database_node_id=uuid4(),
        base_revision=3,
        expected_revision=2,
        tables=[current.tables[0]],
    )
    cascaded = apply_dbml_schema_patch(current, delete_with_cascade)
    assert [table.name for table in cascaded.tables] == ["users"]
    assert cascaded.relationships == []
    assert cascaded.table_groups == []

    broken = DbmlSchemaPatch(
        database_node_id=uuid4(),
        base_revision=3,
        expected_revision=2,
        relationships=[DbmlRelationship(
            from_table="posts", from_columns=["author_id"],
            to_table="missing", to_columns=["id"],
        )],
    )
    with pytest.raises(ValidationError, match="missing table"):
        apply_dbml_schema_patch(current, broken)


def test_dbml_patch_reconciles_relationships_and_groups_across_table_rename() -> None:
    current = database_state()
    renamed_posts = current.tables[1].model_copy(update={"name": "articles", "rename_from": "public.posts"})
    patch = DbmlSchemaPatch(
        database_node_id=uuid4(),
        base_revision=1,
        expected_revision=0,
        tables=[current.tables[0], renamed_posts],
    )
    updated = apply_dbml_schema_patch(current, patch)
    assert updated.relationships[0].from_table == "public.articles"
    assert updated.table_groups[0].table_names == ["public.articles"]


def test_dbml_patch_rejects_reusing_one_rename_source_twice() -> None:
    current = database_state()
    with pytest.raises(ValidationError, match="rename each source"):
        DbmlSchemaPatch(
            database_node_id=uuid4(), base_revision=1, expected_revision=0,
            tables=[
                current.tables[0],
                current.tables[1].model_copy(update={"name": "articles", "rename_from": "public.posts"}),
                current.tables[1].model_copy(update={"name": "entries", "rename_from": "public.posts"}),
            ],
        )


def test_dbml_governance_round_trips_through_portable_notes_and_canvas() -> None:
    state = DbmlSchemaState(
        name="governed",
        tables=[DbmlTable(
            name="suppliers",
            note="A supplier account in one business context.",
            governance=governance(classification="confidential"),
            columns=[
                DbmlColumn(name="id", data_type="uuid", primary_key=True),
                DbmlColumn(
                    name="bank_vault_reference",
                    data_type="varchar",
                    note="Opaque vault reference.",
                    classification_override="financial-sensitive",
                    retention_policy_override="payment-evidence-10y",
                ),
            ],
        )],
    )
    content = serialize_dbml(state)
    assert content.count("@costruct.io/dbml-governance/v1") == 2
    assert '"data_category":"master"' in content
    graph = build_dbml_graph(state)
    table = next(node for node in graph.nodes if node.node_type == "dbmlTable")
    assert table.payload["dbmlGovernance"]["system_of_record"] == "client_cell"
    assert table.payload["dbmlEffectiveClassification"] == "financial-sensitive"
    assert table.payload["dbmlColumns"][1]["retentionPolicyOverride"] == "payment-evidence-10y"


@pytest.mark.parametrize("overrides, message", [
    ({"synchronization_to_others": "signed_snapshot"}, "synchronization_to_others and synchronization_method"),
    ({"cell_write_policy": "namespaced_extension"}, "local_extensions_allowed"),
    ({"cell_placement": "supervisory_only"}, "cannot be supervisory_only"),
    ({"upward_policy": "allowlisted_metadata_only", "classification": "secret"}, "cannot be projected upward"),
])
def test_dbml_governance_rejects_contradictory_combinations(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        governance(**overrides)


def test_dbml_governance_supports_isolated_provider_and_platform_tables() -> None:
    provider = governance(system_of_record="provider", cell_placement="provider_only")
    platform = governance(system_of_record="platform", cell_placement="platform_only")
    assert provider.cell_placement == "provider_only"
    assert platform.cell_placement == "platform_only"
    with pytest.raises(ValidationError, match="cannot be platform_only"):
        governance(system_of_record="provider", cell_placement="platform_only")
    with pytest.raises(ValidationError, match="must be client_cells_only"):
        governance(cell_placement="provider_only")

    state = DbmlSchemaState(
        name="Provider",
        tables=[DbmlTable(name="catalogue_overlays", governance=provider, columns=[DbmlColumn(name="id", data_type="uuid", primary_key=True)])],
    )
    portable = serialize_dbml(state)
    assert '"system_of_record":"provider"' in portable
    assert '"cell_placement":"provider_only"' in portable


def test_dbml_governance_is_backward_compatible_but_column_overrides_need_table_defaults() -> None:
    legacy = DbmlTable(name="legacy", columns=[DbmlColumn(name="id", data_type="uuid")])
    assert legacy.governance is None
    assert legacy.effective_classification == "unclassified"
    with pytest.raises(ValidationError, match="must define governance"):
        DbmlTable(
            name="broken",
            columns=[DbmlColumn(name="id", data_type="uuid", classification_override="secret")],
        )
    with pytest.raises(ValidationError, match="sensitive column and cannot project upward"):
        DbmlTable(
            name="unsafe_projection",
            governance=governance(
                data_category="operational_metadata", system_of_record="platform",
                cell_placement="supervisory_only", upward_policy="aggregated_metadata_only",
            ),
            columns=[DbmlColumn(name="protected_value", data_type="varchar", classification_override="secret")],
        )
