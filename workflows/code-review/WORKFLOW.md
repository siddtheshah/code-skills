---
name: code-review
description: Two-phase autonomous code review workflow with mandatory human intent approval gate, weak-subagent fact collection, and strong-agent ADR/competitive review.
layer: workflow
version: 1
skills:
  - github-pr-state
  - intent-extraction
  - impact-fact-collection
  - claim-audit
  - context-discovery
  - competitive-review
subagent_tiers:
  coordinator: strong
  fact_collector: weak
  competitive_reviewer: strong
---

# Workflow: code-review

Autonomous two-phase code review workflow designed for GitHub Pull Requests via `gh` CLI, with an interactive local `git diff` fallback when invoked outside a PR.

## Subagent Setup & Harness Tier Mapping

| Role | Tier (`config.yaml`) | Responsibility | Skills Used | Parallelism |
| --- | --- | --- | --- | --- |
| `coordinator` | `strong` | State discovery, Phase 1 intent & exemption evaluation, per-file assignment, strict validation of Phase 2A fact reports, Phase 2B claim audit (when exempt), and Phase 2D publishing | [`github-pr-state`](../../skills/github-pr-state/SKILL.md), [`intent-extraction`](../../skills/intent-extraction/SKILL.md), [`claim-audit`](../../skills/claim-audit/SKILL.md) | Single |
| `fact_collector` | `weak` | Read-only extraction of observed actual behavior (`Assumptions`, `Storage Formats`, `Side Effects`) for one `assigned_file` (may explore other repo files for context, anchoring every finding to `assigned_file:line`) | [`impact-fact-collection`](../../skills/impact-fact-collection/SKILL.md) | Parallel fan-out (1 per changed file, up to `max_concurrent_fact_collectors`) |
| `competitive_reviewer` | `strong` | ADR/context discovery, actual-vs-intent reconciliation, new-code necessity falsification, and locked-intent comment filtering | [`context-discovery`](../../skills/context-discovery/SKILL.md), [`competitive-review`](../../skills/competitive-review/SKILL.md) | Single |

### Harness Mapping

- **Antigravity**: Run `coordinator` on the primary/strong model; invoke `fact_collector` subagents with `Model: "flash"` (or `flash_lite`) in read-only mode (`research` or read-only subagent); run `competitive_reviewer` on the primary/strong model (`inherit` or `pro`).
- **Codex**: Run `coordinator` and `competitive_reviewer` on the strong reasoning model; spawn per-file `fact_collector` worker tasks on the lightweight/fast tier (one `assigned_file` each, read-only exploration allowed).
- **Claude Code**: Run `coordinator` and `competitive_reviewer` on the primary strong model; spawn `fact_collector` subagents with the fast/weak model tier (`haiku`) and read-only tools.
- **Sequential Fallback**: If the active harness cannot spawn subagents, the single agent MUST still execute each `fact_collector` assignment strictly one `assigned_file` at a time using [`templates/fact-report.md`](templates/fact-report.md) without skipping or merging files before validation.

## State Machine

```text
uninitialized
   │  (Phase 1: extract intent, justification, evidence check, external-dependency & exemption check)
   ├── evidence_required == true && evidence_status == missing ──► awaiting_evidence ◄──┐
   │                                                                  │                 │
   │                                                                  ├── Still missing ──► exit
   │                                                                  └── Evidence added ─┘ (re-run Phase 1)
   │
   ├── human_gate_required == true ──► awaiting_intent_approval ◄───────────────┐
   │                                      │                                   │
   │                                      ├── No human response yet ──► exit  │
   │                                      ├── Head SHA drifted ──► Phase 1 ───┘
   │                                      ├── Human clarifies ──► lock/repost ┘
   │                                      └── Human approves intent ──┐
   │                                                                  ▼
   └── human_gate_required == false (exempt) ─────────────► in_progress_quality_review
                                                               │
                                   (Phase 2A weak fact collection -> Phase 2B claim audit)
                                                               │
                                   ├── exemption_verified == false ──► escalate to awaiting_intent_approval
                                   └── verified / human-approved ──► Phase 2C -> Phase 2D
                                                               │
                                                               ▼
                                                        review_complete
                                                           ├── Head SHA unchanged ──► exit (no-op)
                                                           └── Head SHA drifted ──► if intent changed -> Phase 1; else Phase 2
```

## Phase 0: Discovery & State Resolution

