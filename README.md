# code-skills

A zero-dependency, file-based autonomous plugin designed to be vendored or submoduled into any GitHub repository and executed by any coding harness (Antigravity, Codex, Claude Code).

## Architecture

- **Entrypoint**: [`ENTRYPOINT.md`](ENTRYPOINT.md) (thin harness shims: [`AGENTS.md`](AGENTS.md), [`CLAUDE.md`](CLAUDE.md))
- **Configuration**: [`config.yaml`](config.yaml) — edited in place per target repository
- **Workflows Layer** ([`workflows/REGISTRY.md`](workflows/REGISTRY.md)): Orchestration, subagent fan-out/tiering, state machines, human gates, and templates
  - [`code-review`](workflows/code-review/WORKFLOW.md): Intent extraction + human gate -> parallel weak-subagent fact collection -> strong-agent ADR/competitive review
  - [`auto-refactor`](workflows/auto-refactor/WORKFLOW.md): Co-change mining -> weak-subagent responsibility extraction -> `static` -> `startup` -> `runtime` delegation audit & consolidation assessment -> isolated-branch verified refactoring & GitHub PR delivery (ready-for-review PR by default, optional pre-edit human gate)
  - [`task-execution`](workflows/task-execution/WORKFLOW.md): ComFi-style `TASKLIST.md` claiming on a shared branch -> background quota monitor -> deadline extension + local WIP auto-squash & harness-native resumption -> clean two-commit delivery
- **Skills Layer** ([`skills/REGISTRY.md`](skills/REGISTRY.md)): Atomic, single-purpose procedures with explicit input/output contracts

## Adopting in a Target Repository

Vendor or add this repository as a git submodule (for example at `.code-skills/` or `code-skills/`), then edit [`config.yaml`](config.yaml) in place to match your repo's `adr_paths`, `doc_paths`, approval commands, and subagent preferences.

See [ADR-0001: GitHub Repository Incorporation and Provider-Agnostic Agent-Coordinated Task Automation](docs/adr/0001-github-repo-adoption-and-agent-coordination.md) for the incorporation model, provider-agnostic coordination architecture, stateless GitHub PR state persistence, and CI/scheduler trigger topologies, and [ADR-0002: Committed Inter-Workflow State on a Dedicated Git Ref and Periodic Trigger Gating](docs/adr/0002-committed-inter-workflow-state-and-periodic-gating.md) for portable inter-workflow Git-ref state (`refs/code-skills/state`) and periodic `auto-refactor` skip gating.

## Native Harness Task Setup

Any coding harness only needs a minimal native task pointing at [`ENTRYPOINT.md`](ENTRYPOINT.md):

- **Antigravity**:
  - Autonomous PR run: `Follow ENTRYPOINT.md and run the code-review workflow on open PRs in this repo.`
  - Local diff fallback: `Follow ENTRYPOINT.md and run the code-review workflow on my current branch diff against main.`
  - Auto-refactor run: `Follow ENTRYPOINT.md and run the auto-refactor workflow on this repo.`
- **Codex**:
  - `Read AGENTS.md and ENTRYPOINT.md, then execute workflow code-review for PR #<number> (or current branch diff).`
  - `Read AGENTS.md and ENTRYPOINT.md, then execute workflow auto-refactor on the target scope.`
- **Claude Code**:
  - `Read CLAUDE.md and ENTRYPOINT.md, then execute workflow code-review for PR #<number> (or current branch diff).`
  - `Read CLAUDE.md and ENTRYPOINT.md, then execute workflow auto-refactor on the target scope.`
- **Periodic Wrapped Auto-Refactor (Cron / CI / Scheduler)**:
  - Wrap any harness command with [`workflows/auto-refactor/scripts/run_periodic.py`](workflows/auto-refactor/scripts/run_periodic.py) so runs that previously pushed no findings (`no_findings`) skip with zero LLM cost until non-excluded code changes land:
    `python3 workflows/auto-refactor/scripts/run_periodic.py --repo-root . --config config.yaml -- <harness-command>`

## Extending with New Skills & Workflows

1. Add atomic low-level capabilities under `skills/<skill-name>/SKILL.md` with YAML frontmatter (`name`, `description`, `layer: skill`, `inputs`, `outputs`) and register them in [`skills/REGISTRY.md`](skills/REGISTRY.md).
2. Add orchestration flows under `workflows/<workflow-name>/WORKFLOW.md` with YAML frontmatter (`name`, `description`, `layer: workflow`, `version`, `skills`, `subagent_tiers`) and register them in [`workflows/REGISTRY.md`](workflows/REGISTRY.md).

## Validation Tests

Run the zero-dependency standard-library test suite after any edit:

```powershell
python -m unittest discover -s tests -v
```
