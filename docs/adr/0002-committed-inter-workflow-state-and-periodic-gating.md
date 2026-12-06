# ADR-0002: Committed Inter-Workflow State on a Dedicated Git Ref and Periodic Trigger Gating

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

[ADR-0001](0001-github-repo-adoption-and-agent-coordination.md) establishes stateless PR-backed state via hidden HTML comments (`code-skills:v1`) for pull-request workflows (`code-review`) and interactive local diff sessions. However, repository-wide periodic workflows such as `auto-refactor` operate across scheduled runs, ephemeral CI runners, and fresh checkouts where no pull request exists when nothing actionable is found.

When an `auto-refactor` run inspects a commit and pushes no findings (because `co_change_clusters` is empty or every candidate responsibility is `Defer`), no branch, commit, or pull request is created on the target codebase. Without portable committed state across checkouts:

1. Every subsequent periodic trigger against the same repository wastes reasoning tokens re-mining history and re-auditing the identical commit `HEAD` (or non-code documentation/lockfile edits).
2. Local state files on a single machine (`.git/` scratch files, OS temp directories, or CI workspace caches) do not survive across ephemeral runners or transfer between developer/agent checkouts.
3. Committing mid-run workflow state onto code branches (`main`/`master`) pollutes code history and causes artificial co-change noise, while committing intra-workflow execution state into Git couples repository history to transient phase pauses and subagent intermediate artifacts.

We need a pure-Git, zero-dependency mechanism to persist portable state across repository checkouts while keeping a strict architectural boundary on **what** may be committed.

## Decision

We standardize a **committed inter-workflow state model** backed by a dedicated orphan Git ref (`workflow_state.git_ref`, defaulting to `refs/code-skills/state`) and paired with a two-surface periodic trigger gate for `auto-refactor`.

### 1. Strict Inter-Workflow vs. Intra-Workflow State Boundary

**Any committed state MUST be inter-workflow state only, never intra-workflow state.**

Committed state on `workflow_state.git_ref` captures only durable, completed-run boundary facts that downstream runs or independent workflows consume across checkouts. All in-flight orchestration state remains strictly intra-workflow and MUST NOT be committed to the Git state ref.

| Dimension | Committed Inter-Workflow State (`refs/code-skills/state`) | Uncommitted Intra-Workflow State (PR Comment Markers / Active Session) |
| --- | --- | --- |
| **Lifecycle scope** | Cross-run / cross-workflow boundaries after a run reaches a terminal outcome | Single workflow execution instance (mid-flight phases, approval pauses, retries) |
| **Allowed payload** | `schema_version`, `workflow`, `scope_key`, `target_scope`, `last_run_head_sha`, `outcome` (`no_findings` \| `findings_pushed`), `findings_pushed` (`bool`), `recorded_at` (UTC ISO-8601), `summary` | Current phase (`awaiting_intent_approval`, `awaiting_refactor_approval`, `in_progress_quality_review`, `in_progress_refactor`), `intent_hash`, `plan_hash`, human `approval_signal`, `fact_dossier`, `responsibility_dossier`, `refactoring_plan`, `pending_approval` |
| **Storage surface** | Dedicated Git ref (`workflow_state.git_ref`) via [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) | PR comment `code-skills:v1` hidden HTML markers via [`github-pr-state`](../../skills/github-pr-state/SKILL.md) or active local harness session per [ADR-0001](0001-github-repo-adoption-and-agent-coordination.md) |
| **Schema enforcement** | Explicitly rejects intra-workflow keys (`state`, `phase`, `plan_hash`, `intent_hash`, `approval_signal`, `fact_dossier`, `responsibility_dossier`, `refactoring_plan`, `pending_approval`) and fails loudly | Strictly validated by PR marker grammar (`parse_state_marker`, `parse_auto_refactor_state_marker`) and coordinator phase gates |

**Why this boundary is enforced:**

