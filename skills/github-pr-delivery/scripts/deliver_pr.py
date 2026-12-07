"""Zero-dependency Git branch & GitHub Pull Request delivery helper for auto-refactor."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Sequence

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.yaml"

SHA_40_RE = re.compile(r"^[0-9a-f]{40}$")
PLAN_HASH_RE = re.compile(r"^[0-9a-f]{12}$")
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
PR_URL_NUMBER_RE = re.compile(r"/pull/(\d+)(?:[/?#].*)?$")

AUTO_REFACTOR_STATE_MARKER_RE = re.compile(
    r"<!--\s*code-skills:v1\s+"
    r"workflow=auto-refactor\s+"
    r"state=(?P<state>[a-z_]+)\s+"
    r"head_sha=(?P<head_sha>[0-9a-f]{40})\s+"
    r"plan_hash=(?P<plan_hash>[0-9a-f]{12})\s+"
    r"updated_at=(?P<updated_at>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\s*-->"
)

PROTECTED_BRANCHES = frozenset({"main", "master", "HEAD"})
FORBIDDEN_REF_TOKENS = ("..", "@{", "*", "?", "[", "~", "^", ":", "\\")


@dataclass(frozen=True)
class PrDeliveryConfig:
    """Strictly validated auto_refactor PR delivery configuration from config.yaml."""

    create_pr: bool
    pr_draft: bool
    pr_remote: str
    pr_base_branch: str
    pr_branch_prefix: str
    pr_labels: tuple[str, ...] = ()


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


def _require_strict_bool(mapping: dict[str, object], section: str, key: str) -> bool:
    """Extract a strict boolean field, rejecting missing or non-bool values."""
    if key not in mapping:
        raise ValueError(f"Missing required config.{section}.{key}")
    value = mapping[key]
    if not isinstance(value, bool):
        raise ValueError(f"config.{section}.{key} must be a boolean, got {value!r}")
    return value


def _require_nonempty_str(mapping: dict[str, object], section: str, key: str) -> str:
    """Extract a strict non-empty string field."""
    if key not in mapping:
        raise ValueError(f"Missing required config.{section}.{key}")
    value = mapping[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"config.{section}.{key} must be a non-empty string, got {value!r}")
    return value


def _validate_branch_prefix(prefix: str) -> str:
    """Strictly validate auto_refactor.pr_branch_prefix."""
    if not isinstance(prefix, str) or not prefix:
        raise ValueError("config.auto_refactor.pr_branch_prefix must be a non-empty string")
    if any(ch.isspace() for ch in prefix):
        raise ValueError(
            f"config.auto_refactor.pr_branch_prefix cannot contain whitespace: {prefix!r}"
        )
    if prefix.startswith("-") or prefix.startswith("/"):
        raise ValueError(
            f"config.auto_refactor.pr_branch_prefix cannot start with '-' or '/': {prefix!r}"
        )
    if prefix.startswith("refs/"):
        raise ValueError(
            f"config.auto_refactor.pr_branch_prefix must be a branch prefix, not a full ref: {prefix!r}"
        )
    if "//" in prefix:
        raise ValueError(
            f"config.auto_refactor.pr_branch_prefix cannot contain '//': {prefix!r}"
        )
    for bad_token in FORBIDDEN_REF_TOKENS:
        if bad_token in prefix:
            raise ValueError(
                f"config.auto_refactor.pr_branch_prefix contains forbidden sequence {bad_token!r}: {prefix!r}"
            )
    if prefix.endswith(".lock") or any(seg.endswith(".lock") for seg in prefix.split("/") if seg):
        raise ValueError(
            f"config.auto_refactor.pr_branch_prefix cannot contain '.lock' segment: {prefix!r}"
        )
    if not prefix.endswith(("/", "-")):
        raise ValueError(
            f"config.auto_refactor.pr_branch_prefix must end with '/' or '-', got {prefix!r}"
        )
    return prefix


def _validate_short_branch_setting(branch_name: str, field_name: str) -> str:
    """Validate a configured short branch name (such as pr_base_branch)."""
    if not isinstance(branch_name, str) or not branch_name:
        raise ValueError(f"{field_name} must be a non-empty string")
    if any(ch.isspace() for ch in branch_name):
        raise ValueError(f"{field_name} cannot contain whitespace: {branch_name!r}")
    if branch_name.startswith("-") or branch_name.startswith("/") or branch_name.endswith("/"):
        raise ValueError(f"{field_name} has invalid leading/trailing character: {branch_name!r}")
    if branch_name.startswith("refs/"):
        raise ValueError(f"{field_name} must be a short branch name, not 'refs/...': {branch_name!r}")
    if "//" in branch_name:
        raise ValueError(f"{field_name} cannot contain '//': {branch_name!r}")
    for bad_token in FORBIDDEN_REF_TOKENS:
        if bad_token in branch_name:
            raise ValueError(
                f"{field_name} contains forbidden sequence {bad_token!r}: {branch_name!r}"
            )
    if branch_name.endswith(".lock") or any(seg.endswith(".lock") for seg in branch_name.split("/")):
        raise ValueError(f"{field_name} cannot contain '.lock' segment: {branch_name!r}")
    return branch_name


def load_pr_delivery_config(config_path: Path) -> PrDeliveryConfig:
    """Load and strictly validate auto_refactor PR delivery fields from config.yaml."""
    if not config_path.is_file():
        raise ValueError(f"Config file not found: {config_path}")
    raw_config = parse_simple_yaml_mapping(
        config_path.read_text(encoding="utf-8").splitlines()
    )
    auto_refactor = raw_config.get("auto_refactor")
    if not isinstance(auto_refactor, dict):
        raise ValueError("Missing or invalid 'auto_refactor' mapping in config.yaml")

    create_pr = _require_strict_bool(auto_refactor, "auto_refactor", "create_pr")
    pr_draft = _require_strict_bool(auto_refactor, "auto_refactor", "pr_draft")
    pr_remote = _require_nonempty_str(auto_refactor, "auto_refactor", "pr_remote")
    if any(ch.isspace() for ch in pr_remote) or pr_remote.startswith("-"):
        raise ValueError(f"Invalid config.auto_refactor.pr_remote: {pr_remote!r}")

    pr_base_branch_raw = _require_nonempty_str(
        auto_refactor, "auto_refactor", "pr_base_branch"
    )
    if pr_base_branch_raw == "auto":
        pr_base_branch = "auto"
    else:
        pr_base_branch = _validate_short_branch_setting(
            pr_base_branch_raw, "config.auto_refactor.pr_base_branch"
        )

    pr_branch_prefix = _validate_branch_prefix(
        _require_nonempty_str(auto_refactor, "auto_refactor", "pr_branch_prefix")
    )

    pr_labels: tuple[str, ...] = ()
    if "pr_labels" in auto_refactor:
        raw_labels = auto_refactor["pr_labels"]
        if not isinstance(raw_labels, list):
            raise ValueError(
                f"config.auto_refactor.pr_labels must be a list of strings, got {raw_labels!r}"
            )
        cleaned_labels: list[str] = []
        for label in raw_labels:
            if not isinstance(label, str) or not label.strip():
                raise ValueError(
                    f"Each config.auto_refactor.pr_labels entry must be a non-empty string, got {label!r}"
                )
            cleaned_labels.append(label.strip())
        pr_labels = tuple(dict.fromkeys(cleaned_labels))

    return PrDeliveryConfig(
        create_pr=create_pr,
        pr_draft=pr_draft,
        pr_remote=pr_remote,
        pr_base_branch=pr_base_branch,
        pr_branch_prefix=pr_branch_prefix,
        pr_labels=pr_labels,
    )


def normalize_target_scope(
    target_scope: str | Sequence[str] | None,
) -> tuple[str, ...]:
    """Normalize target_scope paths into a sorted, deduplicated POSIX tuple."""
    if target_scope is None:
        return (".",)
    if isinstance(target_scope, str):
        raw_items: Sequence[str] = [target_scope]
    elif isinstance(target_scope, (list, tuple)):
        raw_items = target_scope
    else:
        raise ValueError(
            f"target_scope must be string or sequence of strings, got {target_scope!r}"
        )

    if len(raw_items) == 0:
        return (".",)

    normalized_set: set[str] = set()
    for item in raw_items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Invalid empty target_scope entry: {item!r}")
        cleaned = item.strip().replace("\\", "/")
        if cleaned.startswith("/") or DRIVE_PREFIX_RE.match(cleaned):
            raise ValueError(
                f"target_scope entry must be repository-relative, got {item!r}"
            )
        posix = PurePosixPath(cleaned)
        if ".." in posix.parts:
            raise ValueError(
                f"target_scope entry cannot contain '..' traversal: {item!r}"
            )
        posix_str = posix.as_posix().rstrip("/") or "."
        normalized_set.add(posix_str)

    if "." in normalized_set:
        if len(normalized_set) == 1:
            return (".",)
        normalized_set.discard(".")
    return tuple(sorted(normalized_set))


def compute_branch_scope_slug(target_scope: str | Sequence[str] | None) -> str:
    """Compute a deterministic, git-branch-safe slug from target_scope."""
    scope_tuple = normalize_target_scope(target_scope)
    if scope_tuple == (".",):
        return "default"
    joined = "|".join(scope_tuple)
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:8]
    sanitized = re.sub(r"[^a-zA-Z0-9_-]+", "-", "_".join(scope_tuple)).strip("-_").lower()[:32]
    if not sanitized:
        sanitized = "scope"
    return f"{sanitized}-{digest}"


def build_refactor_branch_name(
    prefix: str,
    target_scope: str | Sequence[str] | None,
    plan_hash: str,
) -> str:
    """Build a deterministic refactor branch name from prefix, target_scope, and plan_hash."""
    validated_prefix = _validate_branch_prefix(prefix)
    if not isinstance(plan_hash, str) or PLAN_HASH_RE.fullmatch(plan_hash) is None:
        raise ValueError(
            f"plan_hash must be a 12-char lowercase hex string, got {plan_hash!r}"
        )
    slug = compute_branch_scope_slug(target_scope)
    return f"{validated_prefix}{slug}-{plan_hash}"


def validate_refactor_branch_name(
    branch: str,
    base_branch: str | None = None,
    repo_root: Path | None = None,
) -> str:
    """Strictly validate a refactor branch name and forbid protected or base branches."""
    if not isinstance(branch, str) or not branch:
        raise ValueError("refactor_branch must be a non-empty string")
    if any(ch.isspace() for ch in branch):
        raise ValueError(f"refactor_branch cannot contain whitespace: {branch!r}")
    if branch.startswith("-") or branch.startswith("/") or branch.endswith("/"):
        raise ValueError(f"refactor_branch has invalid leading/trailing character: {branch!r}")
    if branch.startswith("refs/"):
        raise ValueError(f"refactor_branch must be a short branch name, not 'refs/...': {branch!r}")
    if "//" in branch:
        raise ValueError(f"refactor_branch cannot contain '//': {branch!r}")
    for bad_token in FORBIDDEN_REF_TOKENS:
        if bad_token in branch:
            raise ValueError(
                f"refactor_branch contains forbidden sequence {bad_token!r}: {branch!r}"
            )
    if branch.endswith(".lock") or any(seg.endswith(".lock") for seg in branch.split("/")):
        raise ValueError(f"refactor_branch cannot contain '.lock' segment: {branch!r}")
    if branch in PROTECTED_BRANCHES:
        raise ValueError(f"refactor_branch cannot target protected branch {branch!r}")
    if base_branch is not None and branch == base_branch:
        raise ValueError(
            f"refactor_branch {branch!r} cannot match base_branch {base_branch!r}"
        )
    if repo_root is not None:
        _run_cmd(["git", "-C", str(repo_root), "check-ref-format", "--branch", branch], repo_root)
    return branch


def _run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Execute a subprocess command and fail loudly on missing binary or non-zero exit."""
    try:
        completed = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required executable {cmd[0]!r} not found: {exc}") from exc

    if check and completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(
            f"Command {' '.join(cmd)} failed in {cwd} (exit {completed.returncode}): {detail}"
        )
    return completed


