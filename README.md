# code-skills

A zero-dependency, file-based autonomous plugin designed to be vendored or submoduled into any GitHub repository and executed by any coding harness (Antigravity, Codex, Claude Code).

## Architecture

- **Entrypoint**: [`ENTRYPOINT.md`](ENTRYPOINT.md) (thin harness shims: [`AGENTS.md`](AGENTS.md), [`CLAUDE.md`](CLAUDE.md))
- **Configuration**: [`config.yaml`](config.yaml) — edited in place per target repository
- **Workflows Layer** ([`workflows/REGISTRY.md`](workflows/REGISTRY.md)): Orchestration, subagent fan-out/tiering, state machines, human gates, and templates
  - [`code-review`](workflows/code-review/WORKFLOW.md): Intent extraction + human gate -> parallel weak-subagent fact collection -> strong-agent ADR/competitive review
  - [`auto-refactor`](workflows/auto-refactor/WORKFLOW.md): Co-change mining -> weak-subagent responsibility extraction -> `static` -> `startup` -> `runtime` delegation audit & consolidation assessment -> isolated-branch verified refactoring & GitHub PR delivery (ready-for-review PR by default, optional pre-edit human gate)
  - [`task-execution`](workflows/task-execution/WORKFLOW.md): ComFi-style `TASKLIST.md` claiming on a shared branch -> background quota monitor -> deadline extension + local WIP auto-squash & harness-native resumption -> clean two-commit delivery, PR creation, and return to base branch
- **Skills Layer** ([`skills/REGISTRY.md`](skills/REGISTRY.md)): Atomic, single-purpose procedures with explicit input/output contracts

## Adopting in a Target Repository

### Option A: Git Submodule (Recommended)

Mounting `code-skills` as a git submodule at `.code-skills/` keeps upstream updates clean and avoids colliding with an existing `skills/` directory in the target repository.

1. **Add the submodule** (on a feature branch):

   ```bash
   git submodule add https://github.com/siddtheshah/code-skills.git .code-skills
   ```

   Contributors and CI workflows checking out the host repository must initialize submodules (`git clone --recurse-submodules`, `git submodule update --init --recursive`, or `actions/checkout` with `submodules: true`).

