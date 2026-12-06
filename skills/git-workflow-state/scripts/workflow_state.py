"""Zero-dependency inter-workflow Git-ref state manager and periodic trigger gate."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
from typing import Sequence

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.yaml"
SCHEMA_VERSION = 1

VALID_OUTCOMES = frozenset({"no_findings", "findings_pushed"})

ALLOWED_RECORD_KEYS = frozenset(
    {
        "schema_version",
        "workflow",
        "scope_key",
        "target_scope",
        "last_run_head_sha",
        "outcome",
        "findings_pushed",
        "recorded_at",
        "summary",
    }
)

REQUIRED_RECORD_KEYS = ALLOWED_RECORD_KEYS - {"summary"}

FORBIDDEN_INTRA_WORKFLOW_KEYS = frozenset(
    {
        "state",
        "phase",
        "plan_hash",
        "intent_hash",
        "approval_signal",
        "fact_dossier",
        "responsibility_dossier",
        "refactoring_plan",
        "pending_approval",
    }
)

WORKFLOW_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SCOPE_KEY_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
SHA_40_RE = re.compile(r"^[0-9a-f]{40}$")
UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")

FORBIDDEN_STATE_REF_EXACT = frozenset(
    {
        "refs/heads/main",
        "refs/heads/master",
        "refs/stash",
    }
)
FORBIDDEN_STATE_REF_PREFIXES = (
    "refs/pull/",
    "refs/remotes/",
    "refs/tags/",
)


@dataclass(frozen=True)
class WorkflowStateConfig:
    """Strictly validated workflow_state configuration from config.yaml."""

    git_ref: str
    remote: str
    sync_with_remote: bool


@dataclass(frozen=True)
class InterWorkflowStateRecord:
    """Committed inter-workflow completed-run boundary record."""

    schema_version: int
    workflow: str
    scope_key: str
    target_scope: tuple[str, ...]
    last_run_head_sha: str
    outcome: str
    findings_pushed: bool
    recorded_at: str
    summary: str = ""

    def to_dict(self) -> dict[str, object]:
        """Serialize to canonical JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "workflow": self.workflow,
            "scope_key": self.scope_key,
            "target_scope": list(self.target_scope),
            "last_run_head_sha": self.last_run_head_sha,
            "outcome": self.outcome,
            "findings_pushed": self.findings_pushed,
            "recorded_at": self.recorded_at,
            "summary": self.summary,
        }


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


