# Shared table structure

Shared structure is an opt-in project contract between tables in different DBML database models. One table supplies the expected construction. The linked tables remain peers, with separate names, notes, governance, examples, relationships, and data ownership.

## Set it up

1. Open **Shared structure** from a table's controls or right-click menu, or choose **Shared structures** under **Databases** in the project explorer.
2. From the project overview, choose a source table. From a table, the source is already selected.
3. Search across database models and select several existing tables. They start as **Compare only**. Choose **Align and follow source** for any table whose construction should be kept in sync. **Create copy** adds a new table in another database model; it starts aligned and **Follows source**.
4. Choose data roles separately, then select **Review changes**. The review lists exact structural differences, databases that will be saved, and the revisions checked. Browsing and previewing do not change the project.
5. Select **Apply shared structure** to save all links, copies, and alignments together. If a target cannot be edited or validated, or a checked revision changed, none of the changes are saved.

Return through the same table control or project overview. Each contract shows the source, members, **In sync / Different / Missing**, construction mode, and data role. Open **Field differences and checked revisions** for detailed findings. **Bring into sync** reviews alignment for an existing member. **Detach** removes its expectation.

A **Follows source** target receives future construction changes through the source editor's **Review & apply** action. A **Compare only** target remains independently editable and shows any drift. Backend and audit modes remain `enforced` and `independent`.

The comparison uses effective columns, types, defaults, keys, indexes and checks. It resolves fields supplied by `TablePartial`. Field order, names, notes, colours, governance, examples and foreign-key relationships are outside the contract. Data roles document expected ownership; they do not replicate rows or define release versions.

The project API at `GET /api/v1/projects/{project_id}/table-contracts` and the read-only MCP tool `audit_shared_table_structures` return the same deterministic report. Costruct's data architecture assistant receives that report as evidence. Live database drift checks remain separate.

## Canvas metadata labels

Metadata tags are shown by default for tables that have metadata labels. Tables without labels do not show a placeholder tag. Use **Hide metadata tags** on a selected table or its right-click menu to hide the coloured indicators across that database model; **Show metadata tags** restores them. Hover an indicator to read the full metadata labels below the table name. **Table docs** expands the longer table explanation. The display setting does not affect DBML or shared structure comparison.

Existing projects have no contracts until someone creates them. Shared `reference.*` verification fixtures are not enrolled automatically.
