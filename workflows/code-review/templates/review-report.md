<!-- code-skills:v1 workflow=code-review state=review_complete head_sha={{HEAD_SHA}} intent_hash={{INTENT_HASH}} updated_at={{UPDATED_AT}} -->

## Code Review — Phase 2: Quality & Competitive Review

**PR / Target**: {{TARGET_REF}}  
**Head SHA**: `{{HEAD_SHA}}`  
**Approved Intent Hash**: `{{INTENT_HASH}}`  
**Human Gate Status**: {{HUMAN_GATE_STATUS}} *(e.g., `Human Approved` | `Not Required — Audited & Verified ({{EXEMPTION_CATEGORY}})`)*  
**Verification Evidence**: `{{EVIDENCE_STATUS}}` (`present` | `not_required`) — `{{EXPECTED_EVIDENCE_TYPE}}` ({{VERIFICATION_EVIDENCE_SUMMARY}})

### 1. Approved Intended Behavior Anchor

{{APPROVED_INTENT_SUMMARY}}

### 2. Actual vs. Approved Intent Reconciliation

{{ACTUAL_VS_INTENT_FINDINGS}}

### 3. Classified Impact Dossier Summary

- **Upstream** (caller/input/config/dependency assumptions):
  {{UPSTREAM_FACTS}}
- **Downstream** (output/consumer/persisted-state/emitted side effects):
  {{DOWNSTREAM_FACTS}}
- **Upstream/Downstream** (bidirectional coupling, including storage + re-import round-trips):
  {{BIDIRECTIONAL_FACTS}}

### 4. New-Code Necessity Falsification (Competitive Subphase)

Every piece of new code was evaluated against the implicit assumption: *"A separate piece of new code was necessary to perform the approved intended behavior."*

| New Code Unit (`file:line`) | Implicit Necessity Assumption | Verdict (`Falsified` / `Survived`) | Cleaner Alternative or Justification |
| --- | --- | --- | --- |
| {{UNIT_LOCATION}} | {{NECESSITY_ASSUMPTION}} | {{VERDICT}} | {{ALTERNATIVE_OR_JUSTIFICATION}} |

### 5. Claim Audit & Verification *(Required when Human Gate was Exempted)*

| Claim | Verdict (`Verified` / `Unverified` / `Refuted`) | Evidence (`file:line` / tests / benchmarks) |
| --- | --- | --- |
| {{CLAIM_TEXT}} | {{CLAIM_VERDICT}} | {{CLAIM_EVIDENCE}} |

### 6. ADR & Context Simplification Alternatives

{{ADR_ALTERNATIVES}}

### 7. Actionable Review Comments

*(All comments below strictly follow the locked intended behavior.)*

{{ACTIONABLE_COMMENTS}}