- **Checkpointing mid-run phases in Git creates stale lock-in and merge conflicts:** Concurrent or restarted runs on new commits would fight over ephemeral phase pointers (`awaiting_refactor_approval`, `in_progress_refactor`) and bloated subagent dossiers (`fact_dossier`, `responsibility_dossier`).
- **PR comments and local sessions already solve intra-workflow resumability:** Per ADR-0001, PR-scoped human gates and hash anchors live on the PR itself (or in the active developer session for local runs), cleanly separated from repository-level cross-run summaries.
- **Fail-loud schema enforcement prevents boundary drift:** Both [`skills/git-workflow-state/scripts/workflow_state.py`](../../skills/git-workflow-state/scripts/workflow_state.py) and [`workflows/auto-refactor/scripts/run_periodic.py`](../../workflows/auto-refactor/scripts/run_periodic.py) validate records against an explicit allowlist and explicitly reject any intra-workflow field.

### 2. Dedicated Git Ref Storage & Sync (`refs/code-skills/state`)

Inter-workflow state is stored as canonical JSON blobs at `workflows/<workflow>/<scope_key>.json` inside an orphan commit history pointed to by `workflow_state.git_ref` (`refs/code-skills/state` in [`config.yaml`](../../config.yaml)):

- **Zero Working-Tree or Code-Branch Mutation:** All reads use `git show` / `git cat-file` and all writes use Git plumbing (`read-tree` into a temporary non-existent `GIT_INDEX_FILE`, `hash-object -w`, `update-index`, `write-tree`, `commit-tree`, and compare-and-swap `update-ref`). The working tree, `.git/index`, `HEAD`, and code branches (`refs/heads/*`) are never touched.
- **Ref Safety Validation:** `validate_state_git_ref` rejects non-`refs/...` names, `refs/heads/main`, `refs/heads/master`, `refs/stash`, `refs/pull/`, `refs/remotes/`, `refs/tags/`, and whatever branch is currently checked out (`HEAD`).
- **Portable Cross-Checkout Sync:** When `workflow_state.sync_with_remote` is `true`, reads and gate checks fetch `workflow_state.git_ref` from `workflow_state.remote` (`git fetch --no-tags`), failing loudly if the local and remote state refs have diverged; writes commit on top of the fetched state ref and push without `--force` (`git push --no-verify`), failing loudly on concurrent write conflicts.

### 3. Periodic Trigger Gating for `auto-refactor`

When `auto_refactor.periodic_skip_if_no_findings_until_code_change` is `true`, periodic runs evaluate the previous inter-workflow record for `(workflow="auto-refactor", scope_key)` against `current_head_sha`:

1. **No previous record** -> **TRIGGER** (`no_previous_run`).
2. **Previous record has `findings_pushed: true` (`outcome: "findings_pushed"`)** -> **TRIGGER** (`previous_run_pushed_findings`).
3. **Previous record has `findings_pushed: false` (`outcome: "no_findings"`):**
   - If `current_head_sha == last_run_head_sha` -> **SKIP** (`head_unchanged_since_no_findings`).
   - Else if `last_run_head_sha` is an ancestor of `current_head_sha`: compute changed files via `git diff --name-only -z <last_run_head_sha>..<current_head_sha> [-- <target_scope>]` and filter out `auto_refactor.exclude_path_patterns`. If zero non-excluded files changed -> **SKIP** (`no_code_changes_in_scope_since_no_findings`); otherwise -> **TRIGGER** (`code_changes_detected`).
   - Else (commit missing or history rebased/diverged) -> **TRIGGER** (`history_diverged` or `previous_head_not_in_history`).
4. **Errored / Failed Runs:** A run that exits non-zero or aborts MUST NOT record `no_findings`, ensuring transient failures are retried on the next scheduled invocation.

### 4. Two-Surface Enforcement

The exact same inter-workflow gate and state contract are enforced at two layers:

1. **Zero-LLM Outer Wrapper ([`workflows/auto-refactor/scripts/run_periodic.py`](../../workflows/auto-refactor/scripts/run_periodic.py)):** Cron jobs, GitHub Actions schedules, and agent schedulers wrap the harness command with `run_periodic.py`. When the gate evaluates to `should_run == false`, `run_periodic.py` skips cleanly without spawning any LLM session or modifying state. When triggered, it executes the wrapped command, requires an explicit inter-workflow outcome (`no_findings` or `findings_pushed`), commits it to `workflow_state.git_ref`, and syncs to `origin`.
2. **In-Workflow Phase 0 Gate ([`workflows/auto-refactor/WORKFLOW.md`](../../workflows/auto-refactor/WORKFLOW.md)):** Direct invocations of `auto-refactor` execute [`git-workflow-state`](../../skills/git-workflow-state/SKILL.md) in Phase 0 and record terminal outcomes (`no_findings` on zero clusters / all-`Defer`; `findings_pushed` on proposal publication or refactor completion) at the corresponding workflow exits.