def verify_git_worktree(repo_root: Path) -> None:
    """Verify repo_root is an existing directory inside a git working tree."""
    if not repo_root.is_dir():
        raise ValueError(f"repo_root does not exist or is not a directory: {repo_root}")
    out = _run_cmd(
        ["git", "-C", str(repo_root), "rev-parse", "--is-inside-work-tree"],
        repo_root,
    ).stdout.strip()
    if out != "true":
        raise RuntimeError(
            f"Expected git work tree at {repo_root}, got rev-parse output: {out!r}"
        )


def verify_clean_worktree(repo_root: Path) -> None:
    """Fail loudly if the working tree or index has uncommitted or untracked changes."""
    status = _run_cmd(
        ["git", "-C", str(repo_root), "status", "--porcelain"],
        repo_root,
    ).stdout
    entries = [line for line in status.splitlines() if line.strip()]
    if entries:
        raise RuntimeError(
            "Working tree must be clean before branch/PR operations; dirty entries: "
            + ", ".join(entries[:10])
        )


def resolve_commit_sha(repo_root: Path, ref: str) -> str:
    """Resolve a git ref/revision to a verified 40-char lowercase commit SHA."""
    if not isinstance(ref, str) or not ref.strip() or ref.strip().startswith("-"):
        raise ValueError(f"Invalid git ref: {ref!r}")
    sha = _run_cmd(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        repo_root,
    ).stdout.strip()
    if SHA_40_RE.fullmatch(sha) is None:
        raise RuntimeError(f"Unexpected commit SHA returned for {ref!r}: {sha!r}")
    return sha