def _run_git(
    repo_root: Path,
    args: Sequence[str],
    *,
    input_bytes: bytes | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run a git command in repo_root and fail loudly when check=True."""
    completed = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        input=input_bytes,
        capture_output=True,
        env=env,
        check=False,
    )
    if check and completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        stdout = completed.stdout.decode("utf-8", errors="replace").strip()
        detail = stderr or stdout
        raise RuntimeError(
            f"git {' '.join(args)} failed in {repo_root} (exit {completed.returncode}): {detail}"
        )
    return completed


def _run_git_text(
    repo_root: Path,
    args: Sequence[str],
    *,
    env: dict[str, str] | None = None,
) -> str:
    """Run a git command returning UTF-8 stdout, failing loudly on non-zero exit."""
    completed = _run_git(repo_root, args, env=env, check=True)
    return completed.stdout.decode("utf-8", errors="strict")


def verify_git_worktree(repo_root: Path) -> None:
    """Verify that repo_root is an existing directory inside a git work tree."""
    if not repo_root.is_dir():
        raise ValueError(f"repo_root does not exist or is not a directory: {repo_root}")
    out = _run_git_text(repo_root, ["rev-parse", "--is-inside-work-tree"]).strip()
    if out != "true":
        raise RuntimeError(
            f"Expected git work tree at {repo_root}, got rev-parse output: {out!r}"
        )


def validate_state_git_ref(git_ref: str, repo_root: Path | None = None) -> str:
    """Strictly validate workflow_state.git_ref to prevent corrupting code branches."""
    if not isinstance(git_ref, str) or not git_ref:
        raise ValueError("workflow_state.git_ref must be a non-empty string")
    if any(ch.isspace() for ch in git_ref):
        raise ValueError(f"workflow_state.git_ref cannot contain whitespace: {git_ref!r}")
    if git_ref.startswith("-"):
        raise ValueError(f"workflow_state.git_ref cannot start with '-': {git_ref!r}")
    if not git_ref.startswith("refs/"):
        raise ValueError(
            f"workflow_state.git_ref must be a full ref under 'refs/': {git_ref!r}"
        )
    parts = git_ref.split("/")
    if len(parts) < 3 or any(not part for part in parts):
        raise ValueError(
            f"workflow_state.git_ref must be 'refs/<namespace>/<name>' with no empty segments: {git_ref!r}"
        )
    for bad_token in ("..", "@{", "*", "?", "[", "~", "^", ":", "\\"):
        if bad_token in git_ref:
            raise ValueError(
                f"workflow_state.git_ref contains forbidden sequence {bad_token!r}: {git_ref!r}"
            )
    if git_ref.endswith(".lock") or any(part.endswith(".lock") for part in parts):
        raise ValueError(f"workflow_state.git_ref cannot end with '.lock': {git_ref!r}")
    if git_ref in FORBIDDEN_STATE_REF_EXACT:
        raise ValueError(
            f"workflow_state.git_ref cannot target protected or reserved ref {git_ref!r}"
        )
    if git_ref.startswith(FORBIDDEN_STATE_REF_PREFIXES):
        raise ValueError(
            f"workflow_state.git_ref cannot use reserved prefix: {git_ref!r}"
        )

    if repo_root is not None:
        _run_git(repo_root, ["check-ref-format", git_ref], check=True)
        head_sym = _run_git(repo_root, ["symbolic-ref", "-q", "HEAD"], check=False)
        if head_sym.returncode == 0:
            checked_out_ref = head_sym.stdout.decode("utf-8", errors="strict").strip()
            if checked_out_ref == git_ref:
                raise ValueError(
                    f"workflow_state.git_ref cannot match the currently checked-out HEAD ref {git_ref!r}"
                )

    return git_ref


def _require_strict_bool(mapping: dict[str, object], section: str, key: str) -> bool:
    """Extract a strict boolean field from config.yaml."""
    if key not in mapping:
        raise ValueError(f"Missing required {section}.{key} field in config.yaml")
    val = mapping[key]
    if not isinstance(val, bool):
        raise ValueError(f"{section}.{key} must be a boolean, got {val!r}")
    return val


def load_workflow_state_config(config_path: Path) -> WorkflowStateConfig:
    """Load and strictly validate workflow_state configuration from config.yaml."""
    if not config_path.is_file():
        raise ValueError(f"Config file not found: {config_path}")
    raw_config = parse_simple_yaml_mapping(
        config_path.read_text(encoding="utf-8").splitlines()
    )
    section = raw_config.get("workflow_state")
    if not isinstance(section, dict):
        raise ValueError("Missing or invalid 'workflow_state' mapping in config.yaml")

    raw_ref = section.get("git_ref")
    if not isinstance(raw_ref, str):
        raise ValueError(f"Missing or invalid workflow_state.git_ref: {raw_ref!r}")
    git_ref = validate_state_git_ref(raw_ref)

    raw_remote = section.get("remote")
    if (
        not isinstance(raw_remote, str)
        or not raw_remote
        or any(ch.isspace() for ch in raw_remote)
        or raw_remote.startswith("-")
    ):
        raise ValueError(
            f"workflow_state.remote must be a non-empty remote name without whitespace: {raw_remote!r}"
        )

    sync_with_remote = _require_strict_bool(section, "workflow_state", "sync_with_remote")
    return WorkflowStateConfig(
        git_ref=git_ref,
        remote=raw_remote,
        sync_with_remote=sync_with_remote,
    )


def load_auto_refactor_periodic_config(
    config_path: Path,
) -> tuple[bool, tuple[str, ...]]:
    """Load periodic_skip_if_no_findings_until_code_change and exclude_path_patterns."""
    if not config_path.is_file():
        raise ValueError(f"Config file not found: {config_path}")
    raw_config = parse_simple_yaml_mapping(
        config_path.read_text(encoding="utf-8").splitlines()
    )
    auto_refactor = raw_config.get("auto_refactor")
    if not isinstance(auto_refactor, dict):
        raise ValueError("Missing or invalid 'auto_refactor' mapping in config.yaml")

    skip_enabled = _require_strict_bool(
        auto_refactor,
        "auto_refactor",
        "periodic_skip_if_no_findings_until_code_change",
    )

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

    return skip_enabled, tuple(patterns)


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
        raise ValueError(f"target_scope must be string or sequence of strings, got {target_scope!r}")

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


def compute_scope_key(normalized_scope: Sequence[str]) -> str:
    """Compute deterministic filesystem-safe scope_key from normalized target_scope."""
    scope_tuple = normalize_target_scope(normalized_scope)
    if scope_tuple == (".",):
        return "default"
    joined = "|".join(scope_tuple)
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", "_".join(scope_tuple)).strip("._-")[:48]
    if not slug:
        slug = "scope"
    return f"{slug}-{digest}"


def state_blob_path(workflow: str, scope_key: str) -> str:
    """Return canonical path inside the committed state ref tree."""
    if not isinstance(workflow, str) or WORKFLOW_NAME_RE.fullmatch(workflow) is None:
        raise ValueError(
            f"Invalid workflow name {workflow!r}; expected lowercase kebab-case"
        )
    if not isinstance(scope_key, str) or SCOPE_KEY_RE.fullmatch(scope_key) is None:
        raise ValueError(f"Invalid scope_key {scope_key!r}")
    return f"workflows/{workflow}/{scope_key}.json"


def current_utc_iso() -> str:
    """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_utc_iso(timestamp: object) -> str:
    """Strictly validate UTC ISO-8601 timestamp string ending with 'Z'."""
    if not isinstance(timestamp, str) or UTC_ISO_RE.fullmatch(timestamp) is None:
        raise ValueError(
            f"recorded_at must match YYYY-MM-DDTHH:MM:SSZ, got {timestamp!r}"
        )
    datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    return timestamp


def validate_inter_workflow_record(
    data: object,
    *,
    expected_workflow: str | None = None,
    expected_scope_key: str | None = None,
) -> InterWorkflowStateRecord:
    """Strictly validate an inter-workflow state record and reject any intra-workflow fields."""
    if not isinstance(data, dict):
        raise ValueError(f"State record must be a JSON object, got {type(data).__name__}")

    forbidden_present = sorted(
        key for key in data.keys() if key in FORBIDDEN_INTRA_WORKFLOW_KEYS
    )
    if forbidden_present:
        raise ValueError(
            "Committed state MUST be inter-workflow only; forbidden intra-workflow key(s) present: "
            + ", ".join(forbidden_present)
        )

    unknown_keys = sorted(set(data.keys()) - ALLOWED_RECORD_KEYS)
    if unknown_keys:
        raise ValueError(
            f"Unknown field(s) in inter-workflow state record: {', '.join(unknown_keys)}"
        )

    missing_keys = sorted(REQUIRED_RECORD_KEYS - set(data.keys()))
    if missing_keys:
        raise ValueError(
            f"Missing required field(s) in inter-workflow state record: {', '.join(missing_keys)}"
        )

    schema_version = data["schema_version"]
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported schema_version {schema_version!r}; expected {SCHEMA_VERSION}"
        )

    workflow = data["workflow"]
    if not isinstance(workflow, str) or WORKFLOW_NAME_RE.fullmatch(workflow) is None:
        raise ValueError(f"Invalid workflow name in state record: {workflow!r}")
    if expected_workflow is not None and workflow != expected_workflow:
        raise ValueError(
            f"State record workflow {workflow!r} does not match expected {expected_workflow!r}"
        )

    raw_scope = data["target_scope"]
    if not isinstance(raw_scope, (list, tuple)) or len(raw_scope) == 0:
        raise ValueError(
            f"target_scope must be a non-empty list of relative paths, got {raw_scope!r}"
        )
    normalized_scope = normalize_target_scope(raw_scope)
    if tuple(raw_scope) != normalized_scope:
        raise ValueError(
            f"target_scope must be canonically normalized {list(normalized_scope)!r}, got {raw_scope!r}"
        )

    scope_key = data["scope_key"]
    expected_computed_key = compute_scope_key(normalized_scope)
    if not isinstance(scope_key, str) or scope_key != expected_computed_key:
        raise ValueError(
            f"scope_key {scope_key!r} does not match normalized target_scope key {expected_computed_key!r}"
        )
    if expected_scope_key is not None and scope_key != expected_scope_key:
        raise ValueError(
            f"State record scope_key {scope_key!r} does not match expected {expected_scope_key!r}"
        )

    last_run_head_sha = data["last_run_head_sha"]
    if (
        not isinstance(last_run_head_sha, str)
        or SHA_40_RE.fullmatch(last_run_head_sha) is None
    ):
        raise ValueError(
            f"last_run_head_sha must be a 40-char lowercase hex SHA, got {last_run_head_sha!r}"
        )

    outcome = data["outcome"]
    if not isinstance(outcome, str) or outcome not in VALID_OUTCOMES:
        raise ValueError(
            f"Invalid outcome {outcome!r}; expected one of {sorted(VALID_OUTCOMES)}"
        )

    findings_pushed = data["findings_pushed"]
    if not isinstance(findings_pushed, bool):
        raise ValueError(
            f"findings_pushed must be a boolean, got {findings_pushed!r}"
        )
    if outcome == "no_findings" and findings_pushed is not False:
        raise ValueError("outcome='no_findings' requires findings_pushed=false")
    if outcome == "findings_pushed" and findings_pushed is not True:
        raise ValueError("outcome='findings_pushed' requires findings_pushed=true")

    recorded_at = _validate_utc_iso(data["recorded_at"])

    summary = data.get("summary", "")
    if not isinstance(summary, str):
        raise ValueError(f"summary must be a string, got {summary!r}")

    return InterWorkflowStateRecord(
        schema_version=SCHEMA_VERSION,
        workflow=workflow,
        scope_key=scope_key,
        target_scope=normalized_scope,
        last_run_head_sha=last_run_head_sha,
        outcome=outcome,
        findings_pushed=findings_pushed,
        recorded_at=recorded_at,
        summary=summary,
    )


