---
name: git-workflow-state
description: Read, write, and evaluate portable inter-workflow completed-run state on a dedicated Git ref without modifying working trees or code branches.
layer: skill
inputs:
  - repo_root
  - config
  - workflow
  - target_scope
  - head_ref
  - operation
  - outcome
outputs:
  - state_record
  - should_run
  - gate_reason
  - changed_code_files
  - state_commit_receipt
---

# Skill: git-workflow-state

Stateless pure-Git persistence adapter for **inter-workflow state** shared across periodic workflow runs and portable across repository checkouts via a dedicated orphan Git ref (`workflow_state.git_ref` in [`config.yaml`](../../config.yaml), defaulting to `refs/code-skills/state`).

## Hard Boundary: Inter-Workflow State Only

Per [ADR-0002](../../docs/adr/0002-committed-inter-workflow-state-and-periodic-gating.md), **any committed state MUST be inter-workflow state only, never intra-workflow state**.

- **Allowed (Inter-Workflow Completed-Run State):**
  - `schema_version` (`1`)
  - `workflow` (lowercase kebab-case, e.g., `auto-refactor`)
  - `scope_key` (`default` or deterministic `<slug>-<sha256_12>`)
  - `target_scope` (canonical normalized relative POSIX path list, e.g., `["."]`)
  - `last_run_head_sha` (exact 40-char lowercase git commit SHA)
  - `outcome` (`"no_findings"` | `"findings_pushed"`)
  - `findings_pushed` (`false` when `no_findings`, `true` when `findings_pushed`)
  - `recorded_at` (UTC ISO-8601 `YYYY-MM-DDTHH:MM:SSZ`)
  - `summary` (brief human-readable outcome string)
- **Forbidden (Intra-Workflow State — MUST NOT be committed here):**
  - `state`, `phase`, `plan_hash`, `intent_hash`, `approval_signal`, `fact_dossier`, `responsibility_dossier`, `refactoring_plan`, `pending_approval`.
  - Intra-workflow approval pauses and intermediate artifacts remain exclusively in PR comment markers ([`github-pr-state`](../github-pr-state/SKILL.md)) or the active local harness session.

Attempting to read or write any forbidden intra-workflow key or unknown field raises a strict schema violation and halts immediately.

## Bundled Python Helper

Use the zero-dependency standard-library helper [`scripts/workflow_state.py`](scripts/workflow_state.py) for all operations:

```powershell
# Check whether a periodic run should execute or skip
python skills/git-workflow-state/scripts/workflow_state.py should-run --repo-root <repo_root> --config <config.yaml> --workflow auto-refactor --exit-code

# Read the latest inter-workflow record for (workflow, scope)
python skills/git-workflow-state/scripts/workflow_state.py read --repo-root <repo_root> --config <config.yaml> --workflow auto-refactor

# Commit and push a completed inter-workflow outcome
python skills/git-workflow-state/scripts/workflow_state.py write --repo-root <repo_root> --config <config.yaml> --workflow auto-refactor --outcome no_findings --head-ref HEAD --summary "0 qualifying clusters"
```

## Storage & Sync Mechanics

1. **Isolated Blob Layout:** State records live at `workflows/<workflow>/<scope_key>.json` on an orphan commit history referenced by `workflow_state.git_ref`.
2. **Zero Working-Tree Mutation:** Writes use pure Git plumbing (`read-tree` into a temporary isolated `GIT_INDEX_FILE`, `hash-object -w`, `update-index`, `write-tree`, `commit-tree`, compare-and-swap `update-ref`). Dirty working files, `.git/index`, `HEAD`, and code branches are never modified.
3. **Remote Portability:** When `workflow_state.sync_with_remote` is `true`, `read` and `should-run` fetch `workflow_state.git_ref` from `workflow_state.remote` using strict ancestry checks, and `write` pushes non-forced (`git push --no-verify`) so diverged refs or concurrent write conflicts fail loudly.

## Precondition & Error Rules (Fail Loudly)

- Reject missing or invalid `workflow_state.*` fields in `config.yaml`.
- Reject unsafe `git_ref` names (not under `refs/<ns>/<name>`, `refs/heads/main`, `refs/heads/master`, `refs/stash`, `refs/pull/`, `refs/remotes/`, `refs/tags/`, or the currently checked-out `HEAD` branch).
- Reject non-git directories, corrupt JSON blobs in the state ref, remote fetch divergence, non-fast-forward push rejections, or contradictory `outcome`/`findings_pushed` values.
- Errored or aborted workflow runs MUST NOT write `outcome: "no_findings"`.
