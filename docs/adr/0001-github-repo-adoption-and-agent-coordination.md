# ADR-0001: GitHub Repository Incorporation and Provider-Agnostic Agent-Coordinated Task Automation

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

Software teams want autonomous, repeatable task automation inside their GitHub repositories—such as two-phase pull-request reviews (`code-review`) and co-change-driven refactoring (`auto-refactor`)—without tying their repository tooling to a single AI vendor, running a custom orchestration server, maintaining an external state database, or installing third-party runtime dependencies.

Target repositories vary widely in language, CI/CD setup, and the coding harnesses used by contributors and automated runners (for example, Antigravity, Codex, Claude Code, or future CLI/IDE agents). If workflow logic is locked into provider-specific SDKs, proprietary bot infrastructure, or imperative CI scripts, switching AI providers or running the same workflow both locally and autonomously in GitHub requires rewriting the automation layer.

We need an incorporation and execution architecture where:

1. Any GitHub repository can adopt `code-skills` cleanly with zero external runtime dependencies.
2. Any capable coding agent or harness can execute workflows consistently using the same repository files.
3. Agents themselves perform orchestration, fan-out/fan-in coordination, validation, and escalation, rather than relying on external workflow engines.
4. Multi-step, human-gated workflows remain stateless across invocations and interoperable across AI providers.

## Decision

We standardize `code-skills` as a **zero-dependency, file-based, agent-coordinated plugin** that target repositories incorporate directly in-tree and drive through a single canonical entrypoint ([`ENTRYPOINT.md`](../../ENTRYPOINT.md)).

### 1. Zero-Dependency Incorporation into Target GitHub Repositories

Target repositories incorporate this repository directly without package managers, build steps, or background daemons. Only `git`, an authenticated `gh` CLI (when operating in GitHub PR mode), and the Python standard library (for deterministic helper scripts such as `skills/co-change-mining/scripts/mine_co_changes.py`) are required.

Adopters mount `code-skills` inside the target repository (typically at `.code-skills/` or `code-skills/`) using one of two patterns:

| Incorporation Mode | How It Works | Config Customization (`config.yaml`) | Trade-offs |
| --- | --- | --- | --- |
| **Vendoring** (copy or `git subtree`) | Copy the plugin files directly into the target repo and commit them as normal repo files. | Edit `<mount-path>/config.yaml` directly in place (`context.adr_paths`, `context.doc_paths`, `github.*`, `code_review.*`, `auto_refactor.*`). | Zero git-submodule friction for contributors and CI checkouts; upstream plugin updates are pulled manually or via `git subtree`. |
| **Git Submodule** | Add this repository as a git submodule at `.code-skills/` or `code-skills/`. | Maintain a fork/branch with an edited `config.yaml`, or keep repo-specific overrides in the target repo's harness instructions pointing to the submodule. | Clean upstream version pinning and updates; CI workflows and developers must initialize submodules (`actions/checkout` with `submodules: true` or `git submodule update --init`). |

In both modes, all workflow specs, skill contracts, templates, and configuration live inside version control alongside the codebase they automate.

### 2. Provider-Agnostic Entrypoint and Thin Harness Shims

To avoid coupling tasks to any AI provider's API, SDK, or proprietary plugin format:

- **Canonical Entrypoint:** [`ENTRYPOINT.md`](../../ENTRYPOINT.md) defines the universal 5-step execution protocol (`Load Configuration` -> `Resolve Task Type` -> `Load Workflow Spec` -> `Load Phase Skills On Demand` -> `Execute Phase-by-Phase`) and hard invariants.
- **Thin Root Shims:** This repository provides thin harness shims ([`AGENTS.md`](../../AGENTS.md) and [`CLAUDE.md`](../../CLAUDE.md)) that delegate immediately to `ENTRYPOINT.md`. Adopting repositories add or update their own root instruction files (such as `AGENTS.md`, `CLAUDE.md`, or runner system prompts) to point agents to `<mount-path>/ENTRYPOINT.md` and `<mount-path>/config.yaml`.
- **Abstract Capability Tiers (`strong` / `weak`):** Workflows in [`workflows/REGISTRY.md`](../../workflows/REGISTRY.md) and [`config.yaml`](../../config.yaml) declare subagent roles in terms of abstract reasoning tiers (`strong` vs. `weak`) rather than vendor-specific model identifiers. Each harness maps those tiers to its native equivalents (for example: Antigravity primary/`pro` vs. `flash`/`flash_lite`; Codex strong reasoning model vs. fast worker tier; Claude Code primary model vs. `haiku`).
- **Mandatory Sequential Fallback:** Harnesses or execution environments that do not support parallel subagent fan-out MUST still execute every per-file or per-cluster assignment sequentially one item at a time before running coordinator validation, preserving identical output contracts and quality gates.