2. **Configure and wire your host repository's harness instructions (`AGENTS.md` / `CLAUDE.md`)**:

   Because Git submodules only record a commit SHA (gitlink) in the host repository, committing local edits to `.code-skills/config.yaml` without pushing to a remote branch or fork will break fresh clones and CI checkouts. Instead, keep your `.code-skills/` submodule clean on upstream `master` and place your repo-specific config wherever it fits your host repository best — for example:
   - A standalone YAML config file at a host-repo path of your choice (e.g., `.code-skills.yaml` or `config/code-skills.yaml`), copied from or overriding `.code-skills/config.yaml` (and passed via `--config <path>` to helper scripts).
   - Inline overrides declared directly in your host repo's `AGENTS.md` / `CLAUDE.md`.
   - *(Alternative)* Tracking a pushed per-repo branch or fork in `.gitmodules` if you prefer editing `.code-skills/config.yaml` in place.

   Point your host repo's root `AGENTS.md` (and/or `CLAUDE.md`) to `.code-skills/ENTRYPOINT.md` and your chosen config location:

   ```markdown
   ### Autonomous Code Workflows (`.code-skills/`)

   - **Entrypoint**: Follow [`.code-skills/ENTRYPOINT.md`](.code-skills/ENTRYPOINT.md) and read workflows from [`.code-skills/workflows/REGISTRY.md`](.code-skills/workflows/REGISTRY.md).
   - **Configuration**: Load [`.code-skills/config.yaml`](.code-skills/config.yaml) with host-repo config/overrides from `<path/to/your-code-skills-config.yaml>` (or list overrides inline here, e.g., `context.adr_paths`, `context.doc_paths`, `auto_refactor.exclude_path_patterns` including `.code-skills/*`, `task_execution.tasklist_path`, and any required Python runner such as `uv run python`).
   ```

3. **Exclude `.code-skills/` from host test runners and linters**:

   Because `.code-skills/` includes Python helper scripts and its own `tests/` suite, exclude it from host repository tooling:

   - **pytest**: If `pytest.ini` or `pyproject.toml` sets `norecursedirs`, pytest overrides its built-in dot-directory exclusion. Add `.code-skills` to `norecursedirs` so host test runs (for example with `--disable-socket`) do not collect `.code-skills/tests/`.
   - **ruff / linters / type checkers**: Add `.code-skills` to `[tool.ruff].extend-exclude` (or the equivalent ignore list for ESLint, TypeScript, etc.).

4. **Verify the installation**:

   - Check `git submodule status` and `.gitmodules` to confirm the submodule URL and pinned commit.
   - Run your host repo's linter and verify your host test runner does not collect `.code-skills` tests (for example, `pytest --collect-only -q`).
   - Run the plugin's own zero-dependency validation suite from the host repo root (prefix with `uv run` or your repo's Python runner if required):

     ```bash
     python -m unittest discover -s .code-skills/tests -v
     ```

### Option B: Vendoring (Copy or `git subtree`)

Copy or subtree this repository into `.code-skills/` (or `code-skills/`), edit `<mount-path>/config.yaml` directly in place to match your repo's `adr_paths`, `doc_paths`, approval commands, and subagent preferences, wire `AGENTS.md` / `CLAUDE.md`, and apply the same test-runner/linter exclusions above.

See [ADR-0001: GitHub Repository Incorporation and Provider-Agnostic Agent-Coordinated Task Automation](docs/adr/0001-github-repo-adoption-and-agent-coordination.md) for the incorporation model, provider-agnostic coordination architecture, stateless GitHub PR state persistence, and CI/scheduler trigger topologies, and [ADR-0002: Committed Inter-Workflow State on a Dedicated Git Ref and Periodic Trigger Gating](docs/adr/0002-committed-inter-workflow-state-and-periodic-gating.md) for portable inter-workflow Git-ref state (`refs/code-skills/state`) and periodic `auto-refactor` skip gating.

## Native Harness Task Setup

Any coding harness only needs a minimal native task pointing at `<mount-path>/ENTRYPOINT.md` (for example `.code-skills/ENTRYPOINT.md`, or [`ENTRYPOINT.md`](ENTRYPOINT.md) when running inside this repository):

- **Antigravity**:
  - Autonomous PR run: `Follow .code-skills/ENTRYPOINT.md and run the code-review workflow on open PRs in this repo.`
  - Local diff fallback: `Follow .code-skills/ENTRYPOINT.md and run the code-review workflow on my current branch diff against main.`
  - Auto-refactor run: `Follow .code-skills/ENTRYPOINT.md and run the auto-refactor workflow on this repo.`
- **Codex**:
  - `Read AGENTS.md and .code-skills/ENTRYPOINT.md, then execute workflow code-review for PR #<number> (or current branch diff).`
  - `Read AGENTS.md and .code-skills/ENTRYPOINT.md, then execute workflow auto-refactor on the target scope.`
- **Claude Code**:
  - `Read CLAUDE.md and .code-skills/ENTRYPOINT.md, then execute workflow code-review for PR #<number> (or current branch diff).`
  - `Read CLAUDE.md and .code-skills/ENTRYPOINT.md, then execute workflow auto-refactor on the target scope.`
- **Periodic Wrapped Auto-Refactor (Cron / CI / Scheduler)**:
  - Wrap any harness command with [`workflows/auto-refactor/scripts/run_periodic.py`](workflows/auto-refactor/scripts/run_periodic.py) so runs that previously pushed no findings (`no_findings`) skip with zero LLM cost until non-excluded code changes land:
    `python3 .code-skills/workflows/auto-refactor/scripts/run_periodic.py --repo-root . --config <path/to/config.yaml> -- <harness-command>`

## Extending with New Skills & Workflows

1. Add atomic low-level capabilities under `skills/<skill-name>/SKILL.md` with YAML frontmatter (`name`, `description`, `layer: skill`, `inputs`, `outputs`) and register them in [`skills/REGISTRY.md`](skills/REGISTRY.md).
2. Add orchestration flows under `workflows/<workflow-name>/WORKFLOW.md` with YAML frontmatter (`name`, `description`, `layer: workflow`, `version`, `skills`, `subagent_tiers`) and register them in [`workflows/REGISTRY.md`](workflows/REGISTRY.md).

## Validation Tests

Run the zero-dependency standard-library test suite after any edit:

```powershell
python -m unittest discover -s tests -v
```
