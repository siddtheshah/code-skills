---
name: auto-refactor
description: Co-change driven autonomous refactoring workflow that mines diffused responsibilities, enforces static -> startup -> runtime validation delegation, assesses consolidation/grouping eligibility, and gates execution on human approval.
layer: workflow
version: 1
skills:
  - git-workflow-state
  - co-change-mining
  - responsibility-extraction
  - validation-delegation-audit
  - context-discovery
  - consolidation-assessment
subagent_tiers:
  coordinator: strong
  cluster_analyzer: weak
  refactor_architect: strong
  refactor_executor: strong
---

# Workflow: auto-refactor

Autonomous refactoring workflow grounded in two core principles:
1. **Co-Change Mining -> Diffused Responsibilities -> Consolidation/Grouping Eligibility**: Mine commit history for co-occurring file modifications to expose diffused responsibilities, then evaluate each responsibility's eligibility for `Consolidate`, `Group`, `Shift-Left & Delete`, or `Defer`.
2. **Validation Delegation Hierarchy (`static` -> `startup` -> `runtime`) & Fail-Fast Responsibility Reduction**: Delegate system-correctness checking responsibilities to `static` first, `startup` second, and `runtime` last. Never delegate server-lifetime object construction fallbacks to callers — validate and throw errors during `startup` instead. Throwing explicit errors eliminates internal fallback responsibility whenever the failure is a genuine user/configuration error or internal invariant violation.

## Periodic Execution Wrapper & Inter-Workflow State Boundary

When `auto-refactor` runs periodically (cron, CI schedule, or recurring harness loop), wrap the invocation with [`scripts/run_periodic.py`](scripts/run_periodic.py) (or invoke [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) directly in Phase 0).

- **Skip-Until-Code-Change Rule (`auto_refactor.periodic_skip_if_no_findings_until_code_change`):** If the previous completed run for `(workflow="auto-refactor", target_scope)` pushed no findings (`outcome: "no_findings"`, `findings_pushed: false`), subsequent periodic triggers skip as zero-LLM no-ops unless non-excluded code changes (`exclude_path_patterns`) were committed in `target_scope` since `last_run_head_sha`.
- **Inter-Workflow Committed State vs. Intra-Workflow State ([ADR-0002](../../docs/adr/0002-committed-inter-workflow-state-and-periodic-gating.md)):**
  - **Committed Git-ref state (`workflow_state.git_ref`) MUST hold inter-workflow state ONLY** — completed-run outcome boundaries (`no_findings` vs. `findings_pushed`, `last_run_head_sha`, `target_scope`, `recorded_at`, `summary`) synced via [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md).
  - **Intra-workflow state MUST NEVER be committed to `workflow_state.git_ref`** — mid-run phases (`awaiting_refactor_approval`, `in_progress_refactor`, `refactor_complete`), `plan_hash`, human approval signals, and subagent dossiers remain strictly in PR comment markers or the active local session.

## Subagent Setup & Harness Tier Mapping

| Role | Tier (`config.yaml`) | Responsibility | Skills Used | Parallelism |
| --- | --- | --- | --- | --- |
| `coordinator` | `strong` | Config validation, Phase 0 periodic inter-workflow gate, Phase 1 co-change mining, Phase 2A cluster dispatch & dossier validation, Phase 3 proposal publication & approval resolution, Phase 4 step orchestration & terminal inter-workflow outcome recording | [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md), [`co-change-mining`](../../skills/co-change-mining/SKILL.md) | Single |
| `cluster_analyzer` | `weak` | Read-only observational extraction of diffused responsibilities & correctness checks for one `cluster_id` (exploring callers/callees/diffs as needed, citing `file:line` and `commit_sha`) | [`responsibility-extraction`](../../skills/responsibility-extraction/SKILL.md) | Parallel fan-out (1 per `cluster_id`, up to `max_concurrent_cluster_analyzers`) |
| `refactor_architect` | `strong` | ADR/context discovery, `static` -> `startup` -> `runtime` delegation audit, and consolidation/grouping eligibility assessment | [`context-discovery`](../../skills/context-discovery/SKILL.md), [`validation-delegation-audit`](../../skills/validation-delegation-audit/SKILL.md), [`consolidation-assessment`](../../skills/consolidation-assessment/SKILL.md) | Single |
| `refactor_executor` | `strong` | Execute approved refactoring items (`R1`, `R2`, ...) in dependency order, running static checks, startup checks, and unit tests after each item | — | Single |

