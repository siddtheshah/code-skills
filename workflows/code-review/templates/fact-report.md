# Fact Collection Report — Assigned File `{{ASSIGNED_FILE}}`

- **Assigned File**: `{{ASSIGNED_FILE}}`
- **Explored Supporting Files**: {{EXPLORED_FILES}} *(read-only files consulted to verify upstream/downstream impact, or `None`)*
- **Verification Status**: All 3 mandatory categories (`Assumptions`, `Storage Formats`, `Side Effects`) inspected over actual diff and cross-file context.

## Observed Actual Behavior Changes

{{OBSERVED_BEHAVIOR_SUMMARY}}

## Structured Fact Table

> You may explore other files in the repository, but every row MUST be anchored to `{{ASSIGNED_FILE}}:<line>`.
> Every item MUST belong to `Assumption` | `Storage Format` | `Side Effect` and carry exact classification `Upstream` | `Downstream` | `Upstream/Downstream`.
> Any change involving storing/persisting/serializing data for a process that re-imports/reloads it MUST be classified as `Upstream/Downstream`.

| ID | Category | Classification | Anchor Location (`assigned_file:line`) | Supporting Evidence (`explored file:line`) | Mechanism (`before -> after`) & Rationale |
| --- | --- | --- | --- | --- | --- |
| {{FACT_ID}} | {{CATEGORY}} | {{CLASSIFICATION}} | {{ANCHOR_FILE_LINE}} | {{SUPPORTING_EVIDENCE}} | {{MECHANISM_AND_RATIONALE}} |

## Category Coverage Confirmation

- **Assumptions**: {{ASSUMPTIONS_STATUS}} *(list fact IDs or `None observed (verified)`)*
- **Storage Formats**: {{STORAGE_FORMATS_STATUS}} *(list fact IDs or `None observed (verified)`)*
- **Side Effects**: {{SIDE_EFFECTS_STATUS}} *(list fact IDs or `None observed (verified)`)*
