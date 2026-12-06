"""Zero-dependency co-change mining helper for the code-skills auto-refactor workflow."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import fnmatch
import itertools
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from typing import Sequence

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.yaml"


@dataclass(frozen=True)
class CoChangeConfig:
    """Strictly validated auto_refactor configuration parameters for co-change mining."""

    history_commit_limit: int
    min_co_change_commits: int
    min_co_change_confidence_pct: int
    max_files_per_commit: int
    exclude_path_patterns: tuple[str, ...]


@dataclass(frozen=True)
class NumstatEntry:
    """Single file touch entry parsed from git log --numstat -z."""

    path: str
    old_path: str | None
    is_binary: bool


@dataclass(frozen=True)
class RawCommit:
    """Single non-merge commit record extracted from git log."""

    commit_sha: str
    subject: str
    entries: tuple[NumstatEntry, ...]


def parse_simple_yaml_mapping(lines: Sequence[str]) -> dict[str, object]:
    """Parse a strict, tab-free YAML subset (mappings, nested mappings, lists, scalars)."""
    result: dict[str, object] = {}
    stack: list[tuple[int, dict[str, object] | list[object]]] = [(-1, result)]

    idx = 0
    while idx < len(lines):
        raw_line = lines[idx]
        idx += 1
        if "\t" in raw_line:
            raise ValueError(f"Tab character not allowed in YAML: {raw_line!r}")
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        indent = len(raw_line) - len(raw_line.lstrip(" "))
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()

        current_container = stack[-1][1]
        if stripped.startswith("- "):
            if not isinstance(current_container, list):
                raise ValueError(f"List item outside list context: {raw_line!r}")
            item_val = stripped[2:].strip().strip('"').strip("'")
            current_container.append(item_val)
            continue

        if ":" not in stripped:
            raise ValueError(f"Expected key: value pair, got: {raw_line!r}")
        key, _, raw_val = stripped.partition(":")
        key = key.strip()
        val = raw_val.strip()

        if not isinstance(current_container, dict):
            raise ValueError(f"Mapping key inside list context: {raw_line!r}")
        if key in current_container:
            raise ValueError(f"Duplicate YAML key: {key!r}")

        if val == "":
            next_container: dict[str, object] | list[object] = {}
            lookahead = idx
            while lookahead < len(lines):
                la_stripped = lines[lookahead].strip()
                if la_stripped and not la_stripped.startswith("#"):
                    if la_stripped.startswith("- "):
                        next_container = []
                    break
                lookahead += 1
            current_container[key] = next_container
            stack.append((indent, next_container))
        else:
            if val in ("true", "false"):
                current_container[key] = val == "true"
            elif val.isdigit():
                current_container[key] = int(val)
            else:
                current_container[key] = val.strip('"').strip("'")

    return result


def _require_strict_int(mapping: dict[str, object], key: str) -> int:
    """Extract an integer field, explicitly rejecting missing keys and booleans."""
    if key not in mapping:
        raise ValueError(f"Missing required config.auto_refactor field: {key!r}")
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"config.auto_refactor.{key} must be an integer, got {value!r}"
        )
    return value


def load_auto_refactor_config(config_path: Path) -> CoChangeConfig:
    """Load and strictly validate auto_refactor co-change thresholds from config.yaml."""
    if not config_path.is_file():
        raise ValueError(f"Config file not found: {config_path}")
    raw_config = parse_simple_yaml_mapping(
        config_path.read_text(encoding="utf-8").splitlines()
    )
    auto_refactor = raw_config.get("auto_refactor")
    if not isinstance(auto_refactor, dict):
        raise ValueError("Missing or invalid 'auto_refactor' mapping in config.yaml")

    history_commit_limit = _require_strict_int(auto_refactor, "history_commit_limit")
    min_co_change_commits = _require_strict_int(auto_refactor, "min_co_change_commits")
    min_co_change_confidence_pct = _require_strict_int(
        auto_refactor, "min_co_change_confidence_pct"
    )
    max_files_per_commit = _require_strict_int(auto_refactor, "max_files_per_commit")

    if history_commit_limit <= 0:
        raise ValueError("history_commit_limit must be > 0")
    if min_co_change_commits <= 0:
        raise ValueError("min_co_change_commits must be > 0")
    if not (0 < min_co_change_confidence_pct <= 100):
        raise ValueError("min_co_change_confidence_pct must be in (0, 100]")
    if max_files_per_commit <= 0:
        raise ValueError("max_files_per_commit must be > 0")

    raw_patterns = auto_refactor.get("exclude_path_patterns")
    if not isinstance(raw_patterns, list) or len(raw_patterns) == 0:
        raise ValueError("exclude_path_patterns must be a non-empty list of strings")
    patterns: list[str] = []
    for pat in raw_patterns:
        if not isinstance(pat, str) or not pat.strip():
            raise ValueError(
                f"Each exclude_path_patterns entry must be a non-empty string, got {pat!r}"
            )
        patterns.append(pat)

    return CoChangeConfig(
        history_commit_limit=history_commit_limit,
        min_co_change_commits=min_co_change_commits,
        min_co_change_confidence_pct=min_co_change_confidence_pct,
        max_files_per_commit=max_files_per_commit,
        exclude_path_patterns=tuple(patterns),
    )


def _run_git(repo_root: Path, args: Sequence[str]) -> str:
    """Run a read-only git command in repo_root and fail loudly on non-zero exit."""
    completed = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(
            f"git {' '.join(args)} failed in {repo_root} (exit {completed.returncode}): {stderr}"
        )
    return completed.stdout


def verify_git_worktree(repo_root: Path) -> None:
    """Verify that repo_root is an existing directory inside a git work tree."""
    if not repo_root.is_dir():
        raise ValueError(f"repo_root does not exist or is not a directory: {repo_root}")
    out = _run_git(repo_root, ["rev-parse", "--is-inside-work-tree"]).strip()
    if out != "true":
        raise RuntimeError(
            f"Expected git work tree at {repo_root}, got rev-parse output: {out!r}"
        )


def list_head_files(repo_root: Path) -> frozenset[str]:
    """Return the set of POSIX file paths present in HEAD."""
    raw = _run_git(repo_root, ["ls-tree", "-r", "--name-only", "-z", "HEAD"])
    if not raw:
        return frozenset()
    if not raw.endswith("\x00"):
        raise RuntimeError("Malformed git ls-tree -z output (missing trailing NUL)")
    return frozenset(p for p in raw[:-1].split("\x00") if p)


def parse_git_numstat_z(raw_output: str) -> list[RawCommit]:
    """Parse output of git log --no-merges -M --numstat -z --format=%x1e%H%x1f%s."""
    if not raw_output:
        return []
    if not raw_output.startswith("\x1e"):
        raise ValueError("Malformed git numstat output: expected leading record separator")

    commits: list[RawCommit] = []
    for record in raw_output.split("\x1e")[1:]:
        if "\x00" not in record:
            raise ValueError(f"Malformed commit record missing NUL separator: {record!r}")
        header, rest = record.split("\x00", 1)
        if "\x1f" not in header:
            raise ValueError(f"Malformed commit header missing unit separator: {header!r}")
        commit_sha, subject = header.split("\x1f", 1)
        if not commit_sha:
            raise ValueError("Commit SHA cannot be empty")

        body = rest.lstrip("\n")
        if not body:
            commits.append(RawCommit(commit_sha=commit_sha, subject=subject, entries=()))
            continue
        if not body.endswith("\x00"):
            raise ValueError(
                f"Malformed numstat body for commit {commit_sha}: missing trailing NUL"
            )

        tokens = body[:-1].split("\x00")
        entries: list[NumstatEntry] = []
        idx = 0
        while idx < len(tokens):
            fields = tokens[idx].split("\t", 2)
            if len(fields) != 3:
                raise ValueError(
                    f"Malformed numstat token in commit {commit_sha}: {tokens[idx]!r}"
                )
            added, deleted, path = fields
            is_binary = added == "-" and deleted == "-"
            if path == "":
                if idx + 2 >= len(tokens):
                    raise ValueError(
                        f"Truncated rename/copy entry in commit {commit_sha}"
                    )
                old_path = tokens[idx + 1]
                new_path = tokens[idx + 2]
                if not old_path or not new_path:
                    raise ValueError(
                        f"Empty rename path in commit {commit_sha}: {old_path!r} -> {new_path!r}"
                    )
                entries.append(
                    NumstatEntry(path=new_path, old_path=old_path, is_binary=is_binary)
                )
                idx += 3
            else:
                entries.append(
                    NumstatEntry(path=path, old_path=None, is_binary=is_binary)
                )
                idx += 1

        commits.append(
            RawCommit(commit_sha=commit_sha, subject=subject, entries=tuple(entries))
        )
    return commits


def _normalize_target_scopes(target_scope: str | Sequence[str] | None) -> list[str]:
    """Normalize optional target_scope argument into git pathspec args."""
    if target_scope is None:
        return []
    if isinstance(target_scope, str):
        stripped = target_scope.strip()
        if not stripped or stripped == ".":
            return []
        return [stripped]
    scopes: list[str] = []
    for item in target_scope:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Invalid target_scope entry: {item!r}")
        stripped = item.strip()
        if stripped != ".":
            scopes.append(stripped)
    return scopes


def extract_git_commits(
    repo_root: Path,
    history_commit_limit: int,
    target_scope: str | Sequence[str] | None = None,
) -> list[RawCommit]:
    """Extract non-merge commits with rename-aware numstat records from git log."""
    args = [
        "log",
        "--no-merges",
        "-M",
        "--numstat",
        "-z",
        "--format=%x1e%H%x1f%s",
        "-n",
        str(history_commit_limit),
    ]
    scopes = _normalize_target_scopes(target_scope)
    if scopes:
        args.append("--")
        args.extend(scopes)
    raw = _run_git(repo_root, args)
    return parse_git_numstat_z(raw)


def is_excluded_path(path: str, patterns: tuple[str, ...]) -> bool:
    """Check whether a POSIX path matches any configured exclusion glob pattern."""
    basename = PurePosixPath(path).name
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern):
            return True
        if "/" not in pattern and fnmatch.fnmatch(basename, pattern):
            return True
    return False


def mine_co_changes_from_commits(
    commits: Sequence[RawCommit],
    head_files: frozenset[str],
    config: CoChangeConfig,
) -> dict[str, object]:
    """Filter noise commits, compute pairwise metrics, and cluster co-occurring files."""
    if len(commits) < config.min_co_change_commits:
        raise ValueError(
            f"Insufficient commit history: {len(commits)} commits available, "
            f"requires at least min_co_change_commits={config.min_co_change_commits}"
        )

    rename_map: dict[str, str] = {}
    excluded_noise_commits: list[dict[str, object]] = []
    file_commit_counts: Counter[str] = Counter()
    pair_counts: Counter[tuple[str, str]] = Counter()
    retained_multi_commits: list[tuple[str, str, frozenset[str]]] = []
    retained_commits_count = 0

    for commit in commits:
        commit_files: set[str] = set()
        for entry in commit.entries:
            canonical = rename_map.get(entry.path, entry.path)
            if entry.old_path is not None:
                rename_map[entry.old_path] = canonical
            if entry.is_binary:
                continue
            if canonical not in head_files:
                continue
            if is_excluded_path(canonical, config.exclude_path_patterns):
                continue
            commit_files.add(canonical)

        if not commit_files:
            excluded_noise_commits.append(
                {
                    "commit_sha": commit.commit_sha,
                    "subject": commit.subject,
                    "files_touched_count": 0,
                    "reason": "no_eligible_head_source_files",
                }
            )
            continue

        if len(commit_files) > config.max_files_per_commit:
            excluded_noise_commits.append(
                {
                    "commit_sha": commit.commit_sha,
                    "subject": commit.subject,
                    "files_touched_count": len(commit_files),
                    "reason": "exceeds_max_files_per_commit",
                }
            )
            continue

        retained_commits_count += 1
        sorted_files = sorted(commit_files)
        for path in sorted_files:
            file_commit_counts[path] += 1

        if len(sorted_files) >= 2:
            retained_multi_commits.append(
                (commit.commit_sha, commit.subject, frozenset(sorted_files))
            )
            for file_a, file_b in itertools.combinations(sorted_files, 2):
                pair_counts[(file_a, file_b)] += 1

    qualified_edges: list[dict[str, object]] = []
    sub_threshold_edges: list[dict[str, object]] = []

    for (file_a, file_b), co_change_count in sorted(pair_counts.items()):
        commits_a = file_commit_counts[file_a]
        commits_b = file_commit_counts[file_b]
        confidence_a_to_b_pct = round((co_change_count / commits_a) * 100)
        confidence_b_to_a_pct = round((co_change_count / commits_b) * 100)
        max_confidence_pct = max(confidence_a_to_b_pct, confidence_b_to_a_pct)
        jaccard_pct = round(
            (co_change_count / (commits_a + commits_b - co_change_count)) * 100
        )

        edge = {
            "file_a": file_a,
            "file_b": file_b,
            "co_change_count": co_change_count,
            "commits_a": commits_a,
            "commits_b": commits_b,
            "confidence_a_to_b_pct": confidence_a_to_b_pct,
            "confidence_b_to_a_pct": confidence_b_to_a_pct,
            "max_confidence_pct": max_confidence_pct,
            "jaccard_pct": jaccard_pct,
        }
        if (
            co_change_count >= config.min_co_change_commits
            and max_confidence_pct >= config.min_co_change_confidence_pct
        ):
            qualified_edges.append(edge)
        else:
            sub_threshold_edges.append(edge)

    adjacency: dict[str, set[str]] = defaultdict(set)
    for edge in qualified_edges:
        file_a = str(edge["file_a"])
        file_b = str(edge["file_b"])
        adjacency[file_a].add(file_b)
        adjacency[file_b].add(file_a)

    visited: set[str] = set()
    components: list[tuple[tuple[int, int, int, list[str]], dict[str, object]]] = []

    for start_file in sorted(adjacency):
        if start_file in visited:
            continue
        queue: deque[str] = deque([start_file])
        visited.add(start_file)
        comp_files: list[str] = []
        while queue:
            current = queue.popleft()
            comp_files.append(current)
            for neighbor in sorted(adjacency[current]):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append(neighbor)

        comp_file_set = frozenset(comp_files)
        sorted_comp_files = sorted(comp_files)

        comp_edges = [
            edge
            for edge in qualified_edges
            if edge["file_a"] in comp_file_set and edge["file_b"] in comp_file_set
        ]
        comp_edges.sort(
            key=lambda e: (
                -int(e["co_change_count"]),
                -int(e["max_confidence_pct"]),
                -int(e["jaccard_pct"]),
                str(e["file_a"]),
                str(e["file_b"]),
            )
        )

        comp_commits: list[dict[str, object]] = []
        for sha, subject, touched in retained_multi_commits:
            overlap = sorted(touched & comp_file_set)
            if len(overlap) >= 2:
                comp_commits.append(
                    {
                        "commit_sha": sha,
                        "subject": subject,
                        "files_touched": overlap,
                    }
                )

        top_edge = comp_edges[0]
        rank_key = (
            -int(top_edge["co_change_count"]),
            -int(top_edge["max_confidence_pct"]),
            -int(top_edge["jaccard_pct"]),
            sorted_comp_files,
        )
        components.append(
            (
                rank_key,
                {
                    "cluster_files": sorted_comp_files,
                    "pairwise_metrics": comp_edges,
                    "co_change_commits": comp_commits,
                },
            )
        )

    components.sort(key=lambda item: item[0])
    co_change_clusters: list[dict[str, object]] = []
    for idx, (_, cluster_body) in enumerate(components, start=1):
        co_change_clusters.append(
            {
                "cluster_id": f"C{idx}",
                **cluster_body,
            }
        )

    sub_threshold_edges.sort(
        key=lambda e: (
            -int(e["co_change_count"]),
            -int(e["max_confidence_pct"]),
            -int(e["jaccard_pct"]),
            str(e["file_a"]),
            str(e["file_b"]),
        )
    )

    co_change_metrics = {
        "commits_inspected": len(commits),
        "commits_retained": retained_commits_count,
        "commits_excluded": len(excluded_noise_commits),
        "eligible_files_seen": len(file_commit_counts),
        "total_pairs_seen": len(pair_counts),
        "qualified_pairs_count": len(qualified_edges),
        "cluster_count": len(co_change_clusters),
        "top_sub_threshold_pairs": sub_threshold_edges[:5],
    }

    return {
        "co_change_clusters": co_change_clusters,
        "co_change_metrics": co_change_metrics,
        "excluded_noise_commits": excluded_noise_commits,
    }


def mine_co_changes(
    repo_root: Path,
    config_path: Path,
    target_scope: str | Sequence[str] | None = None,
) -> dict[str, object]:
    """Run full precondition validation, git mining, and co-change clustering."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    config = load_auto_refactor_config(config_path)
    head_files = list_head_files(resolved_root)
    commits = extract_git_commits(
        resolved_root,
        history_commit_limit=config.history_commit_limit,
        target_scope=target_scope,
    )
    return mine_co_changes_from_commits(commits, head_files, config)