### Harness Mapping

- **Antigravity**: Run `coordinator`, `refactor_architect`, and `refactor_executor` on the primary/strong model (`inherit` or `pro`); invoke `cluster_analyzer` subagents with `Model: "flash"` (or `flash_lite`) in read-only mode (`research` or read-only subagent).
- **Codex**: Run `coordinator`, `refactor_architect`, and `refactor_executor` on the strong reasoning model; spawn per-cluster `cluster_analyzer` worker tasks on the lightweight/fast tier (one `cluster_id` each, read-only exploration allowed).
- **Claude Code**: Run `coordinator`, `refactor_architect`, and `refactor_executor` on the primary strong model; spawn `cluster_analyzer` subagents with the fast/weak model tier (`haiku`) and read-only tools.
- **Sequential Fallback**: If the active harness cannot spawn subagents, the single agent MUST execute each `cluster_analyzer` assignment strictly one `cluster_id` at a time using [`templates/cluster-dossier.md`](templates/cluster-dossier.md) without skipping or merging clusters before Coordinator Validation.

## State Machine

```text
uninitialized
   │  (Phase 0: inter-workflow periodic gate via git-workflow-state)
   ├── periodic_skip_if_no_findings_until_code_change && previous == no_findings && no code change in scope ──► exit (no-op skip)
   │
   ▼  (Phase 1 co-change mining -> Phase 2A/2B analysis -> Phase 3 eligibility & plan)
   ├── zero qualifying clusters or all Defer ──► record inter-workflow outcome=no_findings ──► exit cleanly
   └── refactoring_plan non-empty
          ├── require_human_approval_before_edits == true ──► awaiting_refactor_approval ◄───┐
          │       (record inter-workflow outcome=findings_pushed on proposal)   │            │
          │                                                      ├── No approval yet ──► exit│
          │                                                      ├── Head SHA drifted ──► re-run Phases 1-3
          │                                                      ├── Human revises scope ──┘
          │                                                      └── Human approves (all or selected R# items) ──┐
          │                                                                                                       ▼
          └── require_human_approval_before_edits == false ───────────────────────────────────────────► in_progress_refactor
                                                                                                                  │
                                                                                          (Phase 4 execute approved R# + verify)
                                                                                                                  │
                                                                                                                  ▼
                                                                                                           refactor_complete
                                                                                         (record inter-workflow outcome=findings_pushed)
```

## Phase 0: Discovery, Periodic Gate & Config Validation

1. Load [`config.yaml`](../../config.yaml). Verify all `workflow_state.*` and `auto_refactor.*` fields are present and valid:
   - `workflow_state.git_ref`, `workflow_state.remote`, `workflow_state.sync_with_remote`
   - `history_commit_limit`, `min_co_change_commits`, `min_co_change_confidence_pct`, `max_files_per_commit`, `exclude_path_patterns`, `max_concurrent_cluster_analyzers`
   - `validation_priority_order` equals `["static", "startup", "runtime"]`
   - `prefer_startup_throw_over_caller_fallback` (`true` | `false`)
   - `require_human_approval_before_edits` (`true` | `false`)
   - `periodic_skip_if_no_findings_until_code_change` (`true` | `false`)
   - `subagent_tiers` (`coordinator`, `cluster_analyzer`, `refactor_architect`, `refactor_executor`)
   If any field is missing or invalid, fail loudly and stop immediately.
