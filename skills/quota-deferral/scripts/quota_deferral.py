#!/usr/bin/env python3
"""Zero-dependency quota probing, <15% monitoring, local WIP checkpoint/squash, and deferral helper.

Implements the deterministic core of `skills/quota-deferral/SKILL.md`:
- Auto-detects the active coding-agent provider without requiring user configuration.
- Probes documented provider quota status or parses rate-limit reset messages.
- Runs a background quota monitor that alerts and exits when remaining quota dips below threshold (default 15%).
- Executes the deferral protocol: extends TASKLIST.md deadline (pushed cleanly), commits local WIP
  (auto-squashing any prior unpushed WIP commit), and emits a harness-native resumption payload.
- Provides `resume-check` and `squash-wip` helpers for clean resumption and single-commit completion.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

UTC = timezone.utc

ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

TASK_CLAIMED_RE = re.compile(
    r"^(?P<indent>\s*)-\s*\[\s\]\s*\[Claimed:\s*(?P<agent>[^|\]]+?)\s*\|\s*Deadline:\s*(?P<deadline>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\]\s*(?P<title>.+?)\s*$"
)
TASK_COMPLETED_RE = re.compile(r"^\s*-\s*\[[xX]\]\s*")

COUNTDOWN_RE = re.compile(
    r"(?:resets?|try again|available|retry)\s+(?:in|after)\s+"
    r"(?:(?P<days>\d+)\s*d(?:ays?)?\s*)?"
    r"(?:(?P<hours>\d+)\s*h(?:ours?|rs?)?\s*)?"
    r"(?:(?P<minutes>\d+)\s*m(?:in(?:ute)?s?)?\s*)?"
    r"(?:(?P<seconds>\d+)\s*s(?:ec(?:ond)?s?)?)?",
    re.IGNORECASE,
)
ISO_IN_TEXT_RE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))")
REMAINING_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:remaining|left)", re.IGNORECASE)
USED_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:used|utilized)", re.IGNORECASE)

SUPPORTED_PROVIDERS = ("antigravity", "claude-code", "codex", "unknown")


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_timestamp(value: Any) -> datetime:
    """Strictly parse a UTC ISO-8601 string or numeric Unix epoch timestamp."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 0:
            raise ValueError(f"Unix epoch timestamp must be positive, got {value!r}")
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError("Timestamp string must be non-empty")
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError(f"Timestamp must include timezone (UTC 'Z' or offset): {value!r}")
        return dt.astimezone(UTC)
    raise ValueError(f"Unsupported timestamp type: {type(value).__name__}")


def parse_simple_yaml_mapping(lines: list[str]) -> dict[str, Any]:
    """Parse a strict, tab-free YAML subset (mappings, nested mappings, lists, scalars)."""
    result: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any] | list[Any]]] = [(-1, result)]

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
            next_container: dict[str, Any] | list[Any] = {}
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


