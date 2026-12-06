<!-- code-skills:v1 workflow=auto-refactor state=awaiting_refactor_approval head_sha={{HEAD_SHA}} plan_hash={{PLAN_HASH}} updated_at={{UPDATED_AT}} -->

## Auto-Refactor Proposal — Phase 3: Assessment & Approval Gate

**Target Scope**: `{{TARGET_SCOPE}}`  
**Head SHA**: `{{HEAD_SHA}}`  
**Plan Hash**: `{{PLAN_HASH}}`  
**Excluded Noise Summary**: {{EXCLUDED_NOISE_SUMMARY}}

> [!IMPORTANT]
> Code edits are paused pending human approval of the refactoring plan below.
> Any behavioral changes (such as replacing silent fallbacks with explicit `startup` or `static` errors for genuine user/configuration errors) are called out explicitly in **Contract Delta**.

### 1. Co-Change Clusters Summary

| Cluster ID | Cluster Files | Co-Change Commits | Max Confidence (%) | Jaccard (%) |
| --- | --- | --- | --- | --- |
| {{CLUSTER_ID}} | {{CLUSTER_FILES}} | {{CO_CHANGE_COUNT}} | {{MAX_CONFIDENCE_PCT}} | {{JACCARD_PCT}} |

### 2. Diffused Responsibilities Identified

{{DIFFUSED_RESPONSIBILITIES_SUMMARY}}

### 3. Validation Delegation Audit (`static` -> `startup` -> `runtime`)

> System-correctness checks are delegated in strict priority order: `static` first, then `startup`, then `runtime`.
> Server-lifetime object construction fallbacks MUST NOT be delegated to callers — validate and throw during `startup` instead when the failure is a `genuine_user_error` or `internal_invariant_violation`.

| Responsibility ID | Current Stage | Target Stage | Failure Source | Server-Lifetime Caller Fallback? | Caller Fallback Locations (`file:line`) | Contract Delta |
| --- | --- | --- | --- | --- | --- | --- |
| {{RESPONSIBILITY_ID}} | {{CURRENT_STAGE}} | {{TARGET_STAGE}} | {{FAILURE_SOURCE}} | {{SERVER_LIFETIME_CALLER_FALLBACK}} | {{CALLER_FALLBACK_LOCATIONS}} | {{CONTRACT_DELTA}} |

### 4. Consolidation & Grouping Eligibility Table

| Responsibility ID | Category | Verdict (`Consolidate` / `Group` / `Shift-Left & Delete` / `Defer`) | 5-Criteria Justification (`file:line`) |
| --- | --- | --- | --- |
| {{RESPONSIBILITY_ID}} | {{RESPONSIBILITY_CATEGORY}} | {{VERDICT}} | {{ELIGIBILITY_JUSTIFICATION}} |

### 5. Prioritized Refactoring Plan

| Item ID | Verdict | Target Files | Responsibilities Consolidated / Eliminated | Contract Delta | Verification Commands |
| --- | --- | --- | --- | --- | --- |
| {{ITEM_ID}} | {{VERDICT}} | {{TARGET_FILES}} | {{CONCRETE_STEPS}} | {{CONTRACT_DELTA}} | {{VERIFICATION_COMMANDS}} |

---

### How to Proceed

- To approve the entire plan and begin execution, reply with: `/approve-refactor`, `LGTM refactor`, or `refactor approved`.
- To approve only specific items, reply with: `/approve-refactor R1 R2` (listing the approved Item IDs).
- To narrow scope or reject an item's contract change, reply with the adjustments and the workflow will re-assess before editing any files.
