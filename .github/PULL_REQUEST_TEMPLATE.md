## Intended Behavior Change

<!-- Describe the externally observable behavior, contract, or workflow change (not a file-by-file list). -->

- 

## Justification

<!-- Why is this change needed? (bugfix, feature, experimentation, refactor, quality/latency/cost, security) -->

- **Type**: 
- **Rationale / Linked Issue**: 

## Impact & Gate Classification

- [ ] No structured data behavior change
- [ ] Quality / latency / cost optimization only
- [ ] External dependency behavior change (always requires human intent approval)

## Verification Evidence *(Required before intent approval unless flag/config/default-only)*

<!-- Hard-verifiable changes: paste passing test command & output. Visual/interactive changes: attach screenshots/artifacts. -->

- **Evidence Type**: `automated_tests` | `screenshots_or_artifacts` | `tests_and_screenshots` | `not_required (flag/config/default-only)`
- **Evidence**:

```text
python -m unittest discover -s tests -v
```

## Code Review Process Checklist

- [ ] Developed on a feature branch (not committed directly to `master`)
- [ ] Verified under [`code-review`](../workflows/code-review/WORKFLOW.md) through `review_complete`