2. Determine `repo_root`, `target_scope` (default `.` unless narrowed by the task prompt), and current `head_sha` (`git rev-parse HEAD`).
3. If resuming from an existing intra-workflow PR comment / local session marker (`awaiting_refactor_approval` or `refactor_complete`):
   - Parse `<!-- code-skills:v1 workflow=auto-refactor state=<state> head_sha=<head_sha> plan_hash=<plan_hash> updated_at=<utc_iso> -->`.
   - Note: These intra-workflow markers belong strictly to the PR comment or local session and MUST NOT be written to `workflow_state.git_ref`.
   - If `state == awaiting_refactor_approval`:
     - If current `head_sha` differs from marker `head_sha`, re-run **Phases 1–3** against the new `head_sha`.
     - If human approval arrived (`/approve-refactor`, `/approve-refactor R1 R2`, `LGTM refactor`, or `refactor approved`), lock the approved item set and transition to **Phase 4** (`in_progress_refactor`).
     - If pending without response, stop cleanly.
   - If `state == refactor_complete` and `head_sha` is unchanged, exit cleanly (idempotent no-op).
4. Otherwise (fresh or periodic invocation), if `auto_refactor.periodic_skip_if_no_findings_until_code_change == true`:
   - Execute [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) (`should-run` for `workflow=auto-refactor` and `target_scope`, unless already checked by [`scripts/run_periodic.py`](scripts/run_periodic.py)).
   - If `should_run == false`, report the skip reason (`head_unchanged_since_no_findings` or `no_code_changes_in_scope_since_no_findings`) and **STOP** cleanly without invoking Phase 1.

## Phase 1: Co-Change Mining

1. Execute [`co-change-mining`](../../skills/co-change-mining/SKILL.md) over `repo_root`, `config`, and `target_scope`.
2. Inspect `co_change_clusters`, `co_change_metrics`, and `excluded_noise_commits`.
3. If `co_change_clusters` is empty under the configured thresholds, record inter-workflow state via [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) (`outcome=no_findings`, `findings_pushed=false` — or write `CODE_SKILLS_RESULT_FILE` when wrapped by [`scripts/run_periodic.py`](scripts/run_periodic.py)), report `co_change_metrics` and `excluded_noise_commits` transparently, and **STOP** cleanly without inventing speculative refactors.

## Phase 2: Responsibility Analysis & Validation Delegation Audit

### Sub-phase 2A: Cluster Responsibility Extraction (Weak Subagents)

1. Dispatch one `cluster_analyzer` (`weak` tier) subagent per `cluster_id` in `co_change_clusters`, up to `auto_refactor.max_concurrent_cluster_analyzers` concurrent subagents, using [`responsibility-extraction`](../../skills/responsibility-extraction/SKILL.md) and [`templates/cluster-dossier.md`](templates/cluster-dossier.md).
2. Each subagent MUST inspect actual source files in `cluster_files` and git diffs in `co_change_commits`, trace callers/callees across `repo_root` when checking server-lifetime construction fallbacks, and cite exact `file:line` and `commit_sha` evidence.
3. **Coordinator Validation Gate**: Validate every returned `responsibility_dossier`. Reject and re-run any dossier that omits a `cluster_files` member, lacks `file:line` or `commit_sha`, uses an invalid responsibility category, or omits `enforcement_stage` / `caller_fallback_present` on a `System-Correctness Check / Fallback` entry (escalate if it fails twice). Merge validated dossiers into the unified `responsibility_dossier`.

### Sub-phase 2B: Context Discovery & Validation Delegation Audit (Strong Agent)