def load_quota_deferral_config(config_path: Path) -> dict[str, Any]:
    """Load and strictly validate quota_deferral.* from config.yaml."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Missing config file: {config_path}")
    parsed = parse_simple_yaml_mapping(config_path.read_text(encoding="utf-8").splitlines())
    section = parsed.get("quota_deferral")
    if not isinstance(section, dict):
        raise ValueError("Missing or invalid 'quota_deferral' mapping in config.yaml")

    min_remaining_pct = section.get("min_remaining_pct")
    if not isinstance(min_remaining_pct, int) or isinstance(min_remaining_pct, bool) or not (0 < min_remaining_pct < 100):
        raise ValueError(f"quota_deferral.min_remaining_pct must be an integer in (0, 100), got {min_remaining_pct!r}")

    poll_interval_seconds = section.get("poll_interval_seconds")
    if not isinstance(poll_interval_seconds, int) or isinstance(poll_interval_seconds, bool) or poll_interval_seconds <= 0:
        raise ValueError(f"quota_deferral.poll_interval_seconds must be a positive int, got {poll_interval_seconds!r}")

    resume_buffer_seconds = section.get("resume_buffer_seconds")
    if not isinstance(resume_buffer_seconds, int) or isinstance(resume_buffer_seconds, bool) or resume_buffer_seconds < 0:
        raise ValueError(f"quota_deferral.resume_buffer_seconds must be a non-negative int, got {resume_buffer_seconds!r}")

    post_resume_work_window_minutes = section.get("post_resume_work_window_minutes")
    if (
        not isinstance(post_resume_work_window_minutes, int)
        or isinstance(post_resume_work_window_minutes, bool)
        or post_resume_work_window_minutes <= 0
    ):
        raise ValueError(
            f"quota_deferral.post_resume_work_window_minutes must be a positive int, got {post_resume_work_window_minutes!r}"
        )

    wip_commit_prefix = section.get("wip_commit_prefix")
    if not isinstance(wip_commit_prefix, str) or not wip_commit_prefix.strip():
        raise ValueError(f"quota_deferral.wip_commit_prefix must be a non-empty string, got {wip_commit_prefix!r}")

    return {
        "min_remaining_pct": min_remaining_pct,
        "poll_interval_seconds": poll_interval_seconds,
        "resume_buffer_seconds": resume_buffer_seconds,
        "post_resume_work_window_minutes": post_resume_work_window_minutes,
        "wip_commit_prefix": wip_commit_prefix.strip(),
    }


def detect_provider(env: dict[str, str] | None = None) -> str:
    """Auto-detect the active coding-agent provider from standard runtime environment variables."""
    source = os.environ if env is None else env
    if any(source.get(k) for k in ("ANTIGRAVITY_SESSION_ID", "AGY_SESSION_ID", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_APP_DATA")):
        return "antigravity"
    if any(source.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR")):
        return "claude-code"
    if any(source.get(k) for k in ("CODEX_SESSION_ID", "CODEX_HOME", "CODEX_CLI", "OPENAI_CODEX_SESSION")):
        return "codex"
    return "unknown"


def discover_provider_status_file(provider: str, env: dict[str, str] | None = None) -> Path | None:
    """Discover a documented runtime quota status file for the detected provider without user config."""
    source = os.environ if env is None else env
    env_var_map = {
        "antigravity": ("ANTIGRAVITY_QUOTA_STATUS_FILE",),
        "claude-code": ("CLAUDE_QUOTA_STATUS_FILE",),
        "codex": ("CODEX_QUOTA_STATUS_FILE",),
        "unknown": ("QUOTA_STATUS_FILE",),
    }
    for env_key in env_var_map.get(provider, ()) + ("QUOTA_STATUS_FILE",):
        candidate = source.get(env_key)
        if candidate:
            path = Path(candidate).expanduser()
            if not path.is_file():
                raise FileNotFoundError(f"Quota status file from {env_key} does not exist: {path}")
            return path

    home = Path.home()
    default_paths = {
        "claude-code": [home / ".claude" / "rate_limits.json"],
        "codex": [home / ".codex" / "rate_limits.json"],
        "antigravity": [home / ".gemini" / "antigravity" / "quota_status.json"],
    }
    for path in default_paths.get(provider, []):
        if path.is_file():
            return path
    return None


def _validate_pct(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be numeric, got {value!r}")
    pct = float(value)
    if not (0.0 <= pct <= 100.0):
        raise ValueError(f"{field_name} must be in [0, 100], got {pct!r}")
    return pct


def parse_quota_payload(payload: dict[str, Any], provider: str, now_utc: datetime) -> dict[str, Any]:
    """Normalize a provider quota JSON payload (Claude Code rate_limits or generic schema)."""
    if not isinstance(payload, dict):
        raise ValueError(f"Quota payload must be a JSON object, got {type(payload).__name__}")

    # Format 1: Claude Code statusline rate_limits object (five_hour / seven_day).
    if "rate_limits" in payload:
        rate_limits = payload["rate_limits"]
        if not isinstance(rate_limits, dict) or not rate_limits:
            raise ValueError("rate_limits must be a non-empty object")
        windows: list[tuple[float, datetime, str]] = []
        for window_name, window_data in rate_limits.items():
            if not isinstance(window_data, dict):
                raise ValueError(f"rate_limits.{window_name} must be an object")
            if "remaining_pct" in window_data:
                rem = _validate_pct(window_data["remaining_pct"], f"rate_limits.{window_name}.remaining_pct")
            elif "used_percentage" in window_data:
                used = _validate_pct(window_data["used_percentage"], f"rate_limits.{window_name}.used_percentage")
                rem = round(100.0 - used, 4)
            else:
                raise ValueError(f"rate_limits.{window_name} missing 'used_percentage' or 'remaining_pct'")
            if "resets_at" not in window_data:
                raise ValueError(f"rate_limits.{window_name} missing 'resets_at'")
            resets_at = parse_utc_timestamp(window_data["resets_at"])
            windows.append((rem, resets_at, str(window_name)))

        # Pick most constrained window: lowest remaining_pct; tie-break by latest resets_at.
        windows.sort(key=lambda item: (item[0], -item[1].timestamp()))
        rem_pct, resets_at, active_window = windows[0]
        return {
            "provider": provider,
            "remaining_pct": rem_pct,
            "resets_at": resets_at,
            "window": active_window,
            "source": "provider_status_json",
        }

    # Format 2: Direct normalized quota object.
    if "remaining_pct" in payload:
        rem_pct = _validate_pct(payload["remaining_pct"], "remaining_pct")
    elif "used_percentage" in payload:
        used = _validate_pct(payload["used_percentage"], "used_percentage")
        rem_pct = round(100.0 - used, 4)
    else:
        raise ValueError("Quota JSON must contain 'rate_limits', 'remaining_pct', or 'used_percentage'")

    if "resets_at" not in payload:
        raise ValueError("Quota JSON missing required 'resets_at' field")
    resets_at = parse_utc_timestamp(payload["resets_at"])
    return {
        "provider": str(payload.get("provider") or provider),
        "remaining_pct": rem_pct,
        "resets_at": resets_at,
        "window": str(payload.get("window") or "default"),
        "source": "provider_status_json",
    }


def parse_rate_limit_text(text: str, provider: str, now_utc: datetime) -> dict[str, Any]:
    """Parse a provider quota/rate-limit message containing a countdown or ISO reset timestamp."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("rate_limit_text must be a non-empty string")

    resets_at: datetime | None = None
    iso_match = ISO_IN_TEXT_RE.search(text)
    if iso_match:
        resets_at = parse_utc_timestamp(iso_match.group(1))
    else:
        cd_match = COUNTDOWN_RE.search(text)
        if cd_match:
            days = int(cd_match.group("days") or 0)
            hours = int(cd_match.group("hours") or 0)
            minutes = int(cd_match.group("minutes") or 0)
            seconds = int(cd_match.group("seconds") or 0)
            total = timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
            if total.total_seconds() <= 0:
                raise ValueError(f"Parsed zero/negative reset countdown from text: {text!r}")
            resets_at = now_utc + total

    if resets_at is None:
        raise ValueError(f"Could not extract quota reset timestamp or countdown from text: {text!r}")

    rem_match = REMAINING_PCT_RE.search(text)
    used_match = USED_PCT_RE.search(text)
    if rem_match:
        remaining_pct = _validate_pct(float(rem_match.group(1)), "remaining_pct")
    elif used_match:
        remaining_pct = round(100.0 - _validate_pct(float(used_match.group(1)), "used_percentage"), 4)
    else:
        # Rate-limit/quota-reached text without explicit percentage implies exhausted (0%).
        remaining_pct = 0.0

    return {
        "provider": provider,
        "remaining_pct": remaining_pct,
        "resets_at": resets_at,
        "window": "rate_limit_message",
        "source": "rate_limit_text",
    }


