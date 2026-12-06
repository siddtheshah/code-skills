---
name: consolidation-assessment
description: Assess diffused responsibilities from co-change clusters and validation-delegation findings for consolidation, grouping, shift-left deletion, or deferral, and emit a prioritized refactoring plan.
layer: skill
inputs:
  - responsibility_dossier
  - delegation_audit_findings
  - adr_context_brief
  - config
outputs:
  - eligibility_assessments
  - refactoring_plan
---

# Skill: consolidation-assessment

Evaluate every diffused responsibility across `responsibility_dossier` and `delegation_audit_findings` to determine whether it is eligible for **Consolidate**, **Group**, **Shift-Left & Delete**, or **Defer**, and produce a prioritized, verifiable `refactoring_plan`.

## Precondition Validation (Fail Loudly)

- Verify `responsibility_dossier`, `delegation_audit_findings`, and `config.auto_refactor` are present and valid.
- Verify `config.auto_refactor.validation_priority_order` equals `["static", "startup", "runtime"]`. If missing or reordered, fail loudly and stop.

## Eligibility Verdicts (Exact Taxonomy)

Assign **exact** one verdict per responsibility (or coherent group of responsibilities):

1. **`Consolidate`**:
   - Merge diffused logic (shared schema/parsing, duplicated domain/config logic, or synchronized control flow) into a single authoritative module/owner so future changes localize to one file.
   - Eligible ONLY when the co-changing pieces share one cohesive reason to change and consolidation reduces cross-file coupling without creating a god-module.
2. **`Group`**:
   - Co-locate tightly coupled but legitimately distinct sub-responsibilities behind a single cohesive package/module boundary or facade when over-merging them into one function/class would obscure clear sub-roles, while keeping callers interacting with one boundary.
3. **`Shift-Left & Delete`**:
   - Eliminate diffused correctness checks, defensive fallbacks, and caller-delegated server-lifetime construction fallbacks by moving validation to `static` first, `startup` second (throwing explicit errors on failure), or `runtime` only when strictly dynamic — deleting internal fallback code for `genuine_user_error` and `internal_invariant_violation`.
4. **`Defer`**:
   - Keep separate (do not refactor). Mandatory when:
     - The co-change is `Incidental Co-Modification` (such as source + unit test file pairs, or unrelated features bundled in historical commits).
     - `adr_context_brief` documents an intentional architectural boundary requiring separation.
     - Consolidation would combine unrelated axes of change or weaken `legitimate_operational_condition` resilience.

## Mandatory 5-Criteria Eligibility Evaluation

Score/evaluate every candidate against all five criteria:
1. **Causal Cohesion**: Do the files change together for *one* underlying reason, rather than incidental test pairing or bundled feature commits?
2. **Responsibility Reduction**: Does the change strictly reduce total diffused responsibilities (fewer places to update, fewer fallback branches, fewer correctness-check sites)?
3. **ADR & Boundary Compliance**: Does the target structure align with `adr_context_brief` constraints and existing repository primitives?
4. **Blast Radius & Reversibility**: Can the refactoring be executed cleanly in bounded steps with existing tests/checks verifying behavior?
5. **Error-Contract Clarity**: For any `Shift-Left & Delete` or startup-throw change, is the `contract_delta` explicit (no silent swallowing of `genuine_user_error`, and no unhandled crash on `legitimate_operational_condition`)?

## Output Schema

1. `eligibility_assessments`: Table/records covering EVERY responsibility from `responsibility_dossier`, citing `responsibility_id`, `cluster_id`, `category`, `verdict` (`Consolidate` | `Group` | `Shift-Left & Delete` | `Defer`), 5-criteria evaluation summary, and justification (`file:line`).
2. `refactoring_plan`: Ordered list of actionable items (`R1`, `R2`, ...) excluding `Defer` items, ordering **`Shift-Left & Delete`** before **`Consolidate`** / **`Group`** when they touch overlapping files so dead fallback branches are removed before merging modules. Each item MUST specify:
   - `item_id` (`R1`, `R2`, ...)
   - `verdict` (`Shift-Left & Delete` | `Consolidate` | `Group`)
   - `source_clusters` and `responsibility_ids`
   - `target_files` (files to modify, add, or remove)
   - `concrete_steps` (exact functions/classes/checks moved, consolidated, grouped, or deleted)
   - `contract_delta` (explicit callout of any error/startup/static contract change, or `"Behavior-preserving internal consolidation"`)
   - `verification_commands` (static checks, startup/init checks, and unit tests to run after executing the item)
   - `plan_hash`: first 12 hex characters of the SHA-256 digest of the canonicalized `refactoring_plan` items (`item_id`, `verdict`, `target_files`, `contract_delta`).