def format_markdown_report(result: dict[str, object]) -> str:
    """Render co-change mining output as readable Markdown."""
    metrics = result["co_change_metrics"]
    clusters = result["co_change_clusters"]
    excluded = result["excluded_noise_commits"]
    assert isinstance(metrics, dict)
    assert isinstance(clusters, list)
    assert isinstance(excluded, list)

    lines = [
        "# Co-Change Mining Report",
        "",
        f"- **Commits Inspected**: {metrics['commits_inspected']}",
        f"- **Commits Retained**: {metrics['commits_retained']}",
        f"- **Commits Excluded (Noise)**: {metrics['commits_excluded']}",
        f"- **Qualified Co-Change Pairs**: {metrics['qualified_pairs_count']}",
        f"- **Clusters Formed**: {metrics['cluster_count']}",
        "",
        "## Co-Change Clusters",
        "",
    ]

    if not clusters:
        lines.append("No co-change clusters met the configured thresholds.")
    else:
        for cluster in clusters:
            lines.append(f"### Cluster `{cluster['cluster_id']}`")
            lines.append("")
            lines.append(
                "- **Files**: "
                + ", ".join(f"`{path}`" for path in cluster["cluster_files"])
            )
            lines.append("- **Pairwise Metrics**:")
            for edge in cluster["pairwise_metrics"]:
                lines.append(
                    f"  - `{edge['file_a']}` <-> `{edge['file_b']}`: "
                    f"co_change={edge['co_change_count']}, "
                    f"max_confidence={edge['max_confidence_pct']}%, "
                    f"jaccard={edge['jaccard_pct']}%"
                )
            lines.append(
                f"- **Shared Commits**: {len(cluster['co_change_commits'])}"
            )
            lines.append("")

    if excluded:
        lines.extend(["## Excluded Noise Commits", ""])
        for item in excluded:
            lines.append(
                f"- `{item['commit_sha'][:12]}` ({item['reason']}, "
                f"files={item['files_touched_count']}): {item['subject']}"
            )

    return "\n".join(lines).rstrip() + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for co-change-mining."""
    parser = argparse.ArgumentParser(
        description="Mine git commit history for co-occurring file modifications."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path("."),
        help="Path to target git repository (default: current directory).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to code-skills config.yaml.",
    )
    parser.add_argument(
        "--scope",
        nargs="*",
        default=None,
        help="Optional path(s) inside repo_root to restrict git history mining.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Output format (default: json).",
    )

    args = parser.parse_args(argv)
    result = mine_co_changes(
        repo_root=args.repo_root,
        config_path=args.config,
        target_scope=args.scope,
    )
    if args.format == "markdown":
        sys.stdout.write(format_markdown_report(result))
    else:
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