def build_inter_workflow_record(
    *,
    workflow: str,
    last_run_head_sha: str,
    outcome: str,
    findings_pushed: bool | None = None,
    target_scope: str | Sequence[str] | None = None,
    recorded_at: str | None = None,
    summary: str = "",
) -> InterWorkflowStateRecord:
    """Construct and strictly validate a new InterWorkflowStateRecord."""
    normalized_scope = normalize_target_scope(target_scope)
    scope_key = compute_scope_key(normalized_scope)
    resolved_pushed = (
        (outcome == "findings_pushed") if findings_pushed is None else findings_pushed
    )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "workflow": workflow,
        "scope_key": scope_key,
        "target_scope": list(normalized_scope),
        "last_run_head_sha": last_run_head_sha,
        "outcome": outcome,
        "findings_pushed": resolved_pushed,
        "recorded_at": recorded_at if recorded_at is not None else current_utc_iso(),
        "summary": summary,
    }
    return validate_inter_workflow_record(
        payload,
        expected_workflow=workflow,
        expected_scope_key=scope_key,
    )


def is_excluded_path(path: str, patterns: Sequence[str]) -> bool:
    """Check whether a POSIX path matches any configured exclusion glob pattern."""
    basename = PurePosixPath(path).name
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern):
            return True
        if "/" not in pattern and fnmatch.fnmatch(basename, pattern):
            return True
    return False