def resolve_base_branch(
    repo_root: Path,
    configured_base_branch: str,
    remote: str,
    *,
    explicit_base_branch: str | None = None,
    exclude_branch: str | None = None,
) -> str:
    """Resolve the target PR base branch deterministically without guessing."""
    if explicit_base_branch is not None:
        return _validate_short_branch_setting(explicit_base_branch, "base_branch")

    if configured_base_branch != "auto":
        return _validate_short_branch_setting(
            configured_base_branch, "config.auto_refactor.pr_base_branch"
        )

    head_sym = _run_cmd(
        ["git", "-C", str(repo_root), "symbolic-ref", "--short", "-q", "HEAD"],
        repo_root,
        check=False,
    )
    if head_sym.returncode == 0:
        current_branch = head_sym.stdout.strip()
        if current_branch and current_branch != exclude_branch:
            return current_branch

    remote_sym = _run_cmd(
        [
            "git",
            "-C",
            str(repo_root),
            "symbolic-ref",
            "--short",
            "-q",
            f"refs/remotes/{remote}/HEAD",
        ],
        repo_root,
        check=False,
    )
    if remote_sym.returncode == 0:
        remote_head = remote_sym.stdout.strip()
        prefix = f"{remote}/"
        if remote_head.startswith(prefix):
            candidate = remote_head[len(prefix) :]
            if candidate and candidate != exclude_branch:
                return candidate

    raise RuntimeError(
        "Unable to resolve PR base branch automatically; set auto_refactor.pr_base_branch "
        "in config.yaml or pass --base-branch explicitly"
    )


