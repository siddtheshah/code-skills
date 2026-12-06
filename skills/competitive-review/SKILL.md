---
name: competitive-review
description: Run competitive architectural and simplification review using ADRs, falsify necessity of every piece of new code, and emit comments strictly aligned with approved intent.
layer: skill
inputs:
  - approved_intent
  - fact_dossier
  - adr_context_brief
  - full_diff
  - claim_audit_table
outputs:
  - discrepancies
  - falsification_table
  - simplification_alternatives
  - review_comments
---

# Skill: competitive-review

Execute the **Competitive Subphase** using a strong reasoning agent. Challenge unnecessary complexity, check compliance with ADRs and existing context, falsify the necessity of every piece of new code, and ensure every emitted comment strictly respects the locked intended behavior (`approved_intent`: human-approved for gated PRs, or audited & verified for exempt PRs).

## Mandatory 4-Step Procedure

### Step 1: Reconcile Actual Behavior vs. Approved Intent

Compare every item in `fact_dossier` (`Assumptions`, `Storage Formats`, `Side Effects`) against `approved_intent`:
- Identify actual behaviors that **contradict**, **undermine**, or **go beyond** the human-approved intended behavior.
- Flag silent assumption mismatches, incompatible `Storage Formats`, unguarded `Upstream` dependencies, unintended `Downstream` side effects, and `Upstream/Downstream` round-trip/re-import hazards (version skew, partial writes, lossy round-trips).

### Step 2: ADR & Context Alternative Analysis

Using `adr_context_brief` and `full_diff`:
- Check whether the implementation violates or bypasses any ADR or established repository convention.
- Identify alternative designs (e.g., reusing existing utilities, parameterizing existing paths, simplifying data flow) that achieve the **exact same approved intended behavior** more cleanly or with lower complexity.

### Step 3: New-Code Necessity Falsification (Mandatory)

Enumerate **every distinct piece of new code** introduced in `full_diff` — including every new file, class, function, helper, wrapper, abstraction layer, configuration key, storage format, and non-trivial branch.

For **each** piece of new code `<unit>` (`file:line`):
1. Formulate the **implicit necessity assumption**:
   > *"A separate piece of new code (`<unit>`) was necessary to perform the approved intended behavior."*
2. Actively attempt to **falsify** that assumption by testing:
   - Can an existing utility/helper in `adr_context_brief.existing_primitives` perform this directly?
   - Can an existing function/table/config handle this via parameterization or a small unified code path instead of a separate unit?
   - Is this wrapper/indirection/intermediate format redundant?
   - Does removing or collapsing `<unit>` still deliver 100% of `approved_intent` with less code and fewer failure modes?
3. Record a strict verdict for every enumerated unit in `falsification_table`:
   - `Falsified` — State the concrete simpler alternative that satisfies the approved behavior without this separate new code.
   - `Survived` — State concisely why no simpler/existing alternative suffices.

### Step 4: Approved-Intent Alignment Filter (Hard Gate)

Before adding ANY finding or recommendation to `review_comments`:
1. Verify that the comment's goal **strictly follows `approved_intent`**.
2. If a comment challenges *whether* the approved behavior should exist (rather than *how* to implement it safely, cleanly, and simply), **discard it**.
3. If an alternative design changes external behavior outside `approved_intent`, **discard or narrow it** so it preserves the approved behavior intact.

## Output Validation Rules

- If `approved_intent` is missing or neither human-approved nor exemption-verified, fail loudly and stop immediately.
- Surface any `Unverified` or `Refuted` claim from `claim_audit_table` in `review_comments`.
- Every item in `falsification_table` MUST correspond to concrete `file:line` new code in `full_diff`.
- Every emitted comment in `review_comments` MUST cite `file:line`, severity (`blocking` | `suggestion` | `nit`), classified impact (`Upstream` / `Downstream` / `Upstream/Downstream` where applicable), and a brief confirmation of alignment with `approved_intent`.