def resolve_commit_sha(repo_root: Path, ref: str = "HEAD") -> str:
    """Resolve a git ref to its 40-char lowercase commit SHA, failing loudly if missing."""
    if not isinstance(ref, str) or not ref.strip() or ref.strip().startswith("-"):
        raise ValueError(f"Invalid git revision argument: {ref!r}")
    sha = _run_git_text(repo_root, ["rev-parse", "--verify", f"{ref.strip()}^{{commit}}"]).strip()
    if SHA_40_RE.fullmatch(sha) is None:
        raise RuntimeError(f"Unexpected SHA from git rev-parse for {ref!r}: {sha!r}")
    return sha


def resolve_optional_ref(repo_root: Path, ref: str) -> str | None:
    """Resolve an exact git ref to a commit SHA or return None if it does not exist."""
    completed = _run_git(
        repo_root,
        ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        check=False,
    )
    if completed.returncode != 0:
        return None
    sha = completed.stdout.decode("utf-8", errors="strict").strip()
    if SHA_40_RE.fullmatch(sha) is None:
        raise RuntimeError(f"Unexpected SHA resolving {ref!r}: {sha!r}")
    return sha


def commit_exists(repo_root: Path, commit_sha: str) -> bool:
    """Return True if commit_sha exists as a commit object in repo_root."""
    completed = _run_git(
        repo_root,
        ["cat-file", "-e", f"{commit_sha}^{{commit}}"],
        check=False,
    )
    return completed.returncode == 0


def is_ancestor(repo_root: Path, older_sha: str, newer_sha: str) -> bool:
    """Return True if older_sha is an ancestor of newer_sha."""
    completed = _run_git(
        repo_root,
        ["merge-base", "--is-ancestor", older_sha, newer_sha],
        check=False,
    )
    if completed.returncode == 0:
        return True
    if completed.returncode == 1:
        return False
    stderr = completed.stderr.decode("utf-8", errors="replace").strip()
    raise RuntimeError(
        f"git merge-base --is-ancestor {older_sha} {newer_sha} failed: {stderr}"
    )