### 3. Agent-Driven Coordination via Two-Layer Specifications

Coordination is performed by the **coordinator agent** interpreting declarative Markdown specifications rather than by an imperative orchestrator binary:

- **Workflows Layer ([`workflows/REGISTRY.md`](../../workflows/REGISTRY.md)):** Defines state machines, phase transitions, subagent roles and concurrency caps (`code_review.max_concurrent_fact_collectors`, `auto_refactor.max_concurrent_cluster_analyzers`), fan-out/fan-in topology, human approval gates, and output templates.
- **Skills Layer ([`skills/REGISTRY.md`](../../skills/REGISTRY.md)):** Defines atomic, single-purpose procedures with explicit YAML frontmatter `inputs` and `outputs`, loaded on demand only for the active phase to keep agent context focused.
- **Coordinator Validation & Verification Gates:** The coordinator agent owns schema and contract enforcement between phases (for example, rejecting and re-running malformed per-file `fact_report` or per-cluster `responsibility_dossier` outputs, escalating on a second failure, and verifying per-item checks and unit tests during `auto-refactor` execution).
- **Narrow Deterministic Helpers:** Mechanical, high-volume deterministic computations (such as git history co-change counting and rename tracking) are isolated into zero-dependency Python stdlib scripts invoked by a skill, while all architectural reasoning, intent reconciliation, and workflow coordination remain agent-driven.

### 4. Stateless GitHub-Backed State and Asynchronous Human Gates

Autonomous repository automation cannot assume a long-lived agent process or shared local memory between runs. Therefore, GitHub PR state is persisted directly on the pull request via [`github-pr-state`](../../skills/github-pr-state/SKILL.md):

- **Single-Line Hidden HTML Markers:** Workflows embed strict machine-validated markers in PR comments using `github.state_marker_prefix` (`code-skills:v1`):
  - `code-review`: `<!-- code-skills:v1 workflow=code-review state=<state> head_sha=<40-char-sha> intent_hash=<12-char-hex> updated_at=<ISO-8601-UTC> -->`
  - `auto-refactor`: `<!-- code-skills:v1 workflow=auto-refactor state=<state> head_sha=<40-char-sha> plan_hash=<12-char-hex> updated_at=<ISO-8601-UTC> -->`
- **Cross-Provider Resumability:** Because state, `head_sha`, and intent/plan hashes live in PR comments rather than provider memory, Phase 1 can run on one AI provider, pause cleanly at `awaiting_intent_approval` or `awaiting_refactor_approval`, and Phase 2 can resume on a completely different provider once human approval arrives.
- **Idempotency & Drift Detection:** Every run scans existing markers via `gh` CLI, compares the marker's `head_sha` against the live PR `headRefOid`, exits cleanly as a no-op when completed and unchanged, and detects human approval commands (`github.approval_commands`) or reactions (`github.approval_reactions`) posted after the gated comment.
- **Local Diff Fallback:** When no GitHub PR exists (`target_mode: local`), workflows fall back to `git diff <base_ref>...HEAD` and interactive approval in the active harness session without requiring `gh`.

### 5. Automation Trigger Topologies in Adopting Repositories

Because task invocation is simply a prompt instructing an agent runner to follow `<mount-path>/ENTRYPOINT.md`, target repositories can trigger automation across any combination of execution surfaces without modifying workflow specs:

1. **Event-Driven CI Runners (e.g., GitHub Actions):** Triggered on `pull_request` / `pull_request_target` or `issue_comment` events. The CI job checks out the repo (including submodules if used), ensures `gh` is authenticated with an explicit least-privilege token, applies a per-PR `concurrency` group (to prevent overlapping runs on the same PR from racing on state comments), and invokes the chosen coding agent CLI with the entrypoint prompt.
2. **Scheduled / Recurring Harness Automations:** Native agent schedulers or cron jobs periodically invoke the agent against open PRs (bounded by `github.max_prs_per_run`) or run `auto-refactor` discovery against the repository.
3. **On-Demand Developer Sessions:** Engineers invoke the same workflows locally inside their IDE or CLI harness (`Antigravity`, `Codex`, `Claude Code`) using either a target PR number or local branch diff fallback.

Switching AI providers in any of these topologies requires changing only the agent runner command and credentials—not the repository's `code-skills` files or PR state.

