---
name: intent-extraction
description: Identify the intended behavior change, assess intent clarity, and locate justification (including experimentation) before quality review.
layer: skill
inputs:
  - pr_metadata
  - linked_issues
  - commits
  - diff_overview
  - adr_snippets
outputs:
  - intended_behavior
  - intent_clarity
  - ambiguities
  - justification_status
  - justification_evidence
  - human_gate_required
  - exemption_category
  - has_external_dependency_behavior_change
  - claims_to_audit
  - evidence_required
  - expected_evidence_type
  - evidence_status
  - verification_evidence_summary
  - intent_hash
---

# Skill: intent-extraction

Extract the **intended behavior change** and its **justification** so a human can review and approve the intent before full quality review begins.

## Core Principles

1. **Intended Behavior != Implementation Details**: Describe *what externally observable behavior, contract, state transition, API, or operational outcome* the change is meant to produce — NOT a file-by-file list of functions or classes added.
2. **Never Guess Ambiguous Intent**: If the PR description, commits, and code conflict or leave key behavioral questions unanswered, mark `intent_clarity: unclear` and enumerate the exact questions for the human.
3. **Justification Search & Experimentation Validity**: Actively search for *why* this change is being made. **Experimentation** (prototypes, A/B tests, feature-flagged trials, spikes, hypothesis testing, benchmark probes) IS a **valid justification**.

## Procedure

### 1. Gather Evidence Sources

Inspect, in priority order:
1. Linked issues / tickets (`closingIssuesReferences` or issue links in PR body).
2. PR title and PR body.
3. Commit messages (`commits`).
4. Relevant ADRs or design docs referenced by the PR (`adr_snippets`).
5. High-level `diff_overview` (changed file paths and diff summary) strictly to cross-check whether the claimed intent covers all major areas touched.

### 2. Synthesize Intended Behavior

Produce:
- `intended_behavior`: 2–5 crisp bullet points describing the target behavior change, scope boundaries, and non-goals (if stated).
- `intent_clarity`:
  - `clear`: Intended observable behavior and scope are unambiguous and consistent across available evidence.
  - `unclear`: Description is missing, vague (e.g., "fix stuff", "refactor"), contradicts the touched files, or leaves critical behavioral edge cases undefined.
- `ambiguities`: Concrete list of unanswered questions the human must clarify if `intent_clarity == unclear` (empty list `[]` if `clear`).

### 3. Evaluate Justification

Search all evidence sources for why the behavior change is needed.

Valid `justification_type` categories:
- `bugfix` (reproduction, incident, failing test, incorrect behavior)
- `feature` (user/product requirement, issue specification)
- `experimentation` (A/B test, spike, prototype, hypothesis validation, exploratory toggle — explicitly valid!)
- `refactor` / `tech_debt` (maintainability, deletion of dead code, dependency migration)
- `quality` / `latency` / `cost` / `performance` / `reliability` (output quality, latency, throughput, token/compute/memory cost, fault tolerance)
- `security` / `compliance` (vulnerability mitigation, access control, policy)

Set:
- `justification_status`:
  - `found`: Concrete rationale located. Record `justification_type` and `justification_evidence` citing the exact source (issue ID, PR section, commit, or ADR).
  - `missing`: No valid rationale found across PR body, linked issues, commits, or ADRs. **MUST be flagged prominently** for human review.

### 4. Evaluate Human-Gate Exemption, External Dependencies & Auditable Claims

Determine whether Phase 1 requires pausing for human approval:

1. Assess `has_external_dependency_behavior_change` (`true` | `false`):
   - Set to `true` if the PR introduces or alters behavior involving **external dependencies** (third-party packages/manifests, external APIs/SDKs/cloud services, external DB or CLI/process calls, or external dependency contracts/auth/retries).
   - **Hard Rule**: Behavior changes involving external dependencies ALWAYS require human review (`human_gate_required: true`), even if no structured data behavior changes or the change is a quality/latency/cost optimization.
