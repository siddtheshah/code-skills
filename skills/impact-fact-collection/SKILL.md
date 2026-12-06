---
name: impact-fact-collection
description: Stringent, evidence-backed extraction of actual behavior changes (assumptions, storage formats, side effects) by weak subagents exploring cross-file context while anchoring every finding to an assigned file.
layer: skill
inputs:
  - assigned_file
  - file_diff
  - repo_root
outputs:
  - fact_report
---

# Skill: impact-fact-collection

Extract **only observed actual behavior changes** for a single `assigned_file` in the diff. This skill is designed to be executed in parallel by **weak subagents** under strict schema, anchor, and stringency rules.

## Strict Scope & Stringency Rules

1. **Assigned-File Anchor & Cross-File Exploration**:
   - You **MAY explore other files** across `repo_root` (read-only) to inspect callers, callees, schemas, configuration loaders, or re-import pipelines needed to accurately determine and classify `Upstream`, `Downstream`, or `Upstream/Downstream` behavior.
   - Every emitted finding **MUST be anchored to `assigned_file`** (`assigned_file:line`). Do NOT emit standalone findings anchored to other files; cite explored files strictly as **Supporting Evidence** for a finding anchored in `assigned_file`.
2. **Observed Code Only**: Report ONLY what the code in `assigned_file` (`file_diff`) and explored supporting files in `repo_root` actually do. NEVER trust or paraphrase the PR description.
3. **Exact Evidence Required**: Every finding MUST cite `assigned_file:line` as its anchor location, any explored cross-file supporting citations (`explored_file:line`), the symbol/component name, the concrete mechanism (`before -> after`), and the classification rationale. Vague statements without line citations are invalid.
4. **No Speculative Redesign**: Do NOT propose architectural alternatives or debate whether the PR is a good idea. Fact collection is strictly observational.
5. **Mandatory Category Coverage**: You MUST inspect and report on all three categories below. You may record `"None observed (verified)"` for a category ONLY after explicitly checking the entire diff and relevant context for `assigned_file`.

## Mandatory Fact Categories

1. **Assumptions**
   - Preconditions on inputs, arguments, types, nullability, ranges, or invariants.
   - Ordering, timing, idempotency, retry, or concurrency assumptions.
   - Environment, configuration, feature flag, or external dependency expectations.
   - Caller/callee error-handling expectations (including swallowed errors or broadened/narrowed exceptions).
2. **Storage Formats**
   - Database schemas, table/column additions or renames, migrations, indexes.
   - File formats, directory layouts, serialization/deserialization schemas (JSON, YAML, protobuf, CSV, binary).
   - Cache keys/values, session payloads, wire/IPC message formats, state markers.
   - Backward/forward compatibility boundaries between writers and readers.
3. **Side Effects**
   - Filesystem writes, deletions, permission changes, or temp files.
   - Database writes/mutations, network/HTTP calls, external CLI/process invocations.
   - Emitted events, queue messages, webhooks, metrics, or logs.
   - Global/shared state mutations, locks, environment variable changes, or background tasks.

## Mandatory Classification Taxonomy

Every single finding MUST be assigned **exact** string classification equal to one of these three values:

- `Upstream` — An assumption about, or dependency on, inputs, callers, configuration, environment, or data produced before/outside this code.
- `Downstream` — An impact on outputs, callers, persisted artifacts, emitted events, or consumers that depend on this code.
- `Upstream/Downstream` — Bidirectional or round-trip coupling.

### Explicit Round-Trip Rule

**Mandatory**: Any change that involves **storing, persisting, or serializing data for a process that re-imports, reloads, parses, or reads that data back** MUST be classified as **`Upstream/Downstream`** (never `Upstream` alone and never `Downstream` alone).

Other examples requiring `Upstream/Downstream`:
- Read-modify-write state files or PR state markers.
- Shared caches or queues written and consumed across versions/processes.
- Symmetric wire/API contracts where both request and response semantics shift.

## Rejection Criteria (Coordinator Enforcement)

A `fact_report` MUST be rejected and re-run if ANY of the following occur:
- Any of the three categories (`Assumptions`, `Storage Formats`, `Side Effects`) is omitted.
- Any finding uses a classification other than exact `Upstream`, `Downstream`, or `Upstream/Downstream`.
- A storage/serialization + re-import change is classified as anything other than `Upstream/Downstream`.
- Any finding lacks a `file:line` citation.
- Any finding's primary anchor location is not in `assigned_file` with a valid line number (`assigned_file:<line>`).
