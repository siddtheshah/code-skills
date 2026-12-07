<!-- code-skills:v1 workflow=auto-refactor state=refactor_complete head_sha={{HEAD_SHA}} plan_hash={{PLAN_HASH}} updated_at={{UPDATED_AT}} -->

## Auto-Refactor Report — Phase 4: Execution, Verification & PR Delivery

**Target Scope**: `{{TARGET_SCOPE}}`  
**Base Branch**: `{{BASE_BRANCH}}`  
**Refactor Branch**: `{{REFACTOR_BRANCH}}`  
**Base Head SHA**: `{{HEAD_SHA}}`  
**Plan Hash**: `{{PLAN_HASH}}`  
**PR Delivery Mode**: {{PR_DELIVERY_MODE}}  
**Items Executed**: {{APPROVED_ITEMS_SUMMARY}}

### 1. Intent, Co-Change Justification & Contract Deltas

{{CONTRACT_DELTA_SUMMARY}}

### 2. Validation Shift-Left & Fallback Eliminations (`static` -> `startup` -> `runtime`)

{{SHIFT_LEFT_SUMMARY}}

### 3. Consolidation & Grouping Changes Applied

{{CONSOLIDATION_CHANGES_SUMMARY}}

### 4. Verification Results & Commits

| Item ID | Commit SHA | Static Checks | Startup / Init Checks | Unit Tests | Status |
| --- | --- | --- | --- | --- | --- |
| {{ITEM_ID}} | {{COMMIT_SHA}} | {{STATIC_CHECK_RESULT}} | {{STARTUP_CHECK_RESULT}} | {{UNIT_TEST_RESULT}} | {{ITEM_STATUS}} |

### 5. Deferred / Unapproved Items

{{DEFERRED_ITEMS_SUMMARY}}

### 6. Next Steps

- Review the diffs, contract deltas, and verification checks in this PR (or run the `code-review` workflow against it) before human approval and merge.
