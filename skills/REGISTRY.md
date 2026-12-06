# Skills Registry

Low-level, atomic, reusable capabilities with strict input/output contracts. Skills MUST NOT embed multi-phase workflow orchestration or human approval state machines (those belong in [`../workflows/REGISTRY.md`](../workflows/REGISTRY.md)).

## Registered Skills

| Skill | Purpose | Inputs | Outputs |
| --- | --- | --- | --- |
| [`github-pr-state`](github-pr-state/SKILL.md) | Discover PRs, fetch diffs/metadata, parse/write hidden PR state markers via `gh`, or run local `git diff` fallback | `config`, `target_mode`, `pr_number`, `base_ref` | `pr_context`, `diff`, `current_state`, `approval_signal`, `comment_receipt` |
| [`intent-extraction`](intent-extraction/SKILL.md) | Extract intended behavior change, assess clarity, find/flag justification (experimentation is valid), evaluate human-gate exemption & external dependencies, and extract auditable claims | `pr_metadata`, `linked_issues`, `commits`, `diff_overview`, `adr_snippets` | `intended_behavior`, `intent_clarity`, `ambiguities`, `justification_status`, `justification_evidence`, `human_gate_required`, `exemption_category`, `has_external_dependency_behavior_change`, `claims_to_audit`, `intent_hash` |
| [`impact-fact-collection`](impact-fact-collection/SKILL.md) | Stringent weak-subagent fact extraction per `assigned_file` (with cross-file exploration for context) across `Assumptions`, `Storage Formats`, and `Side Effects` classified as `Upstream`, `Downstream`, or `Upstream/Downstream` | `assigned_file`, `file_diff`, `repo_root` | `fact_report` |
| [`claim-audit`](claim-audit/SKILL.md) | Audit and verify exemption eligibility (no structured data behavior change or quality/latency/cost-only optimization, with no external dependency behavior changes) and concrete PR claims against `fact_dossier` | `exemption_category`, `claims_to_audit`, `fact_dossier`, `full_diff`, `pr_metadata` | `exemption_verified`, `exemption_falsification_evidence`, `claim_audit_table` |
| [`context-discovery`](context-discovery/SKILL.md) | Collect relevant ADRs, design docs, and existing reusable abstractions from the target repo | `config`, `touched_files`, `fact_dossier` | `adr_context_brief` |
| [`competitive-review`](competitive-review/SKILL.md) | Reconcile actual vs. locked intent, falsify necessity of every piece of new code, identify ADR-aligned simplifications, surface unverified/refuted claims, and filter comments against locked intent | `approved_intent`, `fact_dossier`, `adr_context_brief`, `full_diff`, `claim_audit_table` | `discrepancies`, `falsification_table`, `simplification_alternatives`, `review_comments` |
| [`co-change-mining`](co-change-mining/SKILL.md) | Mine git commit history for co-occurring file modifications, filter bulk/noise commits, compute pairwise coupling metrics, and group diffused file clusters | `repo_root`, `config`, `target_scope` | `co_change_clusters`, `co_change_metrics`, `excluded_noise_commits` |
| [`responsibility-extraction`](responsibility-extraction/SKILL.md) | Weak-subagent observational extraction of diffused responsibilities and system-correctness checks from one co-change cluster using source code and commit diffs | `cluster_id`, `cluster_files`, `co_change_commits`, `repo_root` | `responsibility_dossier` |
| [`validation-delegation-audit`](validation-delegation-audit/SKILL.md) | Audit system-correctness checks in `static` -> `startup` -> `runtime` priority order, forbid caller-delegated server-lifetime construction fallbacks, and replace genuine user-error fallbacks with explicit throws | `responsibility_dossier`, `adr_context_brief`, `repo_root` | `delegation_audit_findings` |
| [`consolidation-assessment`](consolidation-assessment/SKILL.md) | Assess diffused responsibilities for consolidation, grouping, shift-left deletion, or deferral and emit a prioritized refactoring plan | `responsibility_dossier`, `delegation_audit_findings`, `adr_context_brief`, `config` | `eligibility_assessments`, `refactoring_plan` |
| [`git-workflow-state`](git-workflow-state/SKILL.md) | Read, write, and evaluate portable completed-run inter-workflow state on a dedicated Git ref (`workflow_state.git_ref`) without mutating working trees or code branches | `repo_root`, `config`, `workflow`, `target_scope`, `head_ref`, `operation`, `outcome` | `state_record`, `should_run`, `gate_reason`, `changed_code_files`, `state_commit_receipt` |

## Skill Authoring Rules

1. Every skill lives at `skills/<skill-name>/SKILL.md` with YAML frontmatter containing `name` (exact match to directory name), `description`, `layer: skill`, `inputs`, and `outputs`.
2. Skills must be stateless, single-purpose, and composable across workflows.
3. Validate preconditions explicitly and fail loudly when required inputs, schemas, or CLI tools fail.