def evaluate_quota_probe(
    *,
    min_remaining_pct: int,
    resume_buffer_seconds: int,
    provider: str | None = None,
    quota_json_path: Path | None = None,
    quota_json_raw: str | None = None,
    rate_limit_text: str | None = None,
    now_utc: datetime | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Probe provider quota and evaluate whether to defer."""
    if not (0 < min_remaining_pct < 100):
        raise ValueError(f"min_remaining_pct must be in (0, 100), got {min_remaining_pct!r}")
    if resume_buffer_seconds < 0:
        raise ValueError(f"resume_buffer_seconds must be >= 0, got {resume_buffer_seconds!r}")

    now = utc_now() if now_utc is None else now_utc.astimezone(UTC)
    resolved_provider = provider if provider else detect_provider(env)
    if resolved_provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Unsupported provider {resolved_provider!r}; expected one of {SUPPORTED_PROVIDERS}")

    parsed_probe: dict[str, Any] | None = None
    if quota_json_raw is not None:
        parsed_probe = parse_quota_payload(json.loads(quota_json_raw), resolved_provider, now)
    elif quota_json_path is not None:
        if not quota_json_path.is_file():
            raise FileNotFoundError(f"Quota JSON file not found: {quota_json_path}")
        parsed_probe = parse_quota_payload(
            json.loads(quota_json_path.read_text(encoding="utf-8")),
            resolved_provider,
            now,
        )
    elif rate_limit_text is not None:
        parsed_probe = parse_rate_limit_text(rate_limit_text, resolved_provider, now)
    else:
        auto_file = discover_provider_status_file(resolved_provider, env)
        if auto_file is not None:
            parsed_probe = parse_quota_payload(
                json.loads(auto_file.read_text(encoding="utf-8")),
                resolved_provider,
                now,
            )

    if parsed_probe is None:
        return {
            "provider": resolved_provider,
            "status": "unavailable",
            "remaining_pct": None,
            "threshold_pct": min_remaining_pct,
            "should_defer": False,
            "resets_at": None,
            "resume_at": None,
            "wait_seconds": None,
            "window": None,
            "source": "unavailable",
            "checked_at": format_utc_iso(now),
            "reason": (
                f"No programmatic quota status file discovered for provider '{resolved_provider}' "
                "and no --quota-json/--quota-json-file/--rate-limit-text supplied."
            ),
        }

    remaining_pct = float(parsed_probe["remaining_pct"])
    resets_at: datetime = parsed_probe["resets_at"]
    resume_at = resets_at + timedelta(seconds=resume_buffer_seconds)
    wait_seconds = max(0, int(math.ceil((resume_at - now).total_seconds())))

    if remaining_pct <= 0.0:
        status = "exhausted"
        should_defer = True
        reason = f"Quota exhausted ({remaining_pct:.1f}% remaining < {min_remaining_pct}% threshold)."
    elif remaining_pct < float(min_remaining_pct):
        status = "below_threshold"
        should_defer = True
        reason = f"Quota dipped below threshold ({remaining_pct:.1f}% remaining < {min_remaining_pct}% threshold)."
    else:
        status = "ok"
        should_defer = False
        reason = f"Quota healthy ({remaining_pct:.1f}% remaining >= {min_remaining_pct}% threshold)."

    return {
        "provider": parsed_probe["provider"],
        "status": status,
        "remaining_pct": remaining_pct,
        "threshold_pct": min_remaining_pct,
        "should_defer": should_defer,
        "resets_at": format_utc_iso(resets_at),
        "resume_at": format_utc_iso(resume_at),
        "wait_seconds": wait_seconds,
        "window": parsed_probe["window"],
        "source": parsed_probe["source"],
        "checked_at": format_utc_iso(now),
        "reason": reason,
    }


def run_git(repo_root: Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        text=True,
        capture_output=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed (exit {result.returncode}): {result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def get_current_branch(repo_root: Path) -> str:
    branch = run_git(repo_root, ["symbolic-ref", "--short", "HEAD"]).stdout.strip()
    if not branch:
        raise RuntimeError("Repository is in detached HEAD state; checkout a named branch first.")
    return branch


def get_unpushed_commits(repo_root: Path, remote: str, branch: str) -> list[tuple[str, str]]:
    """Return list of (sha, subject) for local commits ahead of remote/branch (newest first)."""
    remote_ref = f"refs/remotes/{remote}/{branch}"
    ref_exists = run_git(repo_root, ["show-ref", "--verify", "--quiet", remote_ref], check=False).returncode == 0
    rev_range = f"{remote_ref}..HEAD" if ref_exists else "HEAD"
    out = run_git(repo_root, ["log", "--format=%H%x1f%s", rev_range]).stdout
    commits: list[tuple[str, str]] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        sha, _, subject = line.partition("\x1f")
        commits.append((sha.strip(), subject.strip()))
    return commits


def detect_head_wip_commit(
    repo_root: Path,
    remote: str,
    branch: str,
    wip_commit_prefix: str,
) -> tuple[bool, str | None, str | None]:
    """Check if HEAD is a single unpushed local WIP commit. Fails loudly if multiple WIP commits are stacked."""
    unpushed = get_unpushed_commits(repo_root, remote, branch)
    wip_commits = [(sha, subj) for sha, subj in unpushed if subj.startswith(wip_commit_prefix)]
    if len(wip_commits) > 1:
        raise RuntimeError(
            f"Found {len(wip_commits)} stacked unpushed WIP commits with prefix {wip_commit_prefix!r}; "
            "resolve/squash manually before proceeding."
        )
    if not unpushed:
        return False, None, None
    head_sha, head_subj = unpushed[0]
    if head_subj.startswith(wip_commit_prefix):
        return True, head_sha, head_subj
    if wip_commits:
        raise RuntimeError(
            f"Found an unpushed WIP commit ({wip_commits[0][0][:8]}) buried beneath non-WIP commit {head_sha[:8]}."
        )
    return False, None, None


def extend_tasklist_deadline(
    tasklist_path: Path,
    task_match: str,
    new_deadline_iso: str,
    *,
    agent_name: str | None = None,
) -> dict[str, str]:
    """Extend the UTC deadline of a single claimed task in TASKLIST.md."""
    if not tasklist_path.is_file():
        raise FileNotFoundError(f"TASKLIST file not found: {tasklist_path}")
    if not task_match or not task_match.strip():
        raise ValueError("task_match must be a non-empty substring of the claimed task")
    if not ISO_UTC_RE.fullmatch(new_deadline_iso):
        raise ValueError(f"new_deadline_iso must match YYYY-MM-DDTHH:MM:SSZ, got {new_deadline_iso!r}")

    raw_text = tasklist_path.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in raw_text else "\n"
    lines = raw_text.splitlines()

    matches: list[tuple[int, re.Match[str]]] = []
    for idx, line in enumerate(lines):
        if task_match in line:
            if TASK_COMPLETED_RE.match(line):
                raise ValueError(f"Matched task at line {idx + 1} is already completed: {line.strip()!r}")
            m = TASK_CLAIMED_RE.match(line)
            if m is None:
                raise ValueError(
                    f"Matched task at line {idx + 1} is not in '[Claimed: <Agent> | Deadline: <UTC-ISO>]' format: {line.strip()!r}"
                )
            if agent_name and m.group("agent").strip() != agent_name.strip():
                raise ValueError(
                    f"Matched task at line {idx + 1} is claimed by {m.group('agent').strip()!r}, not {agent_name.strip()!r}"
                )
            matches.append((idx, m))

    if len(matches) == 0:
        raise ValueError(f"No claimed task matching {task_match!r} found in {tasklist_path}")
    if len(matches) > 1:
        raise ValueError(f"Ambiguous task_match {task_match!r}: matched {len(matches)} lines in {tasklist_path}")

    line_idx, match = matches[0]
    old_deadline = match.group("deadline")
    if parse_utc_timestamp(new_deadline_iso) <= parse_utc_timestamp(old_deadline):
        raise ValueError(
            f"Extended deadline {new_deadline_iso} must be strictly later than existing deadline {old_deadline}"
        )

    claimed_agent = match.group("agent").strip()
    task_title = match.group("title").strip()
    indent = match.group("indent")
    updated_line = f"{indent}- [ ] [Claimed: {claimed_agent} | Deadline: {new_deadline_iso}] {task_title}"
    lines[line_idx] = updated_line
    trailing_nl = newline if raw_text.endswith(("\n", "\r\n")) else ""
    tasklist_path.write_text(newline.join(lines) + trailing_nl, encoding="utf-8")

    return {
        "task_title": task_title,
        "agent_name": claimed_agent,
        "old_deadline": old_deadline,
        "new_deadline": new_deadline_iso,
        "updated_line": updated_line,
    }


def build_resumption_payload(
    *,
    repo_root: Path,
    branch: str,
    provider: str,
    resume_at: str,
    wait_seconds: int,
    wip_commit_sha: str | None,
    squashed_prior_wip: bool,
    extended_deadline: str | None,
    task_title: str | None,
    agent_name: str | None,
    remaining_work: str,
) -> dict[str, Any]:
    """Build a structured harness-native resumption payload and prompt."""
    lines = [
        "Resume deferred task after quota reset.",
        f"- Repository: {repo_root}",
        f"- Branch: {branch}",
        f"- Provider: {provider}",
        f"- Scheduled Resume (UTC): {resume_at}",
    ]
    if task_title:
        lines.append(f"- Task: {task_title}")
    if agent_name:
        lines.append(f"- Agent: {agent_name}")
    if extended_deadline:
        lines.append(f"- Extended Deadline (UTC): {extended_deadline}")
    if wip_commit_sha:
        lines.append(f"- Local WIP Commit SHA (unpushed): {wip_commit_sha}")
    lines.append(f"- Remaining Work: {remaining_work}")
    lines.extend(
        [
            "Next steps on wakeup:",
            "1. Run `resume-check` via `skills/quota-deferral/scripts/quota_deferral.py` to verify branch and WIP state.",
            "2. Restart the background <15% quota monitor before resuming edits.",
            "3. Complete implementation, unit tests, and independent review.",
            "4. Run `squash-wip` (if a local WIP commit exists) so Commit 2 is a single clean completion commit, then rebase and push.",
        ]
    )
    prompt = "\n".join(lines)

    return {
        "action": "schedule_resumption",
        "provider": provider,
        "repo_root": str(repo_root),
        "branch": branch,
        "task_title": task_title,
        "agent_name": agent_name,
        "wip_commit_sha": wip_commit_sha,
        "squashed_prior_wip": squashed_prior_wip,
        "extended_deadline": extended_deadline,
        "resume_at": resume_at,
        "wait_seconds": wait_seconds,
        "remaining_work": remaining_work,
        "harness_schedule": {
            "antigravity_tool": "schedule",
            "duration_seconds": max(1, wait_seconds),
            "prompt": prompt,
        },
        "resumption_prompt": prompt,
    }


def execute_defer_protocol(
    *,
    repo_root: Path,
    config: dict[str, Any],
    resume_at_iso: str,
    remaining_work: str,
    remote: str = "origin",
    provider: str | None = None,
    tasklist_rel: str | None = None,
    task_match: str | None = None,
    agent_name: str | None = None,
    push_deadline: bool = True,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Execute the full deferral protocol: extend deadline -> local WIP commit (auto-squash) -> resumption payload."""
    if not remaining_work or not remaining_work.strip():
        raise ValueError("remaining_work summary must be non-empty")

    now = utc_now() if now_utc is None else now_utc.astimezone(UTC)
    resume_dt = parse_utc_timestamp(resume_at_iso)
    resume_iso = format_utc_iso(resume_dt)
    wait_seconds = max(0, int(math.ceil((resume_dt - now).total_seconds())))
    resolved_provider = provider if provider else detect_provider()
    wip_prefix = config["wip_commit_prefix"]

    branch = get_current_branch(repo_root)
    had_prior_wip, _, _ = detect_head_wip_commit(repo_root, remote, branch, wip_prefix)

    # Fold any prior unpushed local WIP commit back into working tree so we never stack WIP commits.
    if had_prior_wip:
        run_git(repo_root, ["reset", "--soft", "HEAD~1"])

    extended_deadline: str | None = None
    task_title: str | None = task_match
    resolved_agent = agent_name

    if tasklist_rel and task_match:
        tasklist_path = (repo_root / tasklist_rel).resolve()
        # Stash WIP changes cleanly before committing & pushing deadline extension.
        dirty = bool(run_git(repo_root, ["status", "--porcelain"]).stdout.strip())
        stashed = False
        if dirty:
            run_git(
                repo_root,
                ["stash", "push", "--include-untracked", "-m", "code-skills-quota-deferral-temp"],
            )
            stashed = True

        new_deadline_dt = resume_dt + timedelta(minutes=int(config["post_resume_work_window_minutes"]))
        new_deadline_iso = format_utc_iso(new_deadline_dt)
        ext_info = extend_tasklist_deadline(
            tasklist_path,
            task_match,
            new_deadline_iso,
            agent_name=agent_name,
        )
        extended_deadline = ext_info["new_deadline"]
        task_title = ext_info["task_title"]
        resolved_agent = ext_info["agent_name"]

        run_git(repo_root, ["add", "--", tasklist_rel])
        run_git(
            repo_root,
            [
                "commit",
                "-m",
                f"chore(task): extend deadline for '{task_title}' by {resolved_agent} [deadline: {extended_deadline}]",
            ],
        )
        if push_deadline:
            remote_exists = run_git(repo_root, ["remote", "get-url", remote], check=False).returncode == 0
            if not remote_exists:
                raise RuntimeError(f"Git remote {remote!r} does not exist; pass --no-push-deadline for local-only repos.")
            run_git(repo_root, ["pull", "--rebase", remote, branch])
            run_git(repo_root, ["push", remote, branch])

        if stashed:
            run_git(repo_root, ["stash", "pop"])

    # Create single local-only WIP checkpoint commit if any working/staged/untracked changes exist.
    wip_commit_sha: str | None = None
    has_wip_changes = bool(run_git(repo_root, ["status", "--porcelain"]).stdout.strip())
    if has_wip_changes:
        run_git(repo_root, ["add", "-A"])
        subject_label = task_title or "deferred-task"
        subject = f"{wip_prefix} checkpoint '{subject_label}' [resume_at={resume_iso}]"
        body_lines = [
            f"Agent: {resolved_agent or 'unspecified'}",
            f"Resume-At: {resume_iso}",
            f"Remaining-Work: {remaining_work.strip()}",
        ]
        if extended_deadline:
            body_lines.append(f"Extended-Deadline: {extended_deadline}")
        run_git(repo_root, ["commit", "-m", subject, "-m", "\n".join(body_lines)])
        wip_commit_sha = run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip()

    return build_resumption_payload(
        repo_root=repo_root,
        branch=branch,
        provider=resolved_provider,
        resume_at=resume_iso,
        wait_seconds=wait_seconds,
        wip_commit_sha=wip_commit_sha,
        squashed_prior_wip=had_prior_wip,
        extended_deadline=extended_deadline,
        task_title=task_title,
        agent_name=resolved_agent,
        remaining_work=remaining_work.strip(),
    )


def resume_check(repo_root: Path, config: dict[str, Any], remote: str = "origin") -> dict[str, Any]:
    """Verify repository branch and unpushed local WIP checkpoint state upon resumption."""
    branch = get_current_branch(repo_root)
    head_sha = run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip()
    is_wip, wip_sha, wip_subject = detect_head_wip_commit(
        repo_root, remote, branch, config["wip_commit_prefix"]
    )
    dirty_files = [
        line.strip()
        for line in run_git(repo_root, ["status", "--porcelain"]).stdout.splitlines()
        if line.strip()
    ]
    wip_files: list[str] = []
    wip_body = ""
    if is_wip and wip_sha:
        wip_files = [
            line.strip()
            for line in run_git(repo_root, ["diff-tree", "--no-commit-id", "--name-only", "-r", wip_sha]).stdout.splitlines()
            if line.strip()
        ]
        wip_body = run_git(repo_root, ["log", "-1", "--format=%b", wip_sha]).stdout.strip()

    return {
        "branch": branch,
        "head_sha": head_sha,
        "has_local_wip_commit": is_wip,
        "wip_commit_sha": wip_sha,
        "wip_commit_subject": wip_subject,
        "wip_commit_body": wip_body,
        "wip_changed_files": wip_files,
        "working_tree_clean": len(dirty_files) == 0,
        "dirty_files": dirty_files,
    }


def squash_wip_for_completion(repo_root: Path, config: dict[str, Any], remote: str = "origin") -> dict[str, Any]:
    """Soft-reset an unpushed local WIP commit so Commit 2 can be created as one clean commit."""
    branch = get_current_branch(repo_root)
    is_wip, wip_sha, wip_subject = detect_head_wip_commit(
        repo_root, remote, branch, config["wip_commit_prefix"]
    )
    if not is_wip or not wip_sha:
        raise RuntimeError(
            f"HEAD on branch {branch!r} is not an unpushed local WIP commit with prefix {config['wip_commit_prefix']!r}."
        )
    run_git(repo_root, ["reset", "--soft", "HEAD~1"])
    new_head = run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip()
    return {
        "branch": branch,
        "squashed_wip_sha": wip_sha,
        "squashed_wip_subject": wip_subject,
        "new_head_sha": new_head,
        "status": "wip_squashed_staged",
    }


def cmd_probe(args: argparse.Namespace) -> int:
    cfg = load_quota_deferral_config(Path(args.config))
    threshold = args.min_remaining_pct if args.min_remaining_pct is not None else cfg["min_remaining_pct"]
    result = evaluate_quota_probe(
        min_remaining_pct=threshold,
        resume_buffer_seconds=cfg["resume_buffer_seconds"],
        provider=args.provider,
        quota_json_path=Path(args.quota_json_file) if args.quota_json_file else None,
        quota_json_raw=args.quota_json,
        rate_limit_text=args.rate_limit_text,
    )
    print(json.dumps(result, indent=2))
    if args.exit_code:
        if result["status"] == "unavailable":
            return 2
        return 10 if result["should_defer"] else 0
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    cfg = load_quota_deferral_config(Path(args.config))
    threshold = args.min_remaining_pct if args.min_remaining_pct is not None else cfg["min_remaining_pct"]
    interval = args.interval if args.interval is not None else cfg["poll_interval_seconds"]
    if interval <= 0:
        raise ValueError(f"Monitor --interval must be positive, got {interval!r}")
    if args.max_checks is not None and args.max_checks <= 0:
        raise ValueError(f"Monitor --max-checks must be positive, got {args.max_checks!r}")

    checks = 0
    while True:
        checks += 1
        result = evaluate_quota_probe(
            min_remaining_pct=threshold,
            resume_buffer_seconds=cfg["resume_buffer_seconds"],
            provider=args.provider,
            quota_json_path=Path(args.quota_json_file) if args.quota_json_file else None,
            quota_json_raw=args.quota_json,
            rate_limit_text=args.rate_limit_text,
        )
        if result["status"] == "unavailable":
            alert = {
                "event": "QUOTA_MONITOR_UNAVAILABLE",
                "alert_triggered": False,
                "checks_performed": checks,
                **result,
            }
            print(json.dumps(alert, indent=2), file=sys.stderr)
            return 2
        if result["should_defer"]:
            alert = {
                "event": "QUOTA_DEFERRAL_ALERT",
                "alert_triggered": True,
                "action": "execute_defer_protocol",
                "checks_performed": checks,
                **result,
            }
            print(json.dumps(alert, indent=2))
            return 0
        if args.max_checks is not None and checks >= args.max_checks:
            summary = {
                "event": "QUOTA_MONITOR_COMPLETED",
                "alert_triggered": False,
                "checks_performed": checks,
                **result,
            }
            print(json.dumps(summary, indent=2))
            return 0
        time.sleep(interval)


def cmd_defer(args: argparse.Namespace) -> int:
    cfg = load_quota_deferral_config(Path(args.config))
    resume_at = args.resume_at
    if not resume_at:
        probe_res = evaluate_quota_probe(
            min_remaining_pct=cfg["min_remaining_pct"],
            resume_buffer_seconds=cfg["resume_buffer_seconds"],
            provider=args.provider,
            quota_json_path=Path(args.quota_json_file) if args.quota_json_file else None,
            quota_json_raw=args.quota_json,
            rate_limit_text=args.rate_limit_text,
        )
        if not probe_res.get("resume_at"):
            raise RuntimeError(
                f"Cannot compute resume_at from probe ({probe_res['status']}): {probe_res['reason']}"
            )
        resume_at = probe_res["resume_at"]

    result = execute_defer_protocol(
        repo_root=Path(args.repo_root).resolve(),
        config=cfg,
        resume_at_iso=resume_at,
        remaining_work=args.remaining_work,
        remote=args.remote,
        provider=args.provider,
        tasklist_rel=args.tasklist,
        task_match=args.task_match,
        agent_name=args.agent_name,
        push_deadline=not args.no_push_deadline,
    )
    print(json.dumps(result, indent=2))
    return 0


def cmd_resume_check(args: argparse.Namespace) -> int:
    cfg = load_quota_deferral_config(Path(args.config))
    result = resume_check(Path(args.repo_root).resolve(), cfg, remote=args.remote)
    print(json.dumps(result, indent=2))
    return 0


def cmd_squash_wip(args: argparse.Namespace) -> int:
    cfg = load_quota_deferral_config(Path(args.config))
    result = squash_wip_for_completion(Path(args.repo_root).resolve(), cfg, remote=args.remote)
    print(json.dumps(result, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Quota probing, monitoring, and local WIP deferral helper.")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("probe", "monitor"):
        p = sub.add_parser(name, help=f"Run quota {name}")
        p.add_argument("--config", required=True, help="Path to code-skills config.yaml")
        p.add_argument("--provider", choices=SUPPORTED_PROVIDERS, default=None)
        p.add_argument("--min-remaining-pct", type=int, default=None)
        p.add_argument("--quota-json-file", default=None)
        p.add_argument("--quota-json", default=None)
        p.add_argument("--rate-limit-text", default=None)
        if name == "probe":
            p.add_argument("--exit-code", action="store_true", help="Exit 0=ok, 10=defer, 2=unavailable")
            p.set_defaults(func=cmd_probe)
        else:
            p.add_argument("--interval", type=float, default=None, help="Polling interval in seconds")
            p.add_argument("--max-checks", type=int, default=None, help="Optional max polling iterations")
            p.set_defaults(func=cmd_monitor)

    p_defer = sub.add_parser("defer", help="Extend task deadline, commit/squash local WIP, and emit resumption payload")
    p_defer.add_argument("--repo-root", required=True)
    p_defer.add_argument("--config", required=True)
    p_defer.add_argument("--remaining-work", required=True)
    p_defer.add_argument("--resume-at", default=None, help="UTC ISO-8601 resume timestamp (or omit to probe)")
    p_defer.add_argument("--provider", choices=SUPPORTED_PROVIDERS, default=None)
    p_defer.add_argument("--quota-json-file", default=None)
    p_defer.add_argument("--quota-json", default=None)
    p_defer.add_argument("--rate-limit-text", default=None)
    p_defer.add_argument("--tasklist", default=None, help="Relative path to TASKLIST.md for deadline extension")
    p_defer.add_argument("--task-match", default=None, help="Unique substring matching the claimed task line")
    p_defer.add_argument("--agent-name", default=None, help="Expected claiming agent name")
    p_defer.add_argument("--remote", default="origin")
    p_defer.add_argument("--no-push-deadline", action="store_true", help="Commit deadline extension locally without pushing")
    p_defer.set_defaults(func=cmd_defer)

    p_resume = sub.add_parser("resume-check", help="Verify branch and unpushed local WIP checkpoint on wakeup")
    p_resume.add_argument("--repo-root", required=True)
    p_resume.add_argument("--config", required=True)
    p_resume.add_argument("--remote", default="origin")
    p_resume.set_defaults(func=cmd_resume_check)

    p_squash = sub.add_parser("squash-wip", help="Soft-reset unpushed local WIP commit before Commit 2")
    p_squash.add_argument("--repo-root", required=True)
    p_squash.add_argument("--config", required=True)
    p_squash.add_argument("--remote", default="origin")
    p_squash.set_defaults(func=cmd_squash_wip)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