def validate_pr_body_file(
    body_path: Path,
    *,
    base_head_sha: str,
    plan_hash: str | None = None,
    require_state_marker: bool = False,
) -> dict[str, str] | None:
    """Validate PR body file exists, is non-empty, and satisfies code-skills:v1 marker rules."""
    if SHA_40_RE.fullmatch(base_head_sha) is None:
        raise ValueError(
            f"base_head_sha must be a 40-char lowercase hex SHA, got {base_head_sha!r}"
        )
    if plan_hash is not None and PLAN_HASH_RE.fullmatch(plan_hash) is None:
        raise ValueError(
            f"plan_hash must be a 12-char lowercase hex digest, got {plan_hash!r}"
        )
    if not body_path.is_file():
        raise ValueError(f"PR body file not found: {body_path}")
    body_text = body_path.read_text(encoding="utf-8")
    if not body_text.strip():
        raise ValueError(f"PR body file is empty: {body_path}")

    has_marker_prefix = "code-skills:v1" in body_text
    if not has_marker_prefix and not require_state_marker:
        return None

    match = AUTO_REFACTOR_STATE_MARKER_RE.search(body_text)
    if match is None:
        raise ValueError(
            f"Missing or malformed auto-refactor code-skills:v1 state marker in {body_path}"
        )
    data = match.groupdict()
    if data["state"] != "refactor_complete":
        raise ValueError(
            f"PR body state marker must have state='refactor_complete', got {data['state']!r}"
        )
    if data["head_sha"] != base_head_sha:
        raise ValueError(
            f"PR body state marker head_sha {data['head_sha']!r} does not match "
            f"base_head_sha {base_head_sha!r}"
        )
    if plan_hash is not None and data["plan_hash"] != plan_hash:
        raise ValueError(
            f"PR body state marker plan_hash {data['plan_hash']!r} does not match "
            f"expected plan_hash {plan_hash!r}"
        )
    datetime.strptime(data["updated_at"], "%Y-%m-%dT%H:%M:%SZ")
    return data