def list_changed_files_between(
    repo_root: Path,
    base_sha: str,
    head_sha: str,
    target_scope: Sequence[str] = (".",),
) -> tuple[str, ...]:
    """List POSIX paths changed between base_sha and head_sha, optionally restricted to scope."""
    args = ["diff", "--name-only", "-z", f"{base_sha}..{head_sha}"]
    normalized = normalize_target_scope(target_scope)
    if normalized != (".",):
        args.append("--")
        args.extend(normalized)
    raw = _run_git_text(repo_root, args)
    if not raw:
        return ()
    if not raw.endswith("\x00"):
        raise RuntimeError("Malformed git diff --name-only -z output (missing trailing NUL)")
    return tuple(path for path in raw[:-1].split("\x00") if path)


def _query_remote_ref_sha(repo_root: Path, remote: str, state_ref: str) -> str | None:
    """Query remote for state_ref SHA via ls-remote, failing loudly on remote/auth errors."""
    _run_git(repo_root, ["remote", "get-url", remote], check=True)
    out = _run_git_text(repo_root, ["ls-remote", remote, state_ref]).strip()
    if not out:
        return None
    lines = [line for line in out.splitlines() if line.strip()]
    for line in lines:
        fields = line.split()
        if len(fields) >= 2 and fields[1] == state_ref:
            remote_sha = fields[0]
            if SHA_40_RE.fullmatch(remote_sha) is None:
                raise RuntimeError(
                    f"Malformed SHA returned by git ls-remote for {state_ref}: {remote_sha!r}"
                )
            return remote_sha
    raise RuntimeError(f"Unexpected git ls-remote output for {state_ref}: {out!r}")


def fetch_state_ref(
    repo_root: Path,
    state_ref: str,
    remote: str,
) -> dict[str, object]:
    """Fetch state_ref from remote using strict fast-forward / ancestry checks."""
    validate_state_git_ref(state_ref, repo_root=repo_root)
    remote_sha = _query_remote_ref_sha(repo_root, remote, state_ref)
    local_sha = resolve_optional_ref(repo_root, state_ref)

    if remote_sha is None:
        return {
            "fetched": False,
            "remote_exists": False,
            "local_commit_sha": local_sha,
            "remote_commit_sha": None,
            "ahead_of_remote": local_sha is not None,
        }

    if local_sha == remote_sha:
        return {
            "fetched": False,
            "remote_exists": True,
            "local_commit_sha": local_sha,
            "remote_commit_sha": remote_sha,
            "ahead_of_remote": False,
        }

    _run_git(repo_root, ["fetch", "--no-tags", remote, state_ref], check=True)

    if local_sha is None:
        _run_git(repo_root, ["update-ref", state_ref, remote_sha, ""], check=True)
        return {
            "fetched": True,
            "remote_exists": True,
            "local_commit_sha": remote_sha,
            "remote_commit_sha": remote_sha,
            "ahead_of_remote": False,
        }

    if is_ancestor(repo_root, local_sha, remote_sha):
        _run_git(repo_root, ["update-ref", state_ref, remote_sha, local_sha], check=True)
        return {
            "fetched": True,
            "remote_exists": True,
            "local_commit_sha": remote_sha,
            "remote_commit_sha": remote_sha,
            "ahead_of_remote": False,
        }

    if is_ancestor(repo_root, remote_sha, local_sha):
        return {
            "fetched": False,
            "remote_exists": True,
            "local_commit_sha": local_sha,
            "remote_commit_sha": remote_sha,
            "ahead_of_remote": True,
        }

    raise RuntimeError(
        f"State ref {state_ref} has diverged between local ({local_sha}) and remote '{remote}' ({remote_sha})"
    )


def push_state_ref(
    repo_root: Path,
    state_ref: str,
    remote: str,
) -> dict[str, object]:
    """Push state_ref to remote without --force, failing loudly on concurrent conflicts."""
    validate_state_git_ref(state_ref, repo_root=repo_root)
    local_sha = resolve_optional_ref(repo_root, state_ref)
    if local_sha is None:
        raise RuntimeError(f"Cannot push missing local state ref: {state_ref}")
    _run_git(repo_root, ["remote", "get-url", remote], check=True)
    _run_git(
        repo_root,
        ["push", "--no-verify", remote, f"{state_ref}:{state_ref}"],
        check=True,
    )
    return {
        "pushed": True,
        "remote": remote,
        "state_ref": state_ref,
        "state_commit_sha": local_sha,
    }


def _read_blob_from_commit(
    repo_root: Path,
    commit_sha: str,
    blob_path: str,
) -> str | None:
    """Read a UTF-8 blob from commit_sha:blob_path, returning None only if missing from tree."""
    ls_out = _run_git_text(repo_root, ["ls-tree", commit_sha, "--", blob_path]).strip()
    if not ls_out:
        return None
    return _run_git_text(repo_root, ["cat-file", "blob", f"{commit_sha}:{blob_path}"])


