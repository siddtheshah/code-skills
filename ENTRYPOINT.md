# code-skills Entrypoint

This file is the single canonical entrypoint for any coding harness (Antigravity, Codex, Claude Code, or any agent runner) executing tasks using this plugin.

No external package installation or build step is required. Any repository adopting this plugin either submodules this directory (placing its repo-specific config file or overrides wherever it chooses in the host repository and pointing to it from `AGENTS.md` / `CLAUDE.md`, or tracking a pushed fork/branch) or vendors it and edits [`config.yaml`](config.yaml) in place.

## Two-Layer Architecture Contract

This repository is strictly separated into two layers:

1. **Workflows (`workflows/`)** — High-level task orchestration: state machines, human approval gates, subagent tiering and fan-out/fan-in topology, phase transitions, and output templates. Index: [`workflows/REGISTRY.md`](workflows/REGISTRY.md).
2. **Skills (`skills/`)** — Low-level, atomic, reusable procedures with strict input/output contracts and zero multi-phase workflow orchestration. Index: [`skills/REGISTRY.md`](skills/REGISTRY.md).

## 5-Step Execution Protocol

Every harness task MUST follow this exact sequence:

1. **Load Configuration**: Read [`config.yaml`](config.yaml) in full, then load and apply any host-repository config file or overrides referenced by the host repository's harness instructions (e.g., `AGENTS.md` / `CLAUDE.md`). Treat the resulting configuration as authoritative for paths, GitHub markers, approval signals, and subagent tiers.
2. **Resolve Task Type**: Read [`workflows/REGISTRY.md`](workflows/REGISTRY.md). Use the workflow explicitly requested by the task prompt, or fall back to `default_workflow` from [`config.yaml`](config.yaml).
3. **Load Workflow Spec**: Read `workflows/<workflow>/WORKFLOW.md` (for example, [`workflows/code-review/WORKFLOW.md`](workflows/code-review/WORKFLOW.md)).
4. **Load Phase Skills On Demand**: Load only the low-level `skills/<skill>/SKILL.md` files referenced by the active phase, plus any templates linked by that phase.
5. **Execute Phase-by-Phase**: Follow the workflow's state machine, subagent tier guidance, human gates, and state persistence rules strictly.

## Hard Invariants

- **Fail Loudly**: Never add silent fallbacks or swallow errors. If required inputs, `gh` CLI authentication, `config.yaml` fields, state markers, or subagent reports violate schema or preconditions, stop immediately and report the exact violation.
- **Respect Human Gates**: Never bypass a human approval gate unless the workflow's explicit exemption criteria are met (including no external dependency behavior changes) AND audited/verified against actual code facts. When a workflow transitions to `awaiting_intent_approval` or `awaiting_refactor_approval`, publish the structured summary/proposal and stop cleanly.
- **Respect Approved/Verified Intent**: In `code-review`, every emitted review comment MUST strictly follow the locked intended behavior (human-approved, or audited & verified for exempt PRs). Never emit comments arguing against or contradicting the approved/verified intent.
- **Evidence Over Assumption**: Actual behavior analysis must report observed facts with `file:line` citations, not copy claims from PR descriptions.
- **Inter-Workflow Committed State Only**: Committed Git-ref state (`workflow_state.git_ref` via [`git-workflow-state`](skills/git-workflow-state/SKILL.md)) stores ONLY completed-run inter-workflow state portable across checkouts; NEVER commit intra-workflow state (in-flight phases, approval pauses, `intent_hash`/`plan_hash`, or subagent dossiers) to the Git state ref. See [ADR-0002](docs/adr/0002-committed-inter-workflow-state-and-periodic-gating.md).
