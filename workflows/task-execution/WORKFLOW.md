---
name: task-execution
description: Generalized ComFi-style autonomous task lifecycle workflow using TASKLIST.md claiming on a shared integration branch, background quota monitoring, deadline extension with local WIP checkpointing/auto-squashing, harness-native resumption, and clean two-commit delivery.
layer: workflow
version: 1
skills:
  - quota-deferral
subagent_tiers:
  coordinator: strong
  reviewer: strong
---

# Workflow: task-execution

Autonomous task lifecycle workflow modeled on ComFi's `TASKLIST.md` protocol and extended with automatic background quota monitoring, deadline extension, local WIP checkpointing/auto-squashing, and harness-native resumption via [`quota-deferral`](../../skills/quota-deferral/SKILL.md).

## Operating Rules & Invariants

1. **One Task Per Session**: Claim and complete at most **one** task from `task_execution.tasklist_path` (`TASKLIST.md`) per run.
2. **Two Pushed Commits Per Task (+ Optional Deadline Extensions)**:
   - **Commit 1 (Claim)**: Update `TASKLIST.md` with `[Claimed: <Agent> | Deadline: <UTC-ISO>]` and push immediately to `task_execution.shared_branch` (`next-release`) to lock the claim. No application code changes in Commit 1.
   - **Deadline Extension (On Pause/Defer Only)**: Push a `chore(task): extend deadline ...` commit to `task_execution.shared_branch` *before* creating the local WIP checkpoint so other agents do not rescue the paused task.
   - **Local WIP Checkpoint (Never Pushed)**: Unverified in-progress work is committed **locally only** with `quota_deferral.wip_commit_prefix` (`wip(task):`). Repeated pauses auto-squash the prior unpushed WIP commit so local history never accumulates stacked WIP commits.
   - **Commit 2 (Completion)**: Squash any local `wip(task):` commit (`squash-wip`), mark the task `- [x] [Completed: <Agent>]` in `TASKLIST.md`, verify all tests/checks + independent review, rebase onto `task_execution.shared_branch`, and push Commit 2.
3. **Background Quota Monitor**: Whenever an agent begins (or resumes) work on a task and `task_execution.enable_quota_monitor == true`, it MUST start the [`quota-deferral`](../../skills/quota-deferral/SKILL.md) background monitor (`monitor`). If quota dips below `quota_deferral.min_remaining_pct` (configured in [`config.yaml`](../../config.yaml), default 15%), the monitor alerts the agent, which MUST immediately execute the **Defer Protocol**.
4. **ADR-0002 State Boundary**: Intra-workflow WIP checkpoints stay strictly local (unpushed) and are squashed into Commit 2; NEVER commit intra-workflow task state to `refs/code-skills/state`.
5. **PR Delivery, Base-Branch Return & Immediate Termination**: After pushing Commit 2, open or update a GitHub PR against `task_execution.pr_base_branch` when `task_execution.create_pr == true` (and the working branch differs from the base branch), switch the local checkout back to the base branch (`main`/`master`) when `task_execution.return_to_base_branch == true`, stop the background monitor, and terminate the session cleanly. (On Defer, schedule resumption and terminate without switching branches or opening a PR.)

## Subagent Setup & Harness Tier Mapping

| Role | Tier (`config.yaml`) | Responsibility | Skills Used | Parallelism |
| --- | --- | --- | --- | --- |
| `coordinator` | `strong` | Sync shared branch, discover/claim task (Commit 1), launch background quota monitor, implement & verify changes, execute Defer Protocol on quota alert, squash WIP, push Commit 2 | [`quota-deferral`](../../skills/quota-deferral/SKILL.md) | Single |
| `reviewer` | `strong` | Independent read-only review before Commit 2 when `task_execution.require_independent_review == true` | — | Single |

### Harness Mapping

- **Antigravity**: Run `coordinator` and `reviewer` on the primary strong model (`inherit` or `pro`). Launch `quota_deferral.py monitor` via `run_command` (`WaitMsBeforeAsync: 500`, `IsDaemon: false`) so a low-quota alert exits and wakes up the agent reactively. On Defer, schedule wakeup via the native `schedule` tool using `harness_schedule` from `quota_deferral.py defer`.
- **Codex / Claude Code**: Run `coordinator` and `reviewer` on the strong reasoning model; run `quota_deferral.py monitor` as a background process; schedule wakeup with the harness's native timer or hand off `resumption_prompt`.
- **Sequential Fallback**: If subagents are unavailable, perform a dedicated read-only self-review pass against `git diff` before Commit 2.