2. Classify `exemption_category` as **exact** value from:
   - `no_structured_data_behavior_change` — PR introduces no structured data behavior changes (no schema, serialization, storage format, structured API/payload contract, or structured data transformation behavior changes).
   - `quality_latency_cost_optimization` — PR is solely a quality, latency, or cost optimization preserving external structured data contracts.
   - `none` — PR introduces structured data behavior changes, or cannot be cleanly classified as exempt.
3. Compute `human_gate_required`:
   - `false` ONLY when ALL four conditions hold:
     1. `intent_clarity == clear`
     2. `justification_status == found`
     3. `has_external_dependency_behavior_change == false`
     4. `exemption_category` is `no_structured_data_behavior_change` or `quality_latency_cost_optimization`
   - `true` in all other cases.
4. Extract `claims_to_audit`:
   - If `human_gate_required == false`, list every explicit or implicit claim (the no-structured-data-behavior-change or optimization claim, no-external-dependency-change claim, and every stated quality, latency, or cost improvement) for mandatory auditing and verification in Phase 2. Otherwise set `[]`.

### 5. Assess Verification Evidence Requirement & Presence (Blocking Pre-Intent Gate)

When `code_review.require_verification_evidence == true`, determine what verification evidence is required based on the type of change and whether it is present across the PR body, PR comments, linked artifacts/screenshots, and diff/tests:

1. **Flag / Config / Default-Only Exemption** (`code_review.exempt_evidence_for_flag_config_default_changes == true`):
   - If the diff is strictly a **flag, configuration value, or default-value change** (without introducing or altering runtime logic, algorithms, APIs, or UI behavior beyond the flag/config/default itself):
     - Set `evidence_required: false`, `expected_evidence_type: none`, `evidence_status: not_required`.
2. **All Other Changes (`evidence_required: true`) — Evidence Depends on Change Type**:
   - **Hard-verifiable changes** (backend/core logic, algorithms, parsers, APIs, data/storage transformations, bug fixes, validation rules, refactors):
     - Set `expected_evidence_type: automated_tests` — passing unit/integration tests (or reproducible test command + output) are sufficient.
   - **Less hard-verifiable / visual / interactive changes** (UI layout, styling, visual states, interactive user flows, dashboards, UX changes):
     - Set `expected_evidence_type: screenshots_or_artifacts` — concrete screenshots, recordings, or visual artifacts are required.
   - **Mixed changes** (spanning both hard-verifiable logic and visual/UI behavior):
     - Set `expected_evidence_type: tests_and_screenshots` — both automated tests and screenshots/visual artifacts are required.
3. **Evaluate `evidence_status`**:
   - `present`: Concrete verification evidence matching `expected_evidence_type` is present in the PR diff/body/comments/artifacts. Cite exact sources in `verification_evidence_summary`.
   - `missing`: Required verification evidence matching `expected_evidence_type` is absent or unsubstantiated. Explain exactly what is missing in `verification_evidence_summary`.
   - **Blocking Rule**: When `evidence_required == true` and `evidence_status == missing`, the PR **CANNOT** advance to `awaiting_intent_approval` (or Phase 2); the workflow MUST block at `awaiting_evidence`.

### 6. Compute Deterministic `intent_hash`

Compute a 12-character lowercase hex fingerprint (`[0-9a-f]{12}`) over the normalized `intended_behavior` + `justification_status` string (for example, first 12 hex characters of SHA-256 of canonical UTF-8 text) so downstream state markers can detect if the approved intent changes.

## Output Validation Rules

- If `pr_metadata` and `diff_overview` are both empty, fail loudly and stop.
- Never silently mark `justification_status: found` without citing concrete `justification_evidence`.
- Never silently mark `evidence_status: present` without citing concrete `verification_evidence_summary` matching `expected_evidence_type`.
