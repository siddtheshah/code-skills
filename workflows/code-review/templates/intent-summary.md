<!-- code-skills:v1 workflow=code-review state=awaiting_intent_approval head_sha={{HEAD_SHA}} intent_hash={{INTENT_HASH}} updated_at={{UPDATED_AT}} -->

## Code Review — Phase 1: Intended Behavior & Justification Summary

**PR / Target**: {{TARGET_REF}}  
**Head SHA**: `{{HEAD_SHA}}`  
**Intent Clarity**: `{{INTENT_CLARITY}}` (`clear` | `unclear`)  
**Justification Status**: `{{JUSTIFICATION_STATUS}}` (`found` | `missing`)  
**Exemption Evaluation**: `{{EXEMPTION_CATEGORY}}` (`none` | `no_structured_data_behavior_change` | `quality_latency_cost_optimization`)  
**External Dependency Behavior Change**: `{{HAS_EXTERNAL_DEPENDENCY_BEHAVIOR_CHANGE}}` (`true` | `false`)  
**Verification Evidence**: `{{EVIDENCE_STATUS}}` (`present` | `not_required`) — `{{EXPECTED_EVIDENCE_TYPE}}` ({{VERIFICATION_EVIDENCE_SUMMARY}})

> [!IMPORTANT]
> Full quality review is paused pending human agreement on the intended behavior below.
> *(If triggered by `HAS_EXTERNAL_DEPENDENCY_BEHAVIOR_CHANGE == true`: **External Dependency Gate** — behavior changes involving external dependencies always require human review.)*
> *(If escalated from Phase 2B Claim Audit: **Exemption Falsified** — observed code facts contradicted the proposed exemption: {{EXEMPTION_FALSIFICATION_EVIDENCE}}.)*
> *(If `JUSTIFICATION_STATUS` is `missing`: **Justification Flag** — no clear rationale was found in the PR description, linked issues, commits, or ADRs. Note that experimentation / prototype / hypothesis validation is a valid justification if documented.)*

### Intended Behavior Change

{{INTENDED_BEHAVIOR_BULLETS}}

### Justification

- **Status**: `{{JUSTIFICATION_STATUS}}`
- **Type**: `{{JUSTIFICATION_TYPE}}` *(e.g., `bugfix`, `feature`, `experimentation`, `refactor`, `performance`, `security`, or `none`)*
- **Evidence**: {{JUSTIFICATION_EVIDENCE}}

### Clarifying Questions (Required if `Intent Clarity` is `unclear` or `Justification Status` is `missing`)

{{AMBIGUITIES_OR_NONE}}

---

### How to Proceed

- To approve this intended behavior and start the full quality review, reply with one of: `/approve-intent`, `LGTM intent`, or `intent approved` (or react with 👍 / `+1` on this comment).
- If the intended behavior or justification above is inaccurate or incomplete, reply with the corrected intent/justification so the review aligns with your goal.
