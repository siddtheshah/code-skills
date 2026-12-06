<!-- code-skills:v1 workflow=auto-refactor state=refactor_complete head_sha={{HEAD_SHA}} plan_hash={{PLAN_HASH}} updated_at={{UPDATED_AT}} -->

## Auto-Refactor Report — Phase 4: Execution & Verification

**Target Scope**: `{{TARGET_SCOPE}}`  
**Base Head SHA**: `{{HEAD_SHA}}`  
**Plan Hash**: `{{PLAN_HASH}}`  
**Approved Items Executed**: {{APPROVED_ITEMS_SUMMARY}}

### 1. Validation Shift-Left & Fallback Eliminations (`static` -> `startup` -> `runtime`)

{{SHIFT_LEFT_SUMMARY}}

### 2. Consolidation & Grouping Changes Applied

{{CONSOLIDATION_CHANGES_SUMMARY}}

### 3. Verification Results

| Item ID | Static Checks | Startup / Init Checks | Unit Tests | Status |
| --- | --- | --- | --- | --- |
| {{ITEM_ID}} | {{STATIC_CHECK_RESULT}} | {{STARTUP_CHECK_RESULT}} | {{UNIT_TEST_RESULT}} | {{ITEM_STATUS}} |

### 4. Deferred / Unapproved Items

{{DEFERRED_ITEMS_SUMMARY}}

### 5. Next Steps

- Review the resulting diff or run the `code-review` workflow against the refactored branch before merging.
