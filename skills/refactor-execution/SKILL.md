---
name: refactor-execution
description: Execute locked refactoring plan items on an isolated refactor git branch in dependency order with strict per-item static, startup, and unit-test verification gates and atomic commits.
layer: skill
inputs:
  - repo_root
  - config
  - base_head_sha
  - base_branch
  - target_scope
  - refactoring_plan
  - approved_item_ids
  - plan_hash
outputs:
  - refactor_branch
  - refactor_head_sha
  - executed_items
  - item_commits
  - verification_results
---

# Skill: refactor-execution

Execute a locked `refactoring_plan` safely on an isolated Git branch in deterministic dependency order, verifying static checks, startup checks, and unit tests after every individual plan item and committing each verified item atomically.

## Precondition Validation (Fail Loudly)

Before creating a branch or editing any file:

1. Verify `repo_root` is a valid Git working tree with a **clean working tree** (`git status --porcelain` is empty) and `HEAD` equals `base_head_sha`.
2. Verify `plan_hash` matches `^[0-9a-f]{12}$` and [`config.yaml`](../../config.yaml) has `auto_refactor.validation_priority_order == ["static", "startup", "runtime"]`.
3. Verify `approved_item_ids` is non-empty:
   - When `auto_refactor.require_human_approval_before_edits == false`, `approved_item_ids` contains all actionable (`R#`) items in `refactoring_plan`.
   - When `auto_refactor.require_human_approval_before_edits == true`, `approved_item_ids` contains ONLY the human-approved `R#` subset.
   - Reject and halt immediately if any item in `approved_item_ids` has verdict `Defer` or is missing from `refactoring_plan`.
4. When `auto_refactor.create_pr == true`, run [`github-pr-delivery`](../github-pr-delivery/SKILL.md) (`check-existing`) via [`github-pr-delivery/scripts/deliver_pr.py`](../github-pr-delivery/scripts/deliver_pr.py) before editing; if an open PR already exists for `refactor_branch`, stop cleanly instead of creating duplicate work.

## Isolated Branch Setup

Create and check out `refactor_branch` using [`github-pr-delivery/scripts/deliver_pr.py`](../github-pr-delivery/scripts/deliver_pr.py):

```powershell
python skills/github-pr-delivery/scripts/deliver_pr.py prepare-branch --repo-root <repo_root> --config <config.yaml> --plan-hash <plan_hash> --base-ref HEAD
```

NEVER edit or commit directly on `main`, `master`, or `base_branch`.

## Ordered Execution Rules

Execute `approved_item_ids` strictly in dependency order (`Shift-Left & Delete` before `Consolidate` / `Group` on overlapping files):

1. **Never add `try-catch` statements to evade legitimate failure scenarios.**
2. **`Shift-Left & Delete`**:
   - Enforce invariants via `static` types, schemas, or compile-time checks first.
   - Otherwise validate once during `startup` / server-lifetime construction and throw an explicit, typed error for `genuine_user_error` or `internal_invariant_violation`.
   - Delete dead internal fallback branches and caller-side fallback checks rendered unreachable by the shift-left change.
3. **`Consolidate` / `Group`**:
   - Merge or co-locate cohesive diffused responsibilities cleanly into their authoritative owner or boundary without altering intended behavior outside the documented `contract_delta`.
   - Keep edits strictly scoped to the current item's `target_files` and `concrete_steps`.

## Per-Item Verification Gate & Atomic Commits

After **EACH** executed item `R#`:

1. Run the item's `verification_commands` covering:
   - Applicable static/type/lint checks
   - Startup/initialization checks
   - The repository's unit test suite
2. **Fail-Loud Escalation (Max 1 Retry)**:
   - If any check fails on the first attempt, diagnose and fix the single item, then re-run verification once.
   - If any check fails twice, **STOP immediately** and escalate with the exact failing command and output. Do NOT proceed to remaining items, do NOT push or open a PR, and do NOT record inter-workflow `outcome=no_findings` via [`git-workflow-state`](../git-workflow-state/SKILL.md).
3. **Atomic Commit Per Verified Item**:
   - Once all checks pass for item `R#`, stage only the files changed for that item and commit on `refactor_branch`:
     ```text
     refactor(<item_id>): <short summary>

     plan_hash: <plan_hash>
     contract_delta: <contract_delta>
     ```
   - Record `{item_id, commit_sha, static_check_result, startup_check_result, unit_test_result, status}` in `verification_results` and `item_commits`.

## Post-Execution Verification

After all `approved_item_ids` are executed and committed:

1. Confirm `git status --porcelain` is clean (zero untracked or unstaged leftover edits).
2. Confirm a final full test suite pass on `refactor_head_sha`.
3. Confirm `git rev-list --count <base_head_sha>..HEAD >= 1` before handing off to [`github-pr-delivery`](../github-pr-delivery/SKILL.md).