def _verify_gh_auth(repo_root: Path, gh_bin: str = "gh") -> None:
    """Verify gh CLI is installed and authenticated."""
    _run_cmd([gh_bin, "auth", "status"], repo_root)


def _find_existing_open_pr(
    repo_root: Path,
    refactor_branch: str,
    gh_bin: str = "gh",
) -> dict[str, object] | None:
    """Return an existing open PR dict for refactor_branch if one exists, else None."""
    proc = _run_cmd(
        [
            gh_bin,
            "pr",
            "list",
            "--head",
            refactor_branch,
            "--state",
            "open",
            "--json",
            "number,url,title,isDraft,baseRefName,headRefName",
        ],
        repo_root,
    )
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Invalid JSON returned by '{gh_bin} pr list': {proc.stdout!r}"
        ) from exc
    if not isinstance(parsed, list):
        raise RuntimeError(
            f"Expected JSON array from '{gh_bin} pr list', got {type(parsed).__name__}"
        )
    for entry in parsed:
        if isinstance(entry, dict):
            head_ref = entry.get("headRefName")
            if head_ref is None or head_ref == refactor_branch:
                return entry
    return None


def _resolve_target_branch(
    cfg: PrDeliveryConfig,
    *,
    plan_hash: str | None,
    target_scope: str | Sequence[str] | None,
    branch: str | None,
) -> str:
    """Resolve refactor_branch from explicit branch or deterministic prefix+scope+plan_hash."""
    if branch is not None:
        if plan_hash is not None and PLAN_HASH_RE.fullmatch(plan_hash) is None:
            raise ValueError(
                f"plan_hash must be a 12-char lowercase hex string, got {plan_hash!r}"
            )
        return branch
    if plan_hash is None:
        raise ValueError("Provide either --branch or --plan-hash to resolve refactor_branch")
    return build_refactor_branch_name(cfg.pr_branch_prefix, target_scope, plan_hash)


