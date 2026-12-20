# Generic BPMN control definitions

The designer authors named controls on BPMN tasks and gateways. A control contains editable typed parameter rules, combined with **Match all** (the default) or **Match any**. It stores the configured values; it does not execute process instances or assign approval routes.

## Authoring

New controls contain one blank numeric row, with no threshold, unit, currency, approver, or evidence defaults. Add or remove parameter rows, edit the control name and description, and optionally choose an owner and evidence requirements. Each row has a stable ID and an editable parameter name.

| Value type | Rules | Threshold value | Measurement |
| --- | --- | --- | --- |
| Number | `<`, `>`, `=`, `<>`, `≤`, `≥` | Decimal string, including zero and negative values | UNECE unit or Currency |
| Date | `<`, `>`, `=`, `<>`, `≤`, `≥` | Calendar date, `YYYY-MM-DD` | None |
| Text | `=`, `<>` | Exact text | None |
| Yes / No | `=`, `<>` | Boolean | None |
| Allowed-value list | In list, Not in list | Unique text entries, one per line | None |

Numeric rows provide a searchable unit list. Currency reveals a separate ISO 4217 selector. Changing units preserves the threshold and clears the currency selection; changing value type clears incompatible values and measurement fields. Unit selection never converts the value.

Incomplete drafts can be saved and exported. Publication requires a control name and at least one complete, valid parameter. Errors appear next to the corresponding fields. Published definitions are read-only; changing one requires creating the next version. Process editing permissions and control authorisation continue to apply.

The bottom of each selected control has a separate **Remove from this step** area. **Remove control** opens a destructive confirmation that names the control, explains that its definition, governance data and scoped instances will be detached, and offers **Keep control** as the safe default. Removal applies to both draft and published controls, respects control-editing permission, is captured in canvas history, and removes the control from subsequent diagram exports.

## Contract and matching

New definitions use `costruct.control-definition.v2`, with `controlType: parameter_rules`, `name`, `purpose`, `match: all | any`, and `parameters`. Each parameter contains `id`, `name`, `valueType`, `operator`, `value`, `unitCode`, and `currencyCode`. Numeric thresholds are strings so that JSON storage and comparisons retain decimal precision. Other values are strings, booleans, or arrays of strings. Draft empty values may be null. Dates represent calendar dates without time zones.

Definitions retain their stable control key, version, BPMN process/version/element identity, evidence and ownership requirements, publication state and date, and deterministic SHA-256 digest. Unknown fields, executable expressions, duplicate row IDs, and unsupported contracts are rejected. Publishing deep-freezes the result and verifies an existing published digest before accepting a re-publication.

The pure `matchesControl` helper accepts inputs keyed by parameter ID. Numeric inputs have the shape `{ value: decimalString, unitCode, currencyCode? }`; their unit and currency must match the row exactly. Other inputs are strings or booleans. Numbers use exact decimal comparisons; dates compare calendar days; text and list matching are case-sensitive; booleans are not coerced. Missing values and incompatible inputs return false for that row, including `<>` and Not in list. The helper does not execute workflow actions.

## Scoped control instances

A published generic definition can have design-time control instances. The default remains unchanged; each instance pins the definition key, version, digest and parameter snapshot, then records only explicit value, unit or currency overrides. An instance requires at least one override and at least one named scope. Scope can combine multiple geographic regions with an optional client and engagement. **Global** is an explicit geographic scope and is mutually exclusive with named regions. Effective-from and effective-to dates are optional.

The Controls panel reveals scope and override fields only after **Add control instance** is selected. Instances remain pinned when a newer default is published and show **Update available** until a user reviews and rebases them. Overrides whose parameter was removed or changed type must be removed before rebasing. This is governance authoring only: instances do not select themselves for transactions or execute workflow actions.

Instances use `costruct.control-instance.v1`, live inside the existing BPMN control envelope, and are also emitted in a dedicated `controlInstances` BPMN extension so definition-only interchange retains them. Existing controls and imported governance-release markers remain readable without conversion.

## Compatibility and serialization

The v1 contract remains readable through the isolated legacy module. Opening a v1 control creates an in-memory editor projection without writing it. Its threshold is converted from the original integer hundredths into an exact decimal string, with its boundary and currency preserved. Saving a draft writes v2, retaining the complete original v1 definition in `legacyDefinition`, including removed scope and routing fields. Published v1 records stay read-only until a new version is created; downloads of an unchanged published record retain its original contract and digest. Descriptive controls can acquire generic parameter rows without replacing their existing metadata.

Canonical JSON preserves both contract versions. The existing BPMN extension serializer emits separate `controlDefinitions` blocks labelled with their actual contracts, including mixed-version exports. The compatibility importer reads both full control envelopes and definition-only blocks without duplicating controls. Existing `bpmn_financial_controls` storage keys and `financialControls` extension names remain compatibility identifiers; they impose no finance-specific authoring rules. The server-owned canonical BPMN import/export path is unchanged.

## Bundled standards data

`frontend/src/canvas/data/controlUnits.json` contains 1,813 UNECE units: Recommendation 20 Revision 17 (2021), Annex I, published by UN/CEFACT, supplemented with business measures from OpenPeppol's Recommendation 20 catalogue (labelled Revision 11e). Recommendation 21 package codes are excluded. Names and available symbols come from the source data. Currency is an application selector, not an invented UNECE code. Source URLs, revisions, retrieval date and attribution are stored alongside the catalogue.

`controlCurrencies.json` contains SIX's ISO 4217 List One, published 2026-01-01 and retrieved 2026-09-14, including currency names, alphabetic codes and minor-unit metadata. Generic values do not assume two decimal places. Both catalogues are loaded with the Controls panel and bundled for offline use; updates should replace the snapshots from their recorded sources, regenerate the code arrays in `controlCodes.json` from their unit/currency codes, and rerun catalogue, comparison, UI, and serialization tests.