## Alternatives Considered

1. **Commit State Files Directly on Code Branches (`main` / `master`)**
   - *Rejected:* Adds noise commits to developer git history, triggers unnecessary CI runs, creates merge conflicts across PRs, and directly pollutes co-change mining counts in `auto-refactor`.
2. **Commit Intra-Workflow State (`awaiting_refactor_approval`, `plan_hash`, `fact_dossier`) into `refs/code-skills/state`**
   - *Rejected:* Couples portable repository-level state to transient in-flight execution details that already belong on PR comments or active local sessions, bloating ref history and inviting cross-branch stale lock conflicts.
3. **Dedicated GitHub Tracker Issue**
   - *Rejected:* Requires network access to the GitHub API (`gh`) rather than working purely in Git, cannot travel with `git fetch`/`git push` across non-GitHub remotes or offline bare mirrors, and leaves state fragmented from commit ancestry checks (`git merge-base --is-ancestor`).
4. **Per-Commit `git notes`**
   - *Rejected:* Attaching state to individual commit SHAs does not cleanly track scope-keyed workflow summaries across multiple commits, and notes merge/rewrite semantics complicate fast-forward conflict detection compared to a dedicated tree of `workflows/<workflow>/<scope_key>.json` blobs.
5. **Local Uncommitted State File (`.git/` or OS Cache)**
   - *Rejected:* Not portable across ephemeral CI runners, cloud devboxes, or multiple developer checkouts.

## Consequences

### Positive

- **Zero-Token Periodic No-Ops:** Repeated `auto-refactor` schedules on unchanged codebases or excluded doc/lockfile-only changes short-circuit deterministically in milliseconds before invoking an LLM.
- **Checkout & Runner Portability:** Syncing `refs/code-skills/state` propagates prior run outcomes across any checkout, CI runner, or agent environment using standard Git transport.
- **Clean Architectural Separation:** Code history stays untouched; intra-workflow approvals and dossiers remain in PR/session boundaries; inter-workflow outcomes remain compact, auditable JSON records.

### Trade-offs & Mitigations

- **Custom Git Refs Are Not Fetched/Pushed by Default `git clone`:** Standard `git fetch`/`git push` only transfer `refs/heads/*` and `refs/tags/*`. *Mitigation:* [`workflow_state.py`](../../skills/git-workflow-state/scripts/workflow_state.py) and [`run_periodic.py`](../../workflows/auto-refactor/scripts/run_periodic.py) perform explicit refspec `fetch` and `push` against `workflow_state.git_ref` whenever `sync_with_remote: true`.
- **Concurrent Periodic Runs Can Race on the State Ref:** Two simultaneous scheduled runs for different scopes or commits could commit to `refs/code-skills/state` at the same time. *Mitigation:* Commits are compare-and-swap locally and pushed without `--force`; conflicting concurrent pushes fail loudly so CI/schedulers serialize via workflow concurrency groups.

## References

- [`ENTRYPOINT.md`](../../ENTRYPOINT.md) — Hard invariants including Inter-Workflow Committed State Only
- [`config.yaml`](../../config.yaml) — `workflow_state` and `auto_refactor.periodic_skip_if_no_findings_until_code_change` configuration
- [`docs/adr/0001-github-repo-adoption-and-agent-coordination.md`](0001-github-repo-adoption-and-agent-coordination.md) — Base plugin incorporation and intra-workflow PR/session state model
- [`skills/git-workflow-state/SKILL.md`](../../skills/git-workflow-state/SKILL.md) — Atomic Git-ref inter-workflow state skill and strict schema contract
- [`workflows/auto-refactor/WORKFLOW.md`](../../workflows/auto-refactor/WORKFLOW.md) — Phase 0 periodic trigger gating and terminal outcome recording
- [`workflows/auto-refactor/scripts/run_periodic.py`](../../workflows/auto-refactor/scripts/run_periodic.py) — Zero-LLM periodic wrapper script