def check_existing_pr(
    repo_root: Path,
    config_path: Path,
    *,
    plan_hash: str | None = None,
    target_scope: str | Sequence[str] | None = None,
    branch: str | None = None,
    gh_bin: str = "gh",
) -> dict[str, object]:
    """Check whether an open PR already exists for the deterministic refactor branch."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    cfg = load_pr_delivery_config(config_path.resolve())
    refactor_branch = validate_refactor_branch_name(
        _resolve_target_branch(
            cfg, plan_hash=plan_hash, target_scope=target_scope, branch=branch
        ),
        repo_root=resolved_root,
    )

    if not cfg.create_pr:
        return {
            "create_pr": False,
            "refactor_branch": refactor_branch,
            "exists": False,
            "existing_pr": None,
        }

    _verify_gh_auth(resolved_root, gh_bin=gh_bin)
    existing = _find_existing_open_pr(resolved_root, refactor_branch, gh_bin=gh_bin)
    return {
        "create_pr": True,
        "refactor_branch": refactor_branch,
        "exists": existing is not None,
        "existing_pr": existing,
    }


def prepare_branch(
    repo_root: Path,
    config_path: Path,
    *,
    plan_hash: str | None = None,
    target_scope: str | Sequence[str] | None = None,
    branch: str | None = None,
    base_ref: str = "HEAD",
    base_branch: str | None = None,
) -> dict[str, object]:
    """Create and check out an isolated refactor branch from a clean worktree."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    verify_clean_worktree(resolved_root)
    cfg = load_pr_delivery_config(config_path.resolve())

    base_head_sha = resolve_commit_sha(resolved_root, base_ref)
    candidate_branch = validate_refactor_branch_name(
        _resolve_target_branch(
            cfg, plan_hash=plan_hash, target_scope=target_scope, branch=branch
        ),
        repo_root=resolved_root,
    )
    resolved_base_branch = resolve_base_branch(
        resolved_root,
        cfg.pr_base_branch,
        cfg.pr_remote,
        explicit_base_branch=base_branch,
        exclude_branch=candidate_branch,
    )
    refactor_branch = validate_refactor_branch_name(
        candidate_branch,
        base_branch=resolved_base_branch,
    )

    existing_ref = _run_cmd(
        [
            "git",
            "-C",
            str(resolved_root),
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{refactor_branch}",
        ],
        resolved_root,
        check=False,
    )
    if existing_ref.returncode == 0:
        raise RuntimeError(
            f"Refactor branch {refactor_branch!r} already exists locally; refusing to overwrite or reuse stale commits"
        )

    _run_cmd(
        [
            "git",
            "-C",
            str(resolved_root),
            "checkout",
            "-b",
            refactor_branch,
            base_head_sha,
        ],
        resolved_root,
    )
    return {
        "status": "branch_prepared",
        "refactor_branch": refactor_branch,
        "base_branch": resolved_base_branch,
        "base_head_sha": base_head_sha,
    }


