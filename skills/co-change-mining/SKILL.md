---
name: co-change-mining
description: Mine git commit history for co-occurring file modifications, filter bulk/noise commits, compute pairwise coupling metrics, and group diffused file clusters.
layer: skill
inputs:
  - repo_root
  - config
  - target_scope
outputs:
  - co_change_clusters
  - co_change_metrics
  - excluded_noise_commits
---

# Skill: co-change-mining

Mine commit history across `repo_root` (scoped optionally to `target_scope`) to uncover files that repeatedly change together across independent commits — the primary empirical signal for **diffused responsibilities**.

## Bundled Python Helper

Use the zero-dependency standard-library helper [`scripts/mine_co_changes.py`](scripts/mine_co_changes.py) to execute precondition validation, rename-aware `git log` extraction, noise filtering, pairwise metric computation, and connected-component clustering deterministically:

```powershell
python skills/co-change-mining/scripts/mine_co_changes.py --repo-root <repo_root> --config <config.yaml> [--scope <path> ...] [--format json|markdown]
```

If invoked from another repo where `code-skills` is vendored or submoduled, point to `<code-skills-path>/skills/co-change-mining/scripts/mine_co_changes.py` and pass `--config <code-skills-path>/config.yaml`. The script emits JSON (or Markdown) containing `co_change_clusters`, `co_change_metrics`, and `excluded_noise_commits`, and exits non-zero on invalid config, non-git directories, or insufficient commit history.

## Precondition & Input Validation (Fail Loudly)

1. Verify `repo_root` is inside a valid git work tree:
   ```text
   git -C <repo_root> rev-parse --is-inside-work-tree
   ```
   If git is unavailable or `repo_root` is not a git repository, fail loudly and stop immediately.
2. Validate `config.auto_refactor` thresholds strictly:
   - `history_commit_limit`: integer `> 0`
   - `min_co_change_commits`: integer `> 0`
   - `min_co_change_confidence_pct`: integer with `0 < min_co_change_confidence_pct <= 100`
   - `max_files_per_commit`: integer `> 0`
   - `exclude_path_patterns`: non-empty list of path/glob patterns
   If any required config field is missing, non-integer, or out of bounds, fail loudly without substituting defaults.
3. Inspect available non-merge commit count up to `history_commit_limit`. If total available non-merge commits is less than `min_co_change_commits`, fail loudly and report insufficient commit history (`available_commits < min_co_change_commits`).

## Procedure

### 1. Extract Commit History (Read-Only)

Run read-only git log extraction:
```text
git -C <repo_root> log --no-merges --numstat --format="COMMIT %H %s" -n <history_commit_limit> -- <target_scope>
```
Track file renames carefully (`--follow` or `-M` when validating historical continuity of moved files) so renamed files are not fragmented across artificial paths when `git log -M` resolves them cleanly.

### 2. Filter Noise & Bulk Commits

Before computing co-occurrence pairs, filter out noisy commits and non-source artifacts and record every excluded commit in `excluded_noise_commits` with its explicit exclusion reason:
- **Bulk commits**: Exclude any commit touching more than `max_files_per_commit` non-excluded files (for example, repo-wide formatting sweeps, initial imports, or mechanical mass-renames).
- **Excluded path patterns**: Strip files matching `config.auto_refactor.exclude_path_patterns` (lockfiles, minified bundles, generated docs) before counting commit touch cardinality and pairing.
- **Non-informative touches**: Exclude binary-only or deleted-only file entries that no longer exist in `HEAD` (keep deleted paths noted only if they explain historical refactoring).
- **Single-file commits**: Commits touching fewer than 2 remaining files contribute to per-file `commits_a` / `commits_b` totals (denominator) but generate no co-change pair.

### 3. Compute Pairwise Co-Change Metrics

For every unordered file pair `(file_a, file_b)` appearing together in at least one retained commit:
- `commits_a`: total retained commits touching `file_a`
- `commits_b`: total retained commits touching `file_b`
- `co_change_count`: retained commits touching BOTH `file_a` and `file_b` (must satisfy `1 <= co_change_count <= min(commits_a, commits_b)`)
- `confidence_a_to_b_pct`: `round((co_change_count / commits_a) * 100)`
- `confidence_b_to_a_pct`: `round((co_change_count / commits_b) * 100)`
- `max_confidence_pct`: `max(confidence_a_to_b_pct, confidence_b_to_a_pct)`
- `jaccard_pct`: `round((co_change_count / (commits_a + commits_b - co_change_count)) * 100)`

Retain a pair `(file_a, file_b)` as a qualified co-change edge ONLY when BOTH hold:
- `co_change_count >= min_co_change_commits`
- `max_confidence_pct >= min_co_change_confidence_pct`

### 4. Form Ranked Co-Change Clusters

Group connected/overlapping qualified edges into `co_change_clusters`:
- Assign deterministic IDs (`C1`, `C2`, ...) ranked by highest `co_change_count`, then highest `max_confidence_pct`, then `jaccard_pct`.
- For each cluster record:
  - `cluster_id`
  - `cluster_files`: sorted list of participating file paths currently present in `HEAD`
  - `pairwise_metrics`: qualified edges inside the cluster with `co_change_count`, `commits_a`, `commits_b`, `max_confidence_pct`, and `jaccard_pct`
  - `co_change_commits`: list of `{commit_sha, subject, files_touched}` for commits where 2+ `cluster_files` changed together

If zero pairs meet the thresholds, return an empty `co_change_clusters` list alongside `co_change_metrics` (summary counts and top sub-threshold pairs) and `excluded_noise_commits` — never fabricate clusters.