## State Machine

```text
unclaimed
   │  Phase 1: Sync shared branch & select unchecked or expired-deadline task
   ▼
claimed (Commit 1 pushed to shared_branch)
   │  Phase 2: Start background quota monitor -> begin implementation
   ▼
in_progress ◄──────────────────────────────────────────┐
   │                                                   │
   ├── Quota < min_remaining_pct (QUOTA_DEFERRAL_ALERT) ──► deferred_wip
   │       (Phase 3: extend TASKLIST.md deadline       │  (Phase 4: wakeup ->
   │        & push, commit/auto-squash local WIP,      │   resume-check ->
   │        schedule harness-native resumption) ───────┘   restart quota monitor)
   │
   ▼  (Implementation, unit tests, and independent review pass)
completed (Phase 5: squash-wip -> mark [x] in TASKLIST.md -> push Commit 2 -> open/update PR -> return to base branch -> stop monitor & exit)
```

## Phase 0: Config Validation & Resume Detection

1. Load [`config.yaml`](../../config.yaml) and strictly validate `quota_deferral.*` and `task_execution.*` (`tasklist_path`, `shared_branch`, `remote`, `default_claim_duration_minutes`, `require_independent_review`, `enable_quota_monitor`, `create_pr`, `pr_base_branch`, `pr_draft`, `return_to_base_branch`, `subagent_tiers`). Fail loudly if any field is missing or invalid.
2. Check if this invocation is resuming a deferred task:
   - Run `python skills/quota-deferral/scripts/quota_deferral.py resume-check --repo-root <repo_root> --config <config.yaml> --remote <remote>`.
   - If `has_local_wip_commit == true` (or the prompt explicitly resumes a claimed task), jump directly to **Phase 4 (Resume)**.

## Phase 1: Discover, Claim & Push Commit 1

1. Synchronize the shared branch:
   ```bash
   git checkout <shared_branch>
   git pull --rebase <remote> <shared_branch>
   ```
2. Read `<tasklist_path>` (`TASKLIST.md`) and select **one** eligible task:
   - Unchecked (`- [ ]`) and unclaimed (no `[Claimed: ...]`), **OR**
   - Unchecked with an expired deadline (`current_utc > deadline`) — rescue by checking `git log -n 5 --oneline` for partial work and overwriting the stale claim.
3. Calculate initial UTC deadline = `now_utc + default_claim_duration_minutes` (`YYYY-MM-DDTHH:MM:SSZ`).
4. Update the single task line in `TASKLIST.md`:
   ```markdown
   - [ ] [Claimed: <AgentName> | Deadline: <YYYY-MM-DDTHH:MM:SSZ>] <Task Title>
   ```
5. Commit and push **Commit 1** immediately:
   ```bash
   git add <tasklist_path>
   git commit -m "chore(task): claim '<Task Title>' by <AgentName> [deadline: <YYYY-MM-DDTHH:MM:SSZ>]"
   git push <remote> <shared_branch>
   ```
6. **Conflict Handling**: If `git push` is rejected, run `git pull --rebase <remote> <shared_branch>`. If another agent claimed the same task during the rebase, abort with `git reset --hard HEAD~1` and select a different eligible task.

## Phase 2: Start Quota Monitor & Implement

1. If `task_execution.enable_quota_monitor == true`, immediately launch the background quota monitor via [`quota-deferral`](../../skills/quota-deferral/SKILL.md):
   ```bash
   python skills/quota-deferral/scripts/quota_deferral.py monitor --config <config.yaml>
   ```
   - If the monitor reports `QUOTA_MONITOR_UNAVAILABLE` (exit code `2`), report the diagnostic clearly (fail loudly; never silently ignore).
2. Implement the task in focused increments, running unit tests and static/type checks after every change. Never add `try-catch` to evade legitimate failure scenarios.
3. If `QUOTA_DEFERRAL_ALERT` arrives at any point (or a provider rate-limit error occurs), immediately pause editing and execute **Phase 3 (Defer Protocol)**.

## Phase 3: Defer Protocol (Low Quota Alert)

