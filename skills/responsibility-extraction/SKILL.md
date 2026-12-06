---
name: responsibility-extraction
description: Weak-subagent observational extraction of diffused responsibilities and system-correctness checks from a single co-change cluster using source code and commit diffs.
layer: skill
inputs:
  - cluster_id
  - cluster_files
  - co_change_commits
  - repo_root
outputs:
  - responsibility_dossier
---

# Skill: responsibility-extraction

Inspect **one** `cluster_id` (`cluster_files` and its `co_change_commits`) to uncover the concrete **diffused responsibilities** causing those files to be modified together. Designed for parallel execution by **weak subagents** under strict evidence and schema rules.

## Strict Scope & Evidence Rules

1. **Cluster Scope & Cross-File Exploration**:
   - You MUST inspect every file in `cluster_files` AND the actual git diffs of `co_change_commits` (`git -C <repo_root> show <commit_sha> -- <cluster_files>`). Never guess why files co-changed from filenames or commit subjects alone.
   - You **MAY explore other files** across `repo_root` (read-only) to trace callers, callees, dependency wiring, server-lifetime object constructors, or shared schemas.
   - Anchor primary findings to `cluster_files` using exact `file:line` citations; cite explored non-cluster files as supporting caller/callee evidence.
2. **Observed Facts Only**: Report only actual code mechanisms and historical diff changes observed in `cluster_files` and `co_change_commits`. Do not invent refactoring solutions yet — responsibility extraction is strictly observational.
3. **Exact Citations Required**: Every identified responsibility MUST cite:
   - Anchor locations (`file:line`) in at least two `cluster_files` (or one `cluster_files` entry + explored caller/callee when analyzing caller-delegated fallbacks)
   - Supporting commit SHA(s) (`commit_sha`) from `co_change_commits` demonstrating the co-modification mechanism.

## Mandatory Responsibility Categories

Classify every observed co-change driver into **exact** category strings below:

1. `Shared Data/Schema Contract`
   - Parallel structs/DTOs, serialization/deserialization logic, parser/serializer pairs, database schemas, or config schemas updated in lockstep across files.
2. `Synchronized Control Flow`
   - Multi-file conditional branches, feature flags, switch/dispatch tables, event producers/consumers, or staged pipeline steps that must always change together.
3. `System-Correctness Check / Fallback`
   - Any check, validation, guard, assertion, type coercion, default fallback, retry, or error handler verifying that the system or its inputs/configuration are working correctly.
   - **Mandatory Extra Fields for this category**:
     - `enforcement_stage`: MUST be exact `static`, `startup`, or `runtime` describing where the check currently executes.
     - `caller_fallback_present`: `true` | `false` — specifically inspect whether **server-lifetime or long-lived object construction** delegates fallback handling (returning `null`/`None`/degraded stub or forcing callers to `try/catch` or branch on initialization failure) to callers. Record every observed caller fallback location (`file:line`).
4. `Duplicated Domain / Config Logic`
   - Repeated business rules, validation rules, constant tables, URL/path builders, or config-parsing logic copied across `cluster_files`.
5. `Incidental Co-Modification`
   - Files changing together purely due to test-vs-implementation pairing, generated/barrel re-exports, or unrelated bundled feature commits with no shared runtime/data responsibility.

## Coordinator Rejection Criteria

A `responsibility_dossier` MUST be rejected and re-run if ANY of the following occur:
- Any file in `cluster_files` is omitted from inspection.
- Any responsibility entry lacks `file:line` anchor citations or lacks a `commit_sha` from `co_change_commits`.
- Any entry uses a category outside the 5 exact categories above.
- Any `System-Correctness Check / Fallback` entry omits `enforcement_stage` (`static` | `startup` | `runtime`) or omits `caller_fallback_present`.
- A `responsibility_dossier` claims a responsibility without inspecting actual `co_change_commits` diffs.
