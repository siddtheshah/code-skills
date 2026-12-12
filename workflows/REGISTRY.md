# Workflows Registry

High-level task orchestrations defining subagent setups, tier assignments, phase progressions, state machines, human gates, and output templates. Workflows compose low-level skills from [`../skills/REGISTRY.md`](../skills/REGISTRY.md).

## Registered Workflows

| Workflow | Trigger / Scope | State Model | Spec |
| --- | --- | --- | --- |
| `code-review` | Autonomous GitHub PR review (with local `git diff` fallback) | `uninitialized` -> `[awaiting_evidence]` -> `awaiting_intent_approval` -> `in_progress_quality_review` -> `review_complete` | [`code-review/WORKFLOW.md`](code-review/WORKFLOW.md) |
| `auto-refactor` | Co-change driven refactoring: diffused responsibility extraction, `static` -> `startup` -> `runtime` delegation audit, isolated-branch execution, and PR delivery | `uninitialized` -> `[awaiting_refactor_approval]` -> `in_progress_refactor` -> `refactor_complete` | [`auto-refactor/WORKFLOW.md`](auto-refactor/WORKFLOW.md) |
| `task-execution` | Generalized ComFi-style `TASKLIST.md` lifecycle on a shared integration branch with background quota monitoring, deadline extension, local WIP checkpoint/auto-squash, harness-native resumption, PR delivery, and base-branch return | `unclaimed` -> `claimed` -> `in_progress` <-> `deferred_wip` -> `completed` | [`task-execution/WORKFLOW.md`](task-execution/WORKFLOW.md) |

## Workflow Authoring Guidelines

1. Every workflow lives at `workflows/<workflow-name>/WORKFLOW.md` with YAML frontmatter containing `name` (exact match to directory name), `description`, `layer: workflow`, `version`, `skills` (list of registered skill names), and `subagent_tiers` (role -> `weak` | `strong`).
2. Explicitly define subagent role boundaries, model tiers, and sequential fallback behavior for harnesses without subagent fan-out.
3. Explicitly specify human gates, state persistence format, and schema validation checks between phases.
4. Keep reusable atomic procedures in `skills/` rather than duplicating them inside `WORKFLOW.md`.