1. Run [`quota-deferral`](../../skills/quota-deferral/SKILL.md) `defer`:
   ```bash
   python skills/quota-deferral/scripts/quota_deferral.py defer \
     --repo-root <repo_root> \
     --config <config.yaml> \
     --tasklist <tasklist_path> \
     --task-match "<unique task substring>" \
     --agent-name "<AgentName>" \
     --remote <remote> \
     --remaining-work "<concise summary of remaining steps>"
   ```
   This automatically:
   - Folds any prior unpushed `wip(task):` commit so WIP commits never stack,
   - Extends the task's `Deadline` in `TASKLIST.md` to `resume_at + post_resume_work_window_minutes`, commits, rebases, and pushes the deadline extension cleanly,
   - Commits all in-progress edits **locally only** as a single `wip(task):` commit, and
   - Outputs `harness_schedule` and `resumption_prompt`.
2. Schedule resumption using the harness's native scheduler (in Antigravity, call `schedule(DurationSeconds=harness_schedule.duration_seconds, Prompt=harness_schedule.prompt)`).
3. Terminate the current turn cleanly without pushing the local WIP commit.

## Phase 4: Resume After Quota Reset

1. Run `resume-check` to verify the expected branch, inspect the local `wip(task):` commit (`wip_changed_files`, `wip_commit_body`), and confirm working tree integrity.
2. Restart the background quota monitor (`monitor`) before making further edits.
3. Continue **Phase 2** from the recorded `remaining_work`.

## Phase 5: Independent Review, Squash WIP, Push Commit 2 & PR Delivery

1. Ensure all unit tests and static/type checks pass.
2. If `task_execution.require_independent_review == true`, run an independent read-only review (via `reviewer` subagent or [`code-review`](../code-review/WORKFLOW.md)) and proceed only upon approval.
3. Check `resume-check`: if `has_local_wip_commit == true`, run `squash-wip` so all WIP changes are staged on top of Commit 1 / deadline-extension commit without leaving any `wip(task):` commit in history:
   ```bash
   python skills/quota-deferral/scripts/quota_deferral.py squash-wip --repo-root <repo_root> --config <config.yaml> --remote <remote>
   ```
4. Mark the task completed in `TASKLIST.md`:
   ```markdown
   - [x] [Completed: <AgentName>] <Task Title>
   ```
5. Stage all changes and `TASKLIST.md`, create the single clean **Commit 2**, rebase if needed, and push non-forced to `<remote> <work_branch>` (`<shared_branch>` or the task's feature branch):
   ```bash
   git add <modified_files> <tasklist_path>
   git commit -m "<conventional commit message>"
   git pull --rebase <remote> <work_branch>
   git push <remote> <work_branch>
   ```
6. **Resolve Base Branch & Open/Update PR** (when `task_execution.create_pr == true`):
   - Resolve `<base_branch>` from `task_execution.pr_base_branch`. If set to `auto`, resolve the repository's default branch via `git symbolic-ref --short refs/remotes/<remote>/HEAD` (stripping the `<remote>/` prefix, e.g., `main` or `master`). Fail loudly if the base branch cannot be determined.
   - If `<work_branch> != <base_branch>`:
     - Verify `gh` CLI is installed and authenticated (`gh auth status`); fail loudly if not.
     - Check idempotently for an existing open PR for `<work_branch>` -> `<base_branch>`:
       ```bash
       gh pr list --head <work_branch> --base <base_branch> --state open --json number,url
       ```
     - If no open PR exists, create one (adding `--draft` when `task_execution.pr_draft == true`), filling in summary, justification, and verification evidence (matching `.github/PULL_REQUEST_TEMPLATE.md` if present):
       ```bash
       gh pr create --base <base_branch> --head <work_branch> --title "<concise PR title>" --body "<summary + verification evidence>"
       ```
     - If an open PR already exists, reuse it (update its description or post a concise update comment rather than creating a duplicate PR).
7. **Return to Base Branch** (when `task_execution.return_to_base_branch == true`):
   - Verify `git status --porcelain` is clean (fail loudly if unexpected uncommitted changes remain).
   - Switch the local checkout back to `<base_branch>` so the workspace is left on `main`/`master` instead of stranded on a working or feature branch:
     ```bash
     git checkout <base_branch>
     ```
8. Stop the background quota monitor task, report the PR URL (if created/updated), confirm `git status` is clean on `<base_branch>`, and terminate the session immediately.