def read_workflow_state(
    repo_root: Path,
    state_ref: str,
    workflow: str,
    target_scope: str | Sequence[str] | None = None,
    *,
    remote: str | None = None,
    sync: bool = False,
) -> dict[str, object]:
    """Read and strictly validate committed inter-workflow state for (workflow, scope)."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    validate_state_git_ref(state_ref, repo_root=resolved_root)
    normalized_scope = normalize_target_scope(target_scope)
    scope_key = compute_scope_key(normalized_scope)
    blob_path = state_blob_path(workflow, scope_key)

    sync_info: dict[str, object] | None = None
    if sync:
        if not remote:
            raise ValueError("remote is required when sync=True")
        sync_info = fetch_state_ref(resolved_root, state_ref, remote)

    state_commit_sha = resolve_optional_ref(resolved_root, state_ref)
    if state_commit_sha is None:
        return {
            "exists": False,
            "workflow": workflow,
            "scope_key": scope_key,
            "target_scope": list(normalized_scope),
            "state_ref": state_ref,
            "state_commit_sha": None,
            "blob_path": blob_path,
            "sync": sync_info,
            "record": None,
        }

    raw_text = _read_blob_from_commit(resolved_root, state_commit_sha, blob_path)
    if raw_text is None:
        return {
            "exists": False,
            "workflow": workflow,
            "scope_key": scope_key,
            "target_scope": list(normalized_scope),
            "state_ref": state_ref,
            "state_commit_sha": state_commit_sha,
            "blob_path": blob_path,
            "sync": sync_info,
            "record": None,
        }

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Corrupt JSON in {state_ref}:{blob_path}: {exc}"
        ) from exc

    record = validate_inter_workflow_record(
        parsed,
        expected_workflow=workflow,
        expected_scope_key=scope_key,
    )
    return {
        "exists": True,
        "workflow": workflow,
        "scope_key": scope_key,
        "target_scope": list(normalized_scope),
        "state_ref": state_ref,
        "state_commit_sha": state_commit_sha,
        "blob_path": blob_path,
        "sync": sync_info,
        "record": record.to_dict(),
    }


def _build_git_commit_env(repo_root: Path, index_path: Path) -> dict[str, str]:
    """Build subprocess environment with isolated GIT_INDEX_FILE and fallback identity."""
    env = os.environ.copy()
    env["GIT_INDEX_FILE"] = str(index_path)

    def _has_config(key: str) -> bool:
        completed = _run_git(repo_root, ["config", "--get", key], check=False)
        return completed.returncode == 0 and bool(
            completed.stdout.decode("utf-8", errors="replace").strip()
        )

    if not env.get("GIT_AUTHOR_NAME") and not _has_config("user.name"):
        env["GIT_AUTHOR_NAME"] = "code-skills"
    if not env.get("GIT_AUTHOR_EMAIL") and not _has_config("user.email"):
        env["GIT_AUTHOR_EMAIL"] = "code-skills@users.noreply.github.com"
    if not env.get("GIT_COMMITTER_NAME") and not _has_config("user.name"):
        env["GIT_COMMITTER_NAME"] = "code-skills"
    if not env.get("GIT_COMMITTER_EMAIL") and not _has_config("user.email"):
        env["GIT_COMMITTER_EMAIL"] = "code-skills@users.noreply.github.com"
    return env


def write_workflow_state(
    repo_root: Path,
    state_ref: str,
    record: InterWorkflowStateRecord | dict[str, object],
    *,
    remote: str | None = None,
    sync: bool = False,
) -> dict[str, object]:
    """Commit validated inter-workflow state onto state_ref without touching working tree."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    validate_state_git_ref(state_ref, repo_root=resolved_root)

    if isinstance(record, InterWorkflowStateRecord):
        validated = validate_inter_workflow_record(record.to_dict())
    else:
        validated = validate_inter_workflow_record(record)

    blob_path = state_blob_path(validated.workflow, validated.scope_key)
    payload_bytes = (
        json.dumps(validated.to_dict(), indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")

    fetch_info: dict[str, object] | None = None
    if sync:
        if not remote:
            raise ValueError("remote is required when sync=True")
        fetch_info = fetch_state_ref(resolved_root, state_ref, remote)

    parent_sha = resolve_optional_ref(resolved_root, state_ref)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_index = Path(tmpdir) / "index"
        env = _build_git_commit_env(resolved_root, tmp_index)

        if parent_sha is not None:
            _run_git(resolved_root, ["read-tree", parent_sha], env=env, check=True)

        blob_sha = (
            _run_git(
                resolved_root,
                ["hash-object", "-w", "--stdin"],
                input_bytes=payload_bytes,
                env=env,
                check=True,
            )
            .stdout.decode("utf-8", errors="strict")
            .strip()
        )

        _run_git(
            resolved_root,
            ["update-index", "--add", "--cacheinfo", f"100644,{blob_sha},{blob_path}"],
            env=env,
            check=True,
        )
        tree_sha = _run_git_text(resolved_root, ["write-tree"], env=env).strip()

        commit_msg = (
            f"code-skills: record {validated.workflow}/{validated.scope_key} "
            f"({validated.outcome}) at {validated.last_run_head_sha[:12]}"
        )
        commit_args = ["commit-tree", tree_sha, "-m", commit_msg]
        if parent_sha is not None:
            commit_args.extend(["-p", parent_sha])
        new_commit_sha = _run_git_text(resolved_root, commit_args, env=env).strip()

        old_arg = parent_sha if parent_sha is not None else ""
        _run_git(
            resolved_root,
            ["update-ref", state_ref, new_commit_sha, old_arg],
            check=True,
        )

    push_info: dict[str, object] | None = None
    if sync:
        assert remote is not None
        push_info = push_state_ref(resolved_root, state_ref, remote)

    return {
        "written": True,
        "state_ref": state_ref,
        "state_commit_sha": new_commit_sha,
        "parent_commit_sha": parent_sha,
        "blob_path": blob_path,
        "fetch": fetch_info,
        "push": push_info,
        "record": validated.to_dict(),
    }


def evaluate_periodic_gate(
    repo_root: Path,
    state_ref: str,
    workflow: str,
    target_scope: str | Sequence[str] | None = None,
    *,
    head_ref: str = "HEAD",
    exclude_path_patterns: Sequence[str] = (),
    skip_if_no_findings_until_code_change: bool = True,
    force: bool = False,
    remote: str | None = None,
    sync: bool = False,
) -> dict[str, object]:
    """Evaluate whether a periodic workflow run should execute or skip as a no-op."""
    resolved_root = repo_root.resolve()
    verify_git_worktree(resolved_root)
    validate_state_git_ref(state_ref, repo_root=resolved_root)
    normalized_scope = normalize_target_scope(target_scope)
    scope_key = compute_scope_key(normalized_scope)
    current_head_sha = resolve_commit_sha(resolved_root, head_ref)

    state_result = read_workflow_state(
        resolved_root,
        state_ref,
        workflow,
        target_scope=normalized_scope,
        remote=remote,
        sync=sync,
    )
    prev_record = state_result["record"]
    state_commit_sha = state_result["state_commit_sha"]

    changed_code_files: list[str] = []
    excluded_changed_files: list[str] = []

    if force:
        should_run = True
        reason = "forced"
    elif not skip_if_no_findings_until_code_change:
        should_run = True
        reason = "periodic_skip_disabled"
    elif prev_record is None:
        should_run = True
        reason = "no_previous_run"
    else:
        assert isinstance(prev_record, dict)
        if prev_record["findings_pushed"] is True:
            should_run = True
            reason = "previous_run_pushed_findings"
        else:
            prev_head_sha = str(prev_record["last_run_head_sha"])
            if current_head_sha == prev_head_sha:
                should_run = False
                reason = "head_unchanged_since_no_findings"
            elif not commit_exists(resolved_root, prev_head_sha):
                should_run = True
                reason = "previous_head_not_in_history"
            elif not is_ancestor(resolved_root, prev_head_sha, current_head_sha):
                should_run = True
                reason = "history_diverged"
            else:
                changed = list_changed_files_between(
                    resolved_root,
                    prev_head_sha,
                    current_head_sha,
                    normalized_scope,
                )
                for path in changed:
                    if is_excluded_path(path, exclude_path_patterns):
                        excluded_changed_files.append(path)
                    else:
                        changed_code_files.append(path)
                if len(changed_code_files) == 0:
                    should_run = False
                    reason = "no_code_changes_in_scope_since_no_findings"
                else:
                    should_run = True
                    reason = "code_changes_detected"

    return {
        "should_run": should_run,
        "reason": reason,
        "workflow": workflow,
        "scope_key": scope_key,
        "target_scope": list(normalized_scope),
        "current_head_sha": current_head_sha,
        "state_ref": state_ref,
        "state_commit_sha": state_commit_sha,
        "previous_record": prev_record,
        "changed_code_files": changed_code_files,
        "excluded_changed_files": excluded_changed_files,
        "sync": state_result["sync"],
    }


def _parse_bool_flag(raw: str) -> bool:
    """Parse strict 'true' or 'false' CLI string."""
    lowered = raw.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    raise argparse.ArgumentTypeError(f"Expected 'true' or 'false', got {raw!r}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for git-workflow-state."""
    parser = argparse.ArgumentParser(
        description="Read, write, and evaluate committed inter-workflow Git-ref state."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # read
    read_p = subparsers.add_parser("read", help="Read committed inter-workflow state.")
    read_p.add_argument("--repo-root", type=Path, default=Path("."))
    read_p.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    read_p.add_argument("--workflow", required=True)
    read_p.add_argument("--scope", nargs="*", default=None)
    read_p.add_argument("--no-sync", action="store_true")

    # write
    write_p = subparsers.add_parser("write", help="Write committed inter-workflow state.")
    write_p.add_argument("--repo-root", type=Path, default=Path("."))
    write_p.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    write_p.add_argument("--workflow", required=True)
    write_p.add_argument("--outcome", required=True, choices=sorted(VALID_OUTCOMES))
    write_p.add_argument("--findings-pushed", type=_parse_bool_flag, default=None)
    head_group = write_p.add_mutually_exclusive_group()
    head_group.add_argument("--head-sha", default=None)
    head_group.add_argument("--head-ref", default="HEAD")
    write_p.add_argument("--scope", nargs="*", default=None)
    write_p.add_argument("--summary", default="")
    write_p.add_argument("--recorded-at", default=None)
    write_p.add_argument("--no-sync", action="store_true")

    # should-run
    gate_p = subparsers.add_parser(
        "should-run",
        help="Evaluate whether a periodic workflow run should execute or skip.",
    )
    gate_p.add_argument("--repo-root", type=Path, default=Path("."))
    gate_p.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    gate_p.add_argument("--workflow", required=True)
    gate_p.add_argument("--scope", nargs="*", default=None)
    gate_p.add_argument("--head-ref", default="HEAD")
    gate_p.add_argument("--exclude-pattern", action="append", default=[])
    gate_p.add_argument("--use-auto-refactor-excludes", action="store_true")
    gate_p.add_argument("--force", action="store_true")
    gate_p.add_argument("--no-sync", action="store_true")
    gate_p.add_argument("--exit-code", action="store_true")

    args = parser.parse_args(argv)

    try:
        state_cfg = load_workflow_state_config(args.config)
        do_sync = state_cfg.sync_with_remote and not args.no_sync

        if args.command == "read":
            result = read_workflow_state(
                repo_root=args.repo_root,
                state_ref=state_cfg.git_ref,
                workflow=args.workflow,
                target_scope=args.scope,
                remote=state_cfg.remote,
                sync=do_sync,
            )
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0

        if args.command == "write":
            resolved_root = args.repo_root.resolve()
            verify_git_worktree(resolved_root)
            head_sha = (
                args.head_sha
                if args.head_sha is not None
                else resolve_commit_sha(resolved_root, args.head_ref)
            )
            record = build_inter_workflow_record(
                workflow=args.workflow,
                last_run_head_sha=head_sha,
                outcome=args.outcome,
                findings_pushed=args.findings_pushed,
                target_scope=args.scope,
                recorded_at=args.recorded_at,
                summary=args.summary,
            )
            result = write_workflow_state(
                repo_root=resolved_root,
                state_ref=state_cfg.git_ref,
                record=record,
                remote=state_cfg.remote,
                sync=do_sync,
            )
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0

        if args.command == "should-run":
            patterns: list[str] = list(args.exclude_pattern)
            skip_enabled = True
            if args.use_auto_refactor_excludes or args.workflow == "auto-refactor":
                skip_enabled, auto_excludes = load_auto_refactor_periodic_config(
                    args.config
                )
                if not patterns:
                    patterns = list(auto_excludes)
                else:
                    patterns.extend(auto_excludes)

            result = evaluate_periodic_gate(
                repo_root=args.repo_root,
                state_ref=state_cfg.git_ref,
                workflow=args.workflow,
                target_scope=args.scope,
                head_ref=args.head_ref,
                exclude_path_patterns=tuple(dict.fromkeys(patterns)),
                skip_if_no_findings_until_code_change=skip_enabled,
                force=args.force,
                remote=state_cfg.remote,
                sync=do_sync,
            )
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            if args.exit_code and not result["should_run"]:
                return 2
            return 0

        raise ValueError(f"Unsupported command: {args.command}")
    except (ValueError, RuntimeError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