1. Load [`config.yaml`](../../config.yaml). Verify `code_review.gate_on_intent_by_default`, `code_review.exempt_no_structured_data_behavior_change`, `code_review.exempt_quality_latency_cost_optimization`, `code_review.require_human_gate_on_external_dependency_changes`, `code_review.require_claim_audit_on_exempt_prs`, `code_review.experimentation_is_valid_justification`, `code_review.require_verification_evidence`, and `code_review.exempt_evidence_for_flag_config_default_changes` are present.
2. Execute [`github-pr-state`](../../skills/github-pr-state/SKILL.md) to discover target PR(s) (or local `git diff <base_ref>...HEAD` in `local` mode), fetch metadata, diff, comments, reactions, and parse the latest state marker.
3. Dispatch based on `current_state`:
   - `uninitialized`: proceed to **Phase 1**.
   - `awaiting_evidence`:
     - Re-run Phase 1 evidence check over the latest PR metadata, comments, artifacts, and diff on `head_sha`.
     - If `evidence_required == true` and `evidence_status == missing` (and `head_sha_drifted` is `false`), exit cleanly without posting duplicate comments.
     - If matching evidence is now `present` (or no longer required), proceed through **Phase 1** to intent approval (`awaiting_intent_approval`) or exempt Phase 2.
   - `awaiting_intent_approval`:
     - If `head_sha_drifted` is `true`: re-run **Phase 1** on the new `head_sha`.
     - Else check `approval_signal`:
       - `pending`: exit cleanly without posting duplicate comments.
       - `revised`: incorporate the human's clarification into `intended_behavior`; if `intent_clarity` is now `clear` AND human agreed, proceed to **Phase 2**; otherwise post an updated Phase 1 summary and remain in `awaiting_intent_approval`.
       - `approved`: transition to `in_progress_quality_review` and execute **Phase 2**.
   - `in_progress_quality_review`:
     - If a prior run terminated mid-review, resume **Phase 2** using the anchored `intent_hash` (or re-run **Phase 1** if `head_sha_drifted` altered the intent).
   - `review_complete`:
     - If `head_sha_drifted` is `false`: exit cleanly (idempotent no-op).
     - If `head_sha_drifted` is `true`: run [`intent-extraction`](../../skills/intent-extraction/SKILL.md); if `intent_hash` changed, re-enter **Phase 1**; otherwise re-run **Phase 2** against the existing approved intent.

## Phase 1: Verification Evidence Gate, Intent Identification & Human Gate

1. Run [`intent-extraction`](../../skills/intent-extraction/SKILL.md) over PR metadata, linked issues, commit messages, ADR snippets, and diff overview.
2. **Blocking Verification Evidence Gate (Before Intent Approval)**:
   - When `code_review.require_verification_evidence == true`:
     - Pure **flag / config / default** changes are exempt (`evidence_required: false`, `evidence_status: not_required`) when `code_review.exempt_evidence_for_flag_config_default_changes == true`.
     - All other changes require verification evidence matching the change type:
       - Hard-verifiable logic/backend/bugfix/refactor changes: `automated_tests` (tests are sufficient).
       - Less hard-verifiable visual/UI/interactive changes: `screenshots_or_artifacts` (screenshots or visual artifacts required).
       - Mixed changes: `tests_and_screenshots`.
     - **Hard Blocking Rule**: If `evidence_required == true` and `evidence_status == missing`, the PR **CANNOT** advance to `awaiting_intent_approval` (or Phase 2). Render [`templates/evidence-request.md`](templates/evidence-request.md) with marker:
       `<!-- code-skills:v1 workflow=code-review state=awaiting_evidence head_sha=<head_sha> intent_hash=<intent_hash> updated_at=<utc_iso> -->`
       Publish via [`github-pr-state`](../../skills/github-pr-state/SKILL.md) (or report in `local` mode) and **STOP**.
3. Evaluate human-gate requirement using `config.yaml` (`gate_on_intent_by_default`, `exempt_no_structured_data_behavior_change`, `exempt_quality_latency_cost_optimization`, `require_human_gate_on_external_dependency_changes`, `require_claim_audit_on_exempt_prs`):
   - **Mandatory Human Gate Triggers (`human_gate_required: true`)**:
     - ANY behavior change involving **external dependencies** (`has_external_dependency_behavior_change: true`) — behavior changes involving external dependencies ALWAYS require human review, even if no structured data behavior changes or the PR is an optimization.
     - Any structured data behavior change (`exemption_category: none`).
     - `intent_clarity == unclear` or `justification_status == missing`.
   - **Exempt Fast-Path (`human_gate_required: false`)**:
     - Permitted ONLY when `intent_clarity == clear` AND `justification_status == found` AND `has_external_dependency_behavior_change == false` AND `exemption_category` is either `no_structured_data_behavior_change` or `quality_latency_cost_optimization`.
     - **Exempt PRs MUST still undergo mandatory Claim Audit & Verification in Sub-phase 2B.**
   - **Justification Rule**: **Experimentation is a valid justification** (`justification_type: experimentation`) and MUST NOT be flagged as missing when documented. If `justification_status == missing`, flag this prominently at the top of the summary.