### 6. Invariants and Operational Boundaries

All adopting integrations MUST preserve the invariants defined in [`ENTRYPOINT.md`](../../ENTRYPOINT.md):

- **Fail Loudly:** Missing `config.yaml` fields, missing/unauthenticated `gh`, non-zero `git`/`gh` exits, or malformed `code-skills:v1` markers must terminate execution with an explicit error rather than falling back silently.
- **Mandatory Human Gates:** Workflows must stop cleanly at approval gates unless explicit, audited exemption criteria are met (and any external dependency behavior change always forces human review).
- **Worker Isolation:** Read-only collector/analyzer subagents (`fact_collector`, `cluster_analyzer`) explore code only to extract cited `file:line` evidence and must not mutate repository state or bypass coordinator validation.
- **Least-Privilege Credentials:** Automated CI runners should scope `gh` tokens strictly to the permissions needed for the configured workflow (read code/PRs and write PR comments for `code-review`; branch/PR write access only when executing approved edits).

## Alternatives Considered

1. **Provider-Specific SDK / Hosted Bot Service with External Database**
   - *Rejected:* Creates vendor lock-in, requires provisioning and securing a webhook server, database, and retry queues, and prevents developers from running the exact same workflow locally without network infrastructure.
2. **Imperative CI Scripts (GitHub Actions YAML + Shell Pipelines)**
   - *Rejected:* Hard-codes multi-step control flow in CI-platform-specific YAML, cannot run identically inside local interactive coding harnesses, and makes dynamic agent capabilities (per-file fan-out, claim auditing, falsification review, and human clarification incorporation) brittle to express.
3. **Packaged CLI or MCP Server Runtime Dependency**
   - *Rejected:* Adds installation, version compatibility, and runtime hosting friction across diverse polyglot target repositories, whereas a pure file-based plugin works immediately in any repository checkout.

## Consequences

### Positive

- **AI Provider Portability:** Teams can adopt, mix, or migrate between Antigravity, Codex, Claude Code, and future harnesses without rewriting workflows, skills, or state tracking.
- **Zero Operational Infrastructure:** No servers, databases, or external packages are needed; GitHub PR comments and git history act as the durable state store.
- **Inspectable & Auditable Behavior:** All orchestration rules, prompts, templates, and thresholds live in plain text inside the target repository and can be reviewed in PRs like any other code.
- **Graceful Degradation:** Harnesses lacking parallel subagent dispatch still execute the full contract deterministically via Sequential Fallback.

### Trade-offs & Mitigations

- **Reliance on Agent Instruction Fidelity:** Because coordination is agent-driven rather than compiled code, weak or inconsistent models could skip steps or emit malformed outputs. *Mitigation:* Strict YAML/marker schemas, coordinator validation gates with retry-and-escalate limits, `strong` tier assignment for coordination/review roles, and zero-dependency specification tests (`tests/test_plugin_spec.py`).
- **Submodule vs. Vendoring Maintenance:** Submodules simplify upstream updates but complicate per-repo `config.yaml` customization; vendoring simplifies customization but requires manual/subtree syncing. *Mitigation:* Document both options explicitly so adopters choose based on their update vs. customization cadence.
- **PR Comment Volume & API Rate Limits:** Stateless state markers and multi-phase summaries append PR comments, and sweeping all open PRs can hit API limits. *Mitigation:* `github.max_prs_per_run` caps batch size, `review_complete` runs with unchanged `head_sha` exit as silent no-ops, and pending `awaiting_intent_approval` runs exit without reposting duplicates.
- **Concurrent CI Runs:** Simultaneous PR push and comment triggers can race when reading/writing PR state markers. *Mitigation:* CI integrations must configure per-PR concurrency locks (`concurrency: group: code-skills-${{ github.event.pull_request.number }}`) so runs execute serially per PR.

## References

- [`ENTRYPOINT.md`](../../ENTRYPOINT.md) — Canonical 5-step execution protocol and hard invariants
- [`config.yaml`](../../config.yaml) — In-place repository configuration schema
- [`workflows/REGISTRY.md`](../../workflows/REGISTRY.md) — Registered workflows and authoring rules
- [`skills/REGISTRY.md`](../../skills/REGISTRY.md) — Registered atomic skills
- [`skills/github-pr-state/SKILL.md`](../../skills/github-pr-state/SKILL.md) — Stateless GitHub PR I/O and `code-skills:v1` state marker grammar
- [`README.md`](../../README.md) — Adoption instructions and native harness task prompts
