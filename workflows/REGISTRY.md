# Workflows Registry

High-level task orchestrations defining subagent setups, tier assignments, phase progressions, state machines, human gates, and output templates. Workflows compose low-level skills from [`../skills/REGISTRY.md`](../skills/REGISTRY.md).

## Registered Workflows

| Workflow | Trigger / Scope | State Model | Spec |
| --- | --- | --- | --- |
| `code-review` | Autonomous GitHub PR review (with local `git diff` fallback) | `uninitialized` -> `awaiting_intent_approval` -> `in_progress_quality_review` -> `review_complete` | [`code-review/WORKFLOW.md`](code-review/WORKFLOW.md) |

## Workflow Authoring Guidelines

1. Every workflow lives at `workflows/<workflow-name>/WORKFLOW.md` with YAML frontmatter containing `name` (exact match to directory name), `description`, `layer: workflow`, `version`, `skills` (list of registered skill names), and `subagent_tiers` (role -> `weak` | `strong`).
2. Explicitly define subagent role boundaries, model tiers, and sequential fallback behavior for harnesses without subagent fan-out.
3. Explicitly specify human gates, state persistence format, and schema validation checks between phases.
4. Keep reusable atomic procedures in `skills/` rather than duplicating them inside `WORKFLOW.md`.