4. **Branching**:
   - If `human_gate_required == true`:
     - Render [`templates/intent-summary.md`](templates/intent-summary.md) with marker:
       `<!-- code-skills:v1 workflow=code-review state=awaiting_intent_approval head_sha=<head_sha> intent_hash=<intent_hash> updated_at=<utc_iso> -->`
     - Publish via [`github-pr-state`](../../skills/github-pr-state/SKILL.md) (or prompt the human interactively in `local` mode) and **STOP**. Do NOT run Phase 2 until a human approves the intended behavior.
   - If `human_gate_required == false`:
     - Do NOT pause at `awaiting_intent_approval`; transition directly to `in_progress_quality_review` and execute **Phase 2** (including mandatory Sub-phase 2B Claim Audit).

## Phase 2: Full Quality Review

Only enter Phase 2 after human agreement on `approved_intent` OR when `human_gate_required == false` under a valid Phase 1 exemption subject to Sub-phase 2B verification.

### Sub-phase 2A: Actual Behavior Fact Collection (Weak Subagents)

1. Enumerate all changed files in the diff and dispatch one `fact_collector` (`weak` tier) subagent per changed file (`assigned_file`), running in parallel up to `code_review.max_concurrent_fact_collectors` concurrent subagents using [`impact-fact-collection`](../../skills/impact-fact-collection/SKILL.md) and [`templates/fact-report.md`](templates/fact-report.md).
2. Each subagent MUST:
   - Inspect ONLY observed actual code changes (`before -> after`), never trusting the PR description.
   - Explore other files in the repository (read-only) whenever needed to trace callers, callees, schemas, config loaders, or re-import paths.
   - Anchor EVERY emitted finding to its `assigned_file:line` (explored files may be cited only as supporting evidence for an `assigned_file` finding, never as standalone unanchored findings).
   - Check all 3 mandatory categories: `Assumptions`, `Storage Formats`, `Side Effects`.
   - Classify every finding as exactly one of: `Upstream`, `Downstream`, or `Upstream/Downstream`.
   - Classify any change involving storing/persisting/serializing data for a process that re-imports/reloads/reads it back as **`Upstream/Downstream`**.
   - Cite exact `file:line` for every finding.
3. **Coordinator Validation Gate**: Inspect every returned `fact_report`. If any report omits a category, omits `file:line`, anchors any finding outside its `assigned_file`, uses an invalid classification label, or misclassifies a storage + re-import change, reject that report and re-run that `assigned_file` (or escalate if it fails twice). Merge all validated reports into the unified **Actual Behavior Fact Dossier**.

### Sub-phase 2B: Claim Audit & Exemption Verification (Mandatory for Exempt PRs)

When Phase 2 was entered via `human_gate_required == false`:

1. Run [`claim-audit`](../../skills/claim-audit/SKILL.md) over `exemption_category`, `claims_to_audit`, the validated Sub-phase 2A `fact_dossier`, `full_diff`, and `pr_metadata`.
2. Verify both exemption boundaries against ground-truth observed facts:
   - Confirm no actual structured data behavior change was introduced (or violated by optimization).
   - Confirm no actual behavior change involving external dependencies was introduced.
3. Audit and verify every quality, latency, cost, or no-change claim (`Verified` | `Unverified` | `Refuted`).
4. **Exemption Falsification Escalation Gate**: If `exemption_verified == false`, **ABORT** Sub-phase 2C/2D immediately, render [`templates/intent-summary.md`](templates/intent-summary.md) citing `exemption_falsification_evidence` (`file:line`), publish with `state=awaiting_intent_approval`, and **STOP** for human review.

*(For human-approved PRs, skip Sub-phase 2B and pass an empty `claim_audit_table` to Sub-phase 2C.)*

### Sub-phase 2C: Context Discovery & Competitive Review (Strong Agent)

1. Run [`context-discovery`](../../skills/context-discovery/SKILL.md) using `config.yaml` (`adr_paths`, `doc_paths`), touched files, and the Actual Behavior Fact Dossier to produce `adr_context_brief`.
2. Run [`competitive-review`](../../skills/competitive-review/SKILL.md) with `approved_intent`, `fact_dossier`, `adr_context_brief`, `full_diff`, and `claim_audit_table`:
   - Reconcile actual behavior facts against `approved_intent`.
   - Check ADRs and existing repo context for cleaner, lower-complexity alternatives that achieve the exact same approved behavior.
   - Enumerate **every piece of new code** introduced by the diff, state its implicit necessity assumption (*"a separate piece of new code was necessary to perform this behavior"*), and attempt to **falsify** that assumption.
   - Surface any `Unverified` or `Refuted` claims from `claim_audit_table`.
   - Apply the **Approved-Intent Alignment Filter**: every emitted comment MUST strictly follow the locked intended behavior.

### Sub-phase 2D: Publish Review & Mark Complete

1. Render the final review using [`templates/review-report.md`](templates/review-report.md) with marker:
   `<!-- code-skills:v1 workflow=code-review state=review_complete head_sha=<head_sha> intent_hash=<intent_hash> updated_at=<utc_iso> -->`
2. Publish via [`github-pr-state`](../../skills/github-pr-state/SKILL.md) (or output to chat in `local` mode).