def publish_pr(
    repo_root: Path,
    config_path: Path,
    *,
    base_head_sha: str,
    title: str,
    body_file: Path,
    plan_hash: str | None = None,
    target_scope: str | Sequence[str] | None = None,
    branch: str | None = None,
    base_branch: str | None = None,
    draft: bool | None = None,
    labels: Sequence[str] | None = None,
    require_state_marker: bool = False,
    restore_branch: bool = False,
    gh_bin: str = "gh",
) -> dict[str, object]:
    """Validate branch commits & hygiene, push non-forced, and open or update a GitHub PR."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    verify_clean_worktree(resolved_root)
    cfg = load_pr_delivery_config(config_path.resolve())

    if not isinstance(base_head_sha, str) or SHA_40_RE.fullmatch(base_head_sha) is None:
        raise ValueError(
            f"base_head_sha must be a 40-char lowercase hex SHA, got {base_head_sha!r}"
        )
    resolved_base_sha = resolve_commit_sha(resolved_root, base_head_sha)
    if resolved_base_sha != base_head_sha:
        raise ValueError(
            f"base_head_sha {base_head_sha!r} resolved inconsistently to {resolved_base_sha!r}"
        )

    candidate_branch = validate_refactor_branch_name(
        _resolve_target_branch(
            cfg, plan_hash=plan_hash, target_scope=target_scope, branch=branch
        ),
        repo_root=resolved_root,
    )
    resolved_base_branch = resolve_base_branch(
        resolved_root,
        cfg.pr_base_branch,
        cfg.pr_remote,
        explicit_base_branch=base_branch,
        exclude_branch=candidate_branch,
    )
    refactor_branch = validate_refactor_branch_name(
        candidate_branch,
        base_branch=resolved_base_branch,
    )

    branch_ref = f"refs/heads/{refactor_branch}"
    refactor_head_sha = resolve_commit_sha(resolved_root, branch_ref)

    ancestry = _run_cmd(
        [
            "git",
            "-C",
            str(resolved_root),
            "merge-base",
            "--is-ancestor",
            base_head_sha,
            branch_ref,
        ],
        resolved_root,
        check=False,
    )
    if ancestry.returncode != 0:
        raise RuntimeError(
            f"base_head_sha {base_head_sha} is not an ancestor of {branch_ref}"
        )

    ahead_raw = _run_cmd(
        [
            "git",
            "-C",
            str(resolved_root),
            "rev-list",
            "--count",
            f"{base_head_sha}..{branch_ref}",
        ],
        resolved_root,
    ).stdout.strip()
    commits_ahead = int(ahead_raw)
    if commits_ahead < 1:
        raise RuntimeError(
            f"Refactor branch {refactor_branch!r} has 0 commits ahead of {base_head_sha}; refusing to publish an empty PR"
        )

    if not isinstance(title, str) or not title.strip():
        raise ValueError("PR title must be a non-empty string")
    clean_title = title.strip()

    resolved_body_path = body_file.resolve()
    validate_pr_body_file(
        resolved_body_path,
        base_head_sha=base_head_sha,
        plan_hash=plan_hash,
        require_state_marker=require_state_marker,
    )

    is_draft = cfg.pr_draft if draft is None else draft
    combined_labels: list[str] = list(cfg.pr_labels)
    if labels is not None:
        for lbl in labels:
            if not isinstance(lbl, str) or not lbl.strip():
                raise ValueError(f"PR label must be a non-empty string, got {lbl!r}")
            combined_labels.append(lbl.strip())
    effective_labels = tuple(dict.fromkeys(combined_labels))

    if not cfg.create_pr:
        return {
            "pr_status": "skipped_local_only",
            "create_pr": False,
            "refactor_branch": refactor_branch,
            "base_branch": resolved_base_branch,
            "base_head_sha": base_head_sha,
            "refactor_head_sha": refactor_head_sha,
            "commits_ahead": commits_ahead,
            "is_draft": is_draft,
            "labels": list(effective_labels),
            "pushed_ref": None,
            "pr_url": None,
            "pr_number": None,
        }

    _run_cmd(
        ["git", "-C", str(resolved_root), "remote", "get-url", cfg.pr_remote],
        resolved_root,
    )
    _verify_gh_auth(resolved_root, gh_bin=gh_bin)

    _run_cmd(
        [
            "git",
            "-C",
            str(resolved_root),
            "push",
            "-u",
            cfg.pr_remote,
            f"{branch_ref}:{branch_ref}",
        ],
        resolved_root,
    )

    existing = _find_existing_open_pr(resolved_root, refactor_branch, gh_bin=gh_bin)
    if existing is not None:
        pr_status = "existing_pr_updated"
        pr_url = existing.get("url")
        pr_number = existing.get("number")
        is_draft = bool(existing.get("isDraft", is_draft))
    else:
        create_cmd = [
            gh_bin,
            "pr",
            "create",
            "--base",
            resolved_base_branch,
            "--head",
            refactor_branch,
            "--title",
            clean_title,
            "--body-file",
            str(resolved_body_path),
        ]
        if is_draft:
            create_cmd.append("--draft")
        for lbl in effective_labels:
            create_cmd.extend(["--label", lbl])

        create_proc = _run_cmd(create_cmd, resolved_root)
        url_candidates = [
            line.strip()
            for line in create_proc.stdout.splitlines()
            if line.strip().startswith(("http://", "https://"))
        ]
        if not url_candidates:
            raise RuntimeError(
                f"Expected PR URL from '{gh_bin} pr create', got stdout: {create_proc.stdout!r}"
            )
        pr_url = url_candidates[-1]
        num_match = PR_URL_NUMBER_RE.search(str(pr_url))
        if num_match is None:
            raise RuntimeError(
                f"Unable to parse PR number from URL returned by '{gh_bin} pr create': {pr_url!r}"
            )
        pr_number = int(num_match.group(1))
        pr_status = "pr_created"

    if restore_branch:
        _run_cmd(
            ["git", "-C", str(resolved_root), "checkout", resolved_base_branch],
            resolved_root,
        )

    return {
        "pr_status": pr_status,
        "create_pr": True,
        "refactor_branch": refactor_branch,
        "base_branch": resolved_base_branch,
        "base_head_sha": base_head_sha,
        "refactor_head_sha": refactor_head_sha,
        "commits_ahead": commits_ahead,
        "is_draft": is_draft,
        "labels": list(effective_labels),
        "pushed_ref": branch_ref,
        "pr_url": pr_url,
        "pr_number": pr_number,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for auto-refactor branch & PR delivery."""
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic branch preparation, hygiene validation, non-forced push, "
            "and GitHub PR delivery for auto-refactor."
        )
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    def _add_common_args(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--repo-root", type=Path, default=Path("."))
        sub.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
        sub.add_argument("--plan-hash", default=None)
        sub.add_argument("--scope", nargs="*", default=None)
        sub.add_argument("--branch", default=None)

    check_p = subparsers.add_parser("check-existing")
    _add_common_args(check_p)
    check_p.add_argument("--gh-bin", default="gh")

    prep_p = subparsers.add_parser("prepare-branch")
    _add_common_args(prep_p)
    prep_p.add_argument("--base-ref", default="HEAD")
    prep_p.add_argument("--base-branch", default=None)

    pub_p = subparsers.add_parser("publish-pr")
    _add_common_args(pub_p)
    pub_p.add_argument("--base-head-sha", required=True)
    pub_p.add_argument("--base-branch", default=None)
    pub_p.add_argument("--title", required=True)
    pub_p.add_argument("--body-file", type=Path, required=True)
    draft_group = pub_p.add_mutually_exclusive_group()
    draft_group.add_argument("--draft", action="store_true", default=False)
    draft_group.add_argument("--ready", action="store_true", default=False)
    pub_p.add_argument("--label", action="append", default=None)
    pub_p.add_argument("--require-state-marker", action="store_true", default=False)
    pub_p.add_argument("--restore-branch", action="store_true", default=False)
    pub_p.add_argument("--gh-bin", default="gh")

    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.subcommand == "check-existing":
            payload = check_existing_pr(
                repo_root=args.repo_root,
                config_path=args.config,
                plan_hash=args.plan_hash,
                target_scope=args.scope,
                branch=args.branch,
                gh_bin=args.gh_bin,
            )
        elif args.subcommand == "prepare-branch":
            payload = prepare_branch(
                repo_root=args.repo_root,
                config_path=args.config,
                plan_hash=args.plan_hash,
                target_scope=args.scope,
                branch=args.branch,
                base_ref=args.base_ref,
                base_branch=args.base_branch,
            )
        elif args.subcommand == "publish-pr":
            draft_override: bool | None = None
            if args.draft:
                draft_override = True
            elif args.ready:
                draft_override = False
            payload = publish_pr(
                repo_root=args.repo_root,
                config_path=args.config,
                base_head_sha=args.base_head_sha,
                title=args.title,
                body_file=args.body_file,
                plan_hash=args.plan_hash,
                target_scope=args.scope,
                branch=args.branch,
                base_branch=args.base_branch,
                draft=draft_override,
                labels=args.label,
                require_state_marker=args.require_state_marker,
                restore_branch=args.restore_branch,
                gh_bin=args.gh_bin,
            )
        else:
            raise ValueError(f"Unsupported subcommand: {args.subcommand}")
    except (ValueError, RuntimeError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1

    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
