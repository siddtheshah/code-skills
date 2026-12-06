---
name: claim-audit
description: Audit and verify PR exemption eligibility (no structured data behavior change or quality/latency/cost-only optimization, with no external dependency behavior changes) and concrete PR claims against observed code facts.
layer: skill
inputs:
  - exemption_category
  - claims_to_audit
  - fact_dossier
  - full_diff
  - pr_metadata
outputs:
  - exemption_verified
  - exemption_falsification_evidence
  - claim_audit_table
---

# Skill: claim-audit

Audit and verify exemption eligibility and all claimed properties of PRs that propose bypassing the Phase 1 human gate.

## Procedure

### 1. Validate Inputs

- `exemption_category` MUST be one of:
  - `no_structured_data_behavior_change`
  - `quality_latency_cost_optimization`
  If `exemption_category` is `none` or unrecognized, fail loudly and stop immediately.
- `fact_dossier` MUST be non-empty and validated from [`impact-fact-collection`](../impact-fact-collection/SKILL.md).

### 2. Verify Exemption Against Ground-Truth Fact Dossier

Evaluate both exemption boundaries strictly against `fact_dossier` and `full_diff`:

1. **Structured Data Behavior Check**:
   - Inspect `fact_dossier` for any actual structured data behavior change (`Storage Formats`, schemas, serialization/deserialization, structured API/payload contracts, persisted state formats, or observable structured data outputs/transformations).
   - For `no_structured_data_behavior_change`: set `exemption_verified: false` if ANY structured data behavior change is observed.
   - For `quality_latency_cost_optimization`: set `exemption_verified: false` if external structured data behavior or contracts change rather than being strictly preserved.
2. **External Dependency Behavior Check (Hard Disqualifier)**:
   - Inspect `fact_dossier` and `full_diff` for ANY behavior change involving external dependencies:
     - Adding, removing, or upgrading third-party packages, manifests, or lockfiles.
     - Adding or modifying external API, HTTP/RPC, SDK, cloud service, database, or external CLI/process invocations.
     - Modifying external dependency contracts, authentication, timeouts/retries against external services, or failure modes.
   - If ANY external dependency behavior change is observed, set `exemption_verified: false` regardless of optimization or non-structured-data claims.
3. **Escalation Payload on Falsification**:
   - Whenever `exemption_verified == false`, populate `exemption_falsification_evidence` with exact `file:line` citations from `fact_dossier` and `full_diff` so the workflow immediately escalates to `awaiting_intent_approval` for human review.

### 3. Audit & Verify Every Claim (`claims_to_audit`)

Inspect `full_diff`, unit/integration/eval tests, benchmarks, profiling/cost data, and `fact_dossier` for every explicit or implicit claim (including `"no structured data behavior change"`, `"no external dependency behavior change"`, and any quality, latency, or cost claims).

Assign each claim **exact** verdict equal to one of:

- `Verified` — Directly proved by observed code mechanics, passing tests/evals, or reproducible benchmark/cost evidence in the PR.
- `Unverified` — Plausible from code inspection, but lacks concrete measurement, benchmark, or test evidence proving the claimed quality/latency/cost effect (MUST be flagged in the review).
- `Refuted` — Observed code or facts contradict the claim (MUST be flagged as a blocking finding; if it refutes exemption eligibility, set `exemption_verified: false`).

Record exact `file:line` or PR test/benchmark evidence for every row in `claim_audit_table`.

## Output Validation Rules

- Never set `exemption_verified: true` when any `file:line` evidence shows a structured data behavior change or an external dependency behavior change.
- Every row in `claim_audit_table` MUST carry an exact verdict (`Verified`, `Unverified`, or `Refuted`) and concrete evidence.
