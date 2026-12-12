---
name: quota-deferral
description: Auto-detect provider quota status, run a background <15% quota monitor, execute the deferral protocol (extend task deadline, commit/squash local WIP, and schedule harness-native resumption), and verify/squash WIP on resume and completion.
layer: skill
inputs:
  - repo_root
  - config
  - operation
  - tasklist
  - task_match
  - agent_name
  - remaining_work
  - remote
  - rate_limit_text
outputs:
  - quota_status
  - monitor_alert
  - extended_deadline
  - wip_commit_sha
  - squashed_prior_wip
  - resumption_payload
  - resume_state
---

# Skill: quota-deferral

Atomic, zero-dependency skill for provider-aware quota probing, background `<15%` quota monitoring, local WIP checkpointing/auto-squashing, `TASKLIST.md` deadline extension, and harness-native task resumption.

## Hard State Boundary (ADR-0002 Compliance)

Per [ADR-0002](../../docs/adr/0002-committed-inter-workflow-state-and-periodic-gating.md):
- **NEVER commit intra-workflow checkpoints or WIP state to `workflow_state.git_ref` (`refs/code-skills/state`).**
- Local WIP checkpoints live strictly as a **single unpushed local commit** (`wip(task): ...`) on the active branch and are squashed into the clean final completion commit (Commit 2) before pushing.
- Only `TASKLIST.md` claim and deadline-extension commits (`chore(task): ...`) and verified completion commits (Commit 2) are pushed to the shared branch.

## Bundled Python Helper

Use the zero-dependency standard-library helper [`scripts/quota_deferral.py`](scripts/quota_deferral.py) for all operations:

```powershell
# 1. Start the background <15% quota monitor when beginning task work
python skills/quota-deferral/scripts/quota_deferral.py monitor --config config.yaml

# 2. One-shot quota probe (exit 0=ok, 10=defer, 2=unavailable)
python skills/quota-deferral/scripts/quota_deferral.py probe --config config.yaml --exit-code

# 3. Execute the deferral protocol (extend TASKLIST.md deadline, commit/squash local WIP, emit resumption payload)
python skills/quota-deferral/scripts/quota_deferral.py defer --repo-root . --config config.yaml --tasklist TASKLIST.md --task-match "<unique task substring>" --agent-name "<agent>" --remaining-work "<concise remaining work>"

# 4. Verify branch & local WIP commit on wakeup
python skills/quota-deferral/scripts/quota_deferral.py resume-check --repo-root . --config config.yaml

# 5. Squash local WIP commit back into staged changes before creating Commit 2
python skills/quota-deferral/scripts/quota_deferral.py squash-wip --repo-root . --config config.yaml
```

## 1. Zero-Config Provider Probing (`probe`)

`quota_deferral.py` auto-detects the active provider from standard runtime environment variables (`antigravity`, `claude-code`, `codex`) without forcing per-repo provider configuration in [`config.yaml`](../../config.yaml):

1. Discovers documented provider runtime quota status files (e.g., Claude Code `rate_limits` JSON with `five_hour`/`seven_day` `used_percentage` and `resets_at`, or standardized quota JSON via provider status file / `--quota-json-file` / `--quota-json`).
2. Supports parsing provider rate-limit / quota-reached messages via `--rate-limit-text` (e.g., `"Resets in 2h 15m"` or UTC ISO-8601 reset timestamps).
3. Evaluates `remaining_pct < quota_deferral.min_remaining_pct` (default **15%**) and computes `resume_at = resets_at + resume_buffer_seconds` and `wait_seconds`.
4. **Fail Loudly**: If no programmatic quota status file is available for the detected provider and no `--rate-limit-text` is supplied, `probe` explicitly returns `status: "unavailable"` (exit code `2` with `--exit-code`) rather than guessing or fabricating quota numbers.

## 2. Background Quota Monitor (`monitor`)

