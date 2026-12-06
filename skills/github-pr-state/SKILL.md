---
name: github-pr-state
description: Stateless GitHub PR discovery, diff/metadata retrieval, hidden state marker read/write via gh CLI, and local git diff fallback.
layer: skill
inputs:
  - config
  - target_mode
  - pr_number
  - base_ref
outputs:
  - pr_context
  - diff
  - current_state
  - approval_signal
  - comment_receipt
---

# Skill: github-pr-state

Stateless I/O adapter for reading PR metadata, diffs, comments, and workflow state via `gh` CLI, or running against a local `git diff` when no GitHub PR exists.

## State Marker Grammar

Workflow state on GitHub PRs is stored in hidden HTML comments inside PR comments emitted by this plugin. Every state marker MUST match this exact single-line format:

```html
<!-- code-skills:v1 workflow=<workflow-name> state=<state> head_sha=<40-char-sha> intent_hash=<12-char-hex> updated_at=<ISO-8601-UTC> -->
```

- `prefix`: Must equal `github.state_marker_prefix` from [`config.yaml`](../../config.yaml) (`code-skills:v1`).
- `workflow`: Non-empty kebab-case workflow name (e.g., `code-review`).
- `state`: MUST be one of:
  - `uninitialized`
  - `awaiting_intent_approval`
  - `in_progress_quality_review`
  - `review_complete`
- `head_sha`: Exact 40-character lowercase hexadecimal commit SHA (`[0-9a-f]{40}`).
- `intent_hash`: Exact 12-character lowercase hexadecimal fingerprint (`[0-9a-f]{12}`).
- `updated_at`: UTC ISO-8601 timestamp ending in `Z` (e.g., `2026-12-06T21:00:00Z`).

Any marker containing `code-skills:v1` that fails this grammar MUST raise a schema violation error and halt immediately. Do NOT silently ignore malformed markers.

## Procedure: GitHub PR Mode

### 1. Verify `gh` Authentication

```bash
gh auth status
```

If `gh` is missing or unauthenticated, fail loudly and stop.

### 2. Discover Target PR(s)

- If `pr_number` is supplied, operate on that PR only.
- Otherwise list open PRs (capped at `github.max_prs_per_run` from [`config.yaml`](../../config.yaml)):

```bash
gh pr list --state open --limit <max_prs_per_run> --json number,title,headRefOid,baseRefName,updatedAt,author,isDraft
```

### 3. Fetch PR Metadata, Diff, Comments, and Reactions

```bash
gh pr view <pr_number> --json number,title,body,author,baseRefName,headRefOid,headRefName,commits,files,closingIssuesReferences,comments,reviews
gh pr diff <pr_number>
gh api repos/{owner}/{repo}/issues/<pr_number>/comments --paginate
```

To inspect reactions on the latest intent comment (`<comment_id>`):

```bash
gh api repos/{owner}/{repo}/issues/comments/<comment_id>/reactions
```

### 4. Parse Current State & Head SHA Drift

- Scan PR issue comments in chronological order for comments containing `code-skills:v1`.
- If none exist, `current_state` is `uninitialized`.
- Otherwise parse the **most recent** marker strictly against the State Marker Grammar.
- Compare marker `head_sha` with the live PR `headRefOid`:
  - Report `head_sha_drifted: true` when they differ so the calling workflow can apply its drift transition rule (never silently treat a stale `head_sha` as current).

### 5. Detect Human Intent Approval or Revision

When `current_state == awaiting_intent_approval` (anchored at `intent_comment_id` and `intent_comment_created_at`):

1. Check all human comments posted **after** `intent_comment_created_at` (ignoring bot/self comments containing `code-skills:v1`):
   - If `github.require_human_non_author_approval` is `true`, ignore comments/reactions from `pr.author.login`.
   - If a comment explicitly matches any entry in `github.approval_commands` (case-insensitive trimmed line or phrase match), return `approval_signal: approved`.
   - If a human comment supplies an updated/clarified intent or answers the Phase 1 questions (without matching a bare approval command), return `approval_signal: revised` with the human's text.
2. Check reactions on `intent_comment_id`:
   - If any reaction `content` matches `github.approval_reactions` (e.g., `+1`, `thumbs_up`) from an eligible human user, return `approval_signal: approved`.
3. Otherwise return `approval_signal: pending`.

### 6. Publish Comment

Write the rendered markdown body (including the exact single-line HTML state marker) to a temporary text file or pass via stdin:

```bash
gh pr comment <pr_number> --body-file <rendered_comment_path>
```

Verify exit status `0` and record the comment URL/ID in `comment_receipt`.

## Procedure: Local Diff Fallback Mode

Use this mode ONLY when the caller targets local git changes rather than a GitHub PR (`target_mode: local`):

1. Verify git repository and resolve `<base_ref>` (e.g., `main` or `origin/main`):
   ```bash
   git rev-parse HEAD
   git diff <base_ref>...HEAD
   git log --oneline <base_ref>..HEAD
   ```
   If the diff is empty or `<base_ref>` does not exist, fail loudly and stop.
2. Output Phase 1 intent summary directly to the user in the active harness session and wait for explicit human agreement in chat before proceeding to Phase 2.
3. Output the final Phase 2 review report directly in the active harness session without invoking `gh`.

## Strict Error Escalation

- Missing `gh` auth, non-zero `gh`/`git` exit codes, missing PR numbers, or malformed state markers MUST terminate the step and surface the exact command and error message.
