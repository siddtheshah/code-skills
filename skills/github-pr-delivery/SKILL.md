---
name: github-pr-delivery
description: Deterministic git branch preparation, hygiene validation, non-forced branch push, and idempotent GitHub Pull Request creation via gh CLI.
layer: skill
inputs:
  - repo_root
  - config
  - plan_hash
  - target_scope
  - refactor_branch
  - base_head_sha
  - pr_title
  - pr_body_path
outputs:
  - refactor_branch
  - base_branch
  - pr_status
  - pr_url
  - pr_number
  - pushed_ref
  - delivery_receipt
---

# Skill: github-pr-delivery

Deterministic Git branch isolation, hygiene verification, non-forced push, and GitHub Pull Request delivery adapter for `auto-refactor`.

## Bundled Python Helper

Use the zero-dependency standard-library helper [`scripts/deliver_pr.py`](scripts/deliver_pr.py) for all branch and PR delivery operations:

```powershell
# 1. Check idempotently whether an open PR already exists for the deterministic refactor branch
python skills/github-pr-delivery/scripts/deliver_pr.py check-existing --repo-root <repo_root> --config <config.yaml> --plan-hash <plan_hash>

# 2. Prepare an isolated refactor branch from a clean worktree
python skills/github-pr-delivery/scripts/deliver_pr.py prepare-branch --repo-root <repo_root> --config <config.yaml> --plan-hash <plan_hash> --base-ref HEAD

# 3. Validate clean tree + commits ahead + PR body marker, push non-forced, and open/update PR
python skills/github-pr-delivery/scripts/deliver_pr.py publish-pr --repo-root <repo_root> --config <config.yaml> --plan-hash <plan_hash> --base-head-sha <base_head_sha> --title "<pr_title>" --body-file <pr_body_path> --require-state-marker --restore-branch
```

If invoked from another repository where `code-skills` is vendored or submoduled, point to `<code-skills-path>/skills/github-pr-delivery/scripts/deliver_pr.py` and pass `--config <code-skills-path>/config.yaml`.

## Configuration (`config.yaml`)

Reads and strictly validates `auto_refactor.*` settings in [`config.yaml`](../../config.yaml):

- `create_pr` (`bool`): When `true`, pushes `refactor_branch` and runs `gh pr create` (or updates an existing open PR). When `false`, skips push and `gh` entirely and returns `pr_status: "skipped_local_only"` while keeping `refactor_branch` ready locally.
- `pr_draft` (`bool`): `false` opens a **Ready-for-Review** PR by default; `true` passes `--draft` to `gh pr create`.
- `pr_remote` (`str`): Git remote to push to (default `origin`).
- `pr_base_branch` (`str`): Target PR base branch (`auto` resolves the current branch prior to checkout or `<pr_remote>/HEAD`).
- `pr_branch_prefix` (`str`): Prefix for deterministic branch names (`<pr_branch_prefix><scope_slug>-<plan_hash>`, default `"auto-refactor/"`).
- `pr_labels` (optional list of strings): Optional labels passed via `--label` to `gh pr create`.

## Preconditions & Fail-Loud Rules

All checks fail loudly with non-zero exit status and never fall back silently:

1. **Clean Working Tree**: Both `prepare-branch` and `publish-pr` require `git status --porcelain` to be completely clean.
2. **Protected & Non-Base Branch Isolation**: `refactor_branch` MUST pass `git check-ref-format --branch` and MUST NOT equal `main`, `master`, `HEAD`, or `base_branch`. `prepare-branch` fails if `refactor_branch` already exists locally.
3. **Ancestry & Non-Empty Diff**: `publish-pr` verifies `base_head_sha` is an ancestor of `refs/heads/<refactor_branch>` and `commits_ahead >= 1` (never opens an empty PR).
4. **PR Body & Marker Integrity**: `pr_body_path` must exist and be non-empty. Whenever `code-skills:v1` is present or `--require-state-marker` is passed, the marker must match `workflow=auto-refactor state=refactor_complete head_sha=<base_head_sha> plan_hash=<plan_hash>`.
5. **`gh` Auth & Non-Forced Push**: When `create_pr == true`, `gh auth status` must succeed and `git push -u <pr_remote> refs/heads/<refactor_branch>:refs/heads/<refactor_branch>` is executed strictly **non-forced** (never `--force` or `--force-with-lease`).
6. **Human Review Gate Preservation**: NEVER auto-merge the created Pull Request.

## Idempotency & Compatibility with `code-review`

- **Idempotent Delivery**: Running `check-existing` before editing or `publish-pr` after pushing checks `gh pr list --head <refactor_branch> --state open`. If an open PR already exists, `publish-pr` pushes new commits without running `gh pr create` again and returns `pr_status: "existing_pr_updated"`.
- **No Marker Collision with [`github-pr-state`](../github-pr-state/SKILL.md)**: Embed the `workflow=auto-refactor` `code-skills:v1` state marker in the PR body via `--body-file` (never as a PR issue comment), keeping PR issue comments clean so `code-review` can run independently on the opened PR.
