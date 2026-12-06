---
name: context-discovery
description: Gather relevant ADRs, architectural documentation, and existing reusable code primitives from the repository prior to competitive review.
layer: skill
inputs:
  - config
  - touched_files
  - fact_dossier
outputs:
  - adr_context_brief
---

# Skill: context-discovery

Collect architectural context and existing repository abstractions relevant to the changes observed in the `fact_dossier`.

## Procedure

### 1. Inspect Configured ADR & Doc Paths

Read `context.adr_paths` and `context.doc_paths` from [`config.yaml`](../../config.yaml):
- List files present in each existing path.
- If a configured path does not exist in the target repository, record `"Not present in target repo: <path>"` (do not crash on absent optional doc directories; DO fail loudly if `config.yaml` itself is missing or malformed).

### 2. Filter Relevant ADRs & Architectural Constraints

Read ADRs and architecture docs that relate to:
- Modules or directories overlapping `touched_files`.
- Storage formats, schemas, serialization, or state persistence noted in `fact_dossier`.
- Cross-cutting concerns (error handling, retries, concurrency, auth, CLI contracts, plugin boundaries).

Extract concrete constraints, superseded patterns, and binding architectural decisions with exact file paths and ADR IDs/headings.

### 3. Scan for Existing Reusable Primitives & Patterns

Search neighboring modules and shared utilities around `touched_files` for:
- Existing helper functions, classes, validators, serializers, or adapters that already solve part or all of the new behavior.
- Existing configuration patterns or extension points that could absorb the change without introducing parallel abstractions.

### 4. Emit `adr_context_brief`

Return a structured brief containing:
1. `checked_paths`: Paths inspected and which existed.
2. `applicable_adrs`: List of `{adr_id_or_path, rule_or_decision, relevance_to_diff}`.
3. `existing_primitives`: List of `{symbol, file_line, capability, overlap_with_diff}`.
4. `repo_conventions`: Key patterns observed in neighboring code.
