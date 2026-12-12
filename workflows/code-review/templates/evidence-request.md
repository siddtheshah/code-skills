<!-- code-skills:v1 workflow=code-review state=awaiting_evidence head_sha={{HEAD_SHA}} intent_hash={{INTENT_HASH}} updated_at={{UPDATED_AT}} -->

## Code Review — Blocked: Verification Evidence Required

**PR / Target**: {{TARGET_REF}}  
**Head SHA**: `{{HEAD_SHA}}`  
**Evidence Status**: `{{EVIDENCE_STATUS}}` (`missing`)  
**Required Evidence Type**: `{{EXPECTED_EVIDENCE_TYPE}}` (`automated_tests` | `screenshots_or_artifacts` | `tests_and_screenshots`)

> [!CAUTION]
> This PR is **blocked from advancing to intent approval (`awaiting_intent_approval`)** because required verification evidence is missing.
> Pure flag, config, or default-value changes are exempt; all other changes require verification evidence matching the change type (automated tests for hard-verifiable logic changes, screenshots/visual artifacts for less hard-verifiable UI/interactive changes, or both for mixed changes).

### Missing Verification Evidence

{{VERIFICATION_EVIDENCE_SUMMARY}}

---

### How to Unblock

- **For `automated_tests`**: Add or update unit/integration tests covering the change and include passing test output (or reproducible command + result) in the PR.
- **For `screenshots_or_artifacts`**: Attach concrete screenshots, recordings, or visual artifacts demonstrating the change in the PR description or comments.
- **For `tests_and_screenshots`**: Provide both automated tests and screenshots/visual artifacts.
- Once matching evidence is added, re-run the review to proceed to intent approval.