1. Run [`context-discovery`](../../skills/context-discovery/SKILL.md) using `config.yaml` (`adr_paths`, `doc_paths`), the union of `cluster_files` as `touched_files`, and the merged `responsibility_dossier` as `fact_dossier` to produce `adr_context_brief`.
2. Run [`validation-delegation-audit`](../../skills/validation-delegation-audit/SKILL.md) over `responsibility_dossier`, `adr_context_brief`, and `repo_root`:
   - Enforce strict priority order: **`static` -> `startup` -> `runtime`**.
   - Prohibit delegating fallbacks on server-lifetime object construction to callers (validate and throw during `startup` instead when `prefer_startup_throw_over_caller_fallback == true`).
   - Classify `failure_source` strictly (`genuine_user_error` | `internal_invariant_violation` | `legitimate_operational_condition`) and allow fail-fast error replacement ONLY for `genuine_user_error` and `internal_invariant_violation`.

## Phase 3: Consolidation Eligibility Assessment & Human Approval Gate

1. Run [`consolidation-assessment`](../../skills/consolidation-assessment/SKILL.md) over `responsibility_dossier`, `delegation_audit_findings`, `adr_context_brief`, and `config` to produce `eligibility_assessments` (`Consolidate` | `Group` | `Shift-Left & Delete` | `Defer`) and prioritized `refactoring_plan` with `plan_hash`.
2. If all items received verdict `Defer` (empty `refactoring_plan`), record inter-workflow state (`outcome=no_findings`, `findings_pushed=false`) via [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) (or `CODE_SKILLS_RESULT_FILE`), publish the assessment summary explaining why no refactor is warranted, and **STOP** cleanly.
3. Render [`templates/refactor-proposal.md`](templates/refactor-proposal.md) with marker:
   `<!-- code-skills:v1 workflow=auto-refactor state=awaiting_refactor_approval head_sha=<head_sha> plan_hash=<plan_hash> updated_at=<utc_iso> -->`
4. **Human Approval Gate**:
   - If `auto_refactor.require_human_approval_before_edits == true`: publish/present the proposal (highlighting every `contract_delta` and deferred item), record inter-workflow state (`outcome=findings_pushed`, `findings_pushed=true`) via [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) (or `CODE_SKILLS_RESULT_FILE`) — keeping the intra-workflow `awaiting_refactor_approval` marker strictly on the PR/session, never in `workflow_state.git_ref` — and **STOP**. Do NOT modify code until a human approves all or a subset of plan items (`R1`, `R2`, ...).
   - Only when `auto_refactor.require_human_approval_before_edits == false` may the workflow transition directly to **Phase 4**.

## Phase 4: Approved Refactor Execution & Verification

1. Verify locked `plan_hash` and approved item IDs (`R#`). Never execute `Defer` or unapproved items.
2. Execute approved items in plan order (running `Shift-Left & Delete` before `Consolidate` / `Group` on overlapping files):
   - **Never add `try-catch` statements to evade legitimate failure scenarios.**
   - For `Shift-Left & Delete`: enforce via `static` types/validators first; otherwise validate at `startup` / construction and throw explicit errors for `genuine_user_error` or `internal_invariant_violation`, then delete dead internal fallback branches and caller fallback checks.
   - For `Consolidate` / `Group`: merge or co-locate cohesive diffused responsibilities cleanly without altering intended behavior outside approved `contract_delta`.
3. **Per-Item Verification Gate**: After EACH executed item, run applicable static checks, startup/initialization checks, and the repository's unit test suite. If any check fails twice, stop immediately and escalate with the exact failing command and output. (**Errored or failed runs MUST NOT record `outcome=no_findings`.**)
4. Render [`templates/refactor-report.md`](templates/refactor-report.md) with marker:
   `<!-- code-skills:v1 workflow=auto-refactor state=refactor_complete head_sha=<head_sha> plan_hash=<plan_hash> updated_at=<utc_iso> -->`
   record inter-workflow state (`outcome=findings_pushed`, `findings_pushed=true`) via [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) (or `CODE_SKILLS_RESULT_FILE`), and present the completed report (recommending `code-review` on the resulting diff if a PR/review pass is desired).