When an agent starts work on a task:
1. Launch `monitor` as a **background task** (for example, in Antigravity via `run_command` with `WaitMsBeforeAsync: 500`, without `IsDaemon: true` so completion triggers reactive wakeup).
2. `monitor` polls `probe` every `quota_deferral.poll_interval_seconds` (default `60`s).
3. If remaining quota stays `>= min_remaining_pct` (15%), `monitor` stays quiet until the agent finishes the task and terminates the background monitor.
4. The instant remaining quota dips below `min_remaining_pct` (15%) or reaches `exhausted`:
   - `monitor` prints a `QUOTA_DEFERRAL_ALERT` JSON payload (`alert_triggered: true`, `action: "execute_defer_protocol"`, `resets_at`, `resume_at`, `wait_seconds`) and exits cleanly (`0`), alerting the agent to immediately execute the **Defer Protocol**.
5. If `probe` returns `unavailable`, `monitor` prints `QUOTA_MONITOR_UNAVAILABLE` to stderr and exits with code `2` so the agent is alerted rather than running unmonitored silently.

## 3. Defer Protocol (`defer`)

When triggered by `QUOTA_DEFERRAL_ALERT` (or an explicit rate-limit message):
1. **Auto-Squash Prior WIP**: If `HEAD` is already an unpushed local `wip(task):` commit, fold it back (`git reset --soft HEAD~1`) so repeated pauses never stack WIP commits.
2. **Extend Task Deadline (when `--tasklist` & `--task-match` are provided)**:
   - Temporarily stash working/untracked WIP edits.
   - Update `[Claimed: <Agent> | Deadline: <old>]` in `TASKLIST.md` to `resume_at + post_resume_work_window_minutes`.
   - Commit `chore(task): extend deadline for '<task>' by <agent> [deadline: <new_deadline>]`, rebase onto `<remote>/<branch>`, and push non-forced so other agents do not rescue the paused task.
   - Pop the temporary stash.
3. **Local-Only WIP Commit**: Stage and commit all in-progress work **locally only** with `wip(task): checkpoint '<task>' [resume_at=<resume_at>]`. NEVER push a `wip(task):` commit to the remote.
4. **Harness-Native Resumption Scheduling**:
   - Read `harness_schedule` and `resumption_prompt` from `defer`'s JSON output.
   - **Antigravity**: Invoke the native `schedule` tool with `DurationSeconds = harness_schedule.duration_seconds` and `Prompt = harness_schedule.prompt`, then stop calling tools cleanly until wakeup.
   - **Codex / Claude Code**: Schedule the equivalent native one-shot timer or emit `resumption_prompt` for the harness scheduler.

## 4. Resumption & Pre-Completion Squash (`resume-check`, `squash-wip`)

1. On wakeup, run `resume-check` to confirm the expected branch and inspect the unpushed local `wip(task):` commit.
2. Restart the background `<15%` quota monitor before continuing implementation.
3. Before creating the final completion commit (Commit 2), run `squash-wip` so all WIP changes are staged on top of the claim/deadline-extension commit and committed cleanly in one Commit 2.

## 5. Optional Hook-In Points for Existing Workflows

- **[`task-execution`](../../workflows/task-execution/WORKFLOW.md)**: Starts `monitor` at work start, invokes `defer` on `<15%` alert, and runs `squash-wip` before Commit 2.
- **[`code-review`](../../workflows/code-review/WORKFLOW.md) / [`auto-refactor`](../../workflows/auto-refactor/WORKFLOW.md)**: May optionally run `probe --exit-code` before expensive fan-out phases or start `monitor` during long refactors and defer cleanly via harness-native scheduling.

## Preconditions & Fail-Loud Rules

- Reject missing or invalid `quota_deferral.*` keys in `config.yaml` (`min_remaining_pct` must be in `(0, 100)`, `poll_interval_seconds > 0`, `resume_buffer_seconds >= 0`, `post_resume_work_window_minutes > 0`, non-empty `wip_commit_prefix`).
- Fail loudly on detached `HEAD`, multiple stacked unpushed WIP commits, missing/ambiguous/completed/wrong-agent `TASKLIST.md` entries, non-increasing deadline extensions, or non-fast-forward deadline push conflicts.
