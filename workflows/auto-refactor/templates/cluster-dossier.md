# Cluster Responsibility Dossier — Cluster `{{CLUSTER_ID}}`

- **Cluster ID**: `{{CLUSTER_ID}}`
- **Cluster Files**: {{CLUSTER_FILES}}
- **Co-Change Metrics**: {{CO_CHANGE_METRICS}}
- **Explored Supporting Files**: {{EXPLORED_FILES}} *(read-only files consulted for caller/callee or construction-fallback evidence, or `None`)*

## Observed Diffused Responsibilities

> Every row MUST cite exact `file:line` anchor locations and supporting `commit_sha` values from `co_change_commits`.
> Category MUST be exact one of: `Shared Data/Schema Contract` | `Synchronized Control Flow` | `System-Correctness Check / Fallback` | `Duplicated Domain / Config Logic` | `Incidental Co-Modification`.
> For `System-Correctness Check / Fallback`, `Enforcement Stage` MUST be `static` | `startup` | `runtime`, and caller-delegated fallbacks on server-lifetime object construction MUST be explicitly noted.

| ID | Responsibility Category | Enforcement Stage (`static` / `startup` / `runtime` / `N/A`) | Anchor Locations (`file:line`) | Supporting Commits (`commit_sha`) | Mechanism & Diffusion Summary | Caller Fallback Notes (`caller_fallback_present`: `true`/`false` + `file:line`) |
| --- | --- | --- | --- | --- | --- | --- |
| {{RESPONSIBILITY_ID}} | {{RESPONSIBILITY_CATEGORY}} | {{ENFORCEMENT_STAGE}} | {{ANCHOR_LOCATIONS}} | {{COMMIT_SHAS}} | {{MECHANISM_AND_DIFFUSION_SUMMARY}} | {{CALLER_FALLBACK_NOTES}} |
