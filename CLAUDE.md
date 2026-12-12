# Claude Code Instructions

This repository is a zero-dependency autonomous file-based plugin (`code-skills`).

Read and follow [`ENTRYPOINT.md`](ENTRYPOINT.md) as the canonical specification for configuration, task resolution, two-layer workflows/skills, and invariants.

## Repository Change Process (Dogfooding `code-review`)

All changes to this repository MUST follow this repo's own [`code-review`](workflows/code-review/WORKFLOW.md) workflow before merging to `master`:

1. **Branch Isolation**: Develop changes on a feature branch rather than committing unreviewed changes directly to `master`.
2. **Verification Evidence Before Intent Approval**: Provide matching verification evidence before requesting intent approval (`python -m unittest discover -s tests -v` for hard-verifiable changes; screenshots/artifacts for visual/interactive changes; pure flag/config/default changes are exempt). Without required evidence, the change is blocked at `awaiting_evidence`.
3. **Run `code-review` to `review_complete`**: Execute [`workflows/code-review/WORKFLOW.md`](workflows/code-review/WORKFLOW.md) (against the GitHub PR or local `git diff master...HEAD`) and satisfy all Phase 1 (`awaiting_evidence` / `awaiting_intent_approval`) and Phase 2 (fact collection, claim audit, competitive review) gates before merging to `master`.
