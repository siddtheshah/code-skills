---
name: validation-delegation-audit
description: Audit system-correctness checks against the strict static -> startup -> runtime priority hierarchy, eliminate caller-delegated server-lifetime construction fallbacks, and replace genuine user-error fallbacks with explicit throws.
layer: skill
inputs:
  - responsibility_dossier
  - adr_context_brief
  - repo_root
outputs:
  - delegation_audit_findings
---

# Skill: validation-delegation-audit

Audit every `System-Correctness Check / Fallback` (and related error-handling/validation responsibilities) in `responsibility_dossier` to eliminate diffused validation and fallback responsibilities across the codebase.

## Precondition Validation (Fail Loudly)

- Verify `responsibility_dossier` is non-empty and schema-valid (every correctness-check entry has `enforcement_stage` in `{static, startup, runtime}`, `file:line` citations, and `caller_fallback_present`).
- If `responsibility_dossier` is missing, empty, or violates schema, fail loudly and stop immediately — never invent checks or silently skip malformed entries.

## Core Principles & Priority Rules

### 1. Strict Validation Delegation Priority Order (`static` > `startup` > `runtime`)

Every responsibility that checks whether the system, its configuration, or its contracts are working correctly MUST be delegated in strict priority order:

1. **`static` (Priority 1 — Highest Preference)**:
   - Enforce invariants at compile/lint/build/schema time whenever possible: strong types, non-nullable fields, discriminated unions, exhaustiveness checks, schema/IDL validators, static analyzers, or build-time checks.
   - Eliminates both `startup` and `runtime` checking code as well as downstream defensive branches.
2. **`startup` (Priority 2)**:
   - When correctness depends on environment, configuration, dependency wiring, or resource initialization that cannot be verified statically, validate ONCE during process/server startup or object graph construction and **throw an explicit error immediately on failure**.
3. **`runtime` (Priority 3 — Last Resort)**:
   - Permit `runtime` validation ONLY when the condition genuinely depends on dynamic per-request/per-event runtime inputs or transient external operational state that cannot be known at `static` or `startup` time.

A refactoring recommendation MUST NEVER shift a check rightward (lower priority, e.g., `static -> startup` or `startup -> runtime`).

### 2. Server-Lifetime Object Construction Rule

**Fallbacks on server-lifetime object construction MUST NOT be delegated to object callers.**
- Flag any server-lifetime / singleton / service / client / store constructor or factory that returns `null`/`None`/uninitialized handles, silently falls back to a degraded/default implementation, or defers readiness checks so callers must repeatedly check `is_ready()`, handle initialization errors, or implement fallback branches (`caller_fallback_locations`).
- Required remediation: Validate required dependencies/configuration during **`startup`** construction and **throw an explicit error** if construction fails, guaranteeing every caller receives a valid, initialized object without fallback branches.

### 3. Fail-Fast Error-Throwing Responsibility-Reduction Rule

Throwing explicit, well-typed errors is a primary mechanism to eliminate diffused fallback behavior inside the system — **so long as the failure is genuinely a user/configuration error or internal invariant violation**, rather than a legitimate operational condition.

Classify every audited check's `failure_source` into **exact** one of:
- `genuine_user_error`: Invalid CLI flags, missing/malformed user config, invalid caller arguments violating documented API preconditions, missing required environment variables.
  - **Action**: Eligible to shift left (`static` or `startup`) or throw explicitly at the boundary and **delete** all internal fallback behavior and downstream defensive checks.
- `internal_invariant_violation`: Corrupted internal state, impossible enum branches, developer wiring bugs, contract mismatches between internal modules.
  - **Action**: Eligible to enforce via `static` types or fail loudly at `startup` / boundary assertion and **delete** fallback evasion.
- `legitimate_operational_condition`: Transient network timeouts, upstream 5xx/rate limits, expected cache misses, user-cancellable I/O, or explicitly documented domain retry/degradation requirements in `adr_context_brief`.
  - **Action**: MUST remain at `runtime` — do NOT replace required operational resilience with an unhandled crash; instead consolidate scattered operational handling cleanly at a single boundary if diffused.

## Output Schema (`delegation_audit_findings`)

For each audited correctness check or fallback responsibility, emit:
- `responsibility_id`: matching ID from `responsibility_dossier`
- `anchor_locations`: exact `file:line` list
- `current_stage`: `static` | `startup` | `runtime`
- `target_stage`: `static` | `startup` | `runtime` (strictly `priority(target_stage) <= priority(current_stage)`)
- `failure_source`: `genuine_user_error` | `internal_invariant_violation` | `legitimate_operational_condition`
- `server_lifetime_caller_fallback`: `true` | `false`
- `caller_fallback_locations`: list of `file:line` where callers carry fallback/null-check branches
- `recommended_action`: concrete shift-left, startup-throw, or consolidation action
- `contract_delta`: explicit description of the behavioral change (e.g., *"Silent fallback to default client -> throws StartupConfigError on missing API_KEY during server startup; removes 4 caller fallback branches"*).
