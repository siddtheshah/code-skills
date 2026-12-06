"""Zero-LLM periodic wrapper for auto-refactor with committed inter-workflow Git-ref gating."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Sequence

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = PLUGIN_ROOT / "config.yaml"
STATE_SCRIPT_PATH = (
    PLUGIN_ROOT / "skills" / "git-workflow-state" / "scripts" / "workflow_state.py"
)

_STATE_SPEC = importlib.util.spec_from_file_location(
    "code_skills_workflow_state", STATE_SCRIPT_PATH
)
if _STATE_SPEC is None or _STATE_SPEC.loader is None:
    raise RuntimeError(f"Unable to load git-workflow-state helper at {STATE_SCRIPT_PATH}")
_workflow_state = importlib.util.module_from_spec(_STATE_SPEC)
sys.modules.setdefault("code_skills_workflow_state", _workflow_state)
_STATE_SPEC.loader.exec_module(_workflow_state)

ALLOWED_RESULT_FILE_KEYS = frozenset(
    {
        "outcome",
        "findings_pushed",
        "summary",
        "last_run_head_sha",
    }
)


def split_wrapper_argv(argv: Sequence[str]) -> tuple[list[str], list[str] | None]:
    """Split wrapper CLI args from wrapped child command at the first '--' token."""
    arg_list = list(argv)
    if "--" not in arg_list:
        return arg_list, None
    sep_idx = arg_list.index("--")
    return arg_list[:sep_idx], arg_list[sep_idx + 1 :]


def _parse_result_file(
    result_path: Path,
    *,
    allowed_head_shas: set[str],
    default_head_sha: str,
    target_scope: Sequence[str],
) -> object:
    """Strictly parse and validate CODE_SKILLS_RESULT_FILE written by a wrapped command."""
    try:
        raw_text = result_path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid CODE_SKILLS_RESULT_FILE {result_path}: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError(
            f"CODE_SKILLS_RESULT_FILE must contain a JSON object, got {type(parsed).__name__}"
        )

    forbidden_present = sorted(
        key for key in parsed.keys() if key in _workflow_state.FORBIDDEN_INTRA_WORKFLOW_KEYS
    )
    if forbidden_present:
        raise ValueError(
            "CODE_SKILLS_RESULT_FILE MUST contain inter-workflow outcome fields only; "
            "forbidden intra-workflow key(s) present: "
            + ", ".join(forbidden_present)
        )

    unknown_keys = sorted(set(parsed.keys()) - ALLOWED_RESULT_FILE_KEYS)
    if unknown_keys:
        raise ValueError(
            f"Unknown key(s) in CODE_SKILLS_RESULT_FILE: {', '.join(unknown_keys)}"
        )

    if "outcome" not in parsed:
        raise ValueError("CODE_SKILLS_RESULT_FILE missing required field 'outcome'")
    outcome = parsed["outcome"]
    if not isinstance(outcome, str) or outcome not in _workflow_state.VALID_OUTCOMES:
        raise ValueError(
            f"Invalid outcome in CODE_SKILLS_RESULT_FILE: {outcome!r}"
        )

    findings_pushed = parsed.get("findings_pushed")
    if findings_pushed is not None and not isinstance(findings_pushed, bool):
        raise ValueError(
            f"CODE_SKILLS_RESULT_FILE 'findings_pushed' must be boolean, got {findings_pushed!r}"
        )

    summary = parsed.get("summary", "")
    if not isinstance(summary, str):
        raise ValueError(
            f"CODE_SKILLS_RESULT_FILE 'summary' must be string, got {summary!r}"
        )

    last_run_head_sha = parsed.get("last_run_head_sha")
    if last_run_head_sha is None:
        last_run_head_sha = default_head_sha
    if not isinstance(last_run_head_sha, str) or last_run_head_sha not in allowed_head_shas:
        raise ValueError(
            f"CODE_SKILLS_RESULT_FILE last_run_head_sha {last_run_head_sha!r} "
            f"is not in {sorted(allowed_head_shas)}"
        )

    return _workflow_state.build_inter_workflow_record(
        workflow="auto-refactor",
        last_run_head_sha=last_run_head_sha,
        outcome=outcome,
        findings_pushed=findings_pushed,
        target_scope=target_scope,
        summary=summary,
    )


def run_periodic(
    *,
    repo_root: Path,
    config_path: Path,
    target_scope: str | Sequence[str] | None = None,
    head_ref: str = "HEAD",
    sync: bool | None = None,
    force: bool = False,
    check_only: bool = False,
    use_exit_code: bool = False,
    command: Sequence[str] | None = None,
) -> tuple[int, dict[str, object]]:
    """Evaluate periodic gate, invoke wrapped auto-refactor command if due, and commit state."""
    if command is not None and len(command) == 0:
        raise ValueError("Empty command passed after '--'")
    if check_only and command is not None:
        raise ValueError("--check-only cannot be combined with a wrapped command after '--'")
    if not check_only and command is None:
        raise ValueError(
            "Provide either --check-only or '-- <command> [args...]' to execute"
        )

    resolved_root = repo_root.resolve()
    resolved_config = config_path.resolve()

    state_cfg = _workflow_state.load_workflow_state_config(resolved_config)
    skip_enabled, exclude_patterns = _workflow_state.load_auto_refactor_periodic_config(
        resolved_config
    )
    do_sync = state_cfg.sync_with_remote if sync is None else sync

    gate = _workflow_state.evaluate_periodic_gate(
        repo_root=resolved_root,
        state_ref=state_cfg.git_ref,
        workflow="auto-refactor",
        target_scope=target_scope,
        head_ref=head_ref,
        exclude_path_patterns=exclude_patterns,
        skip_if_no_findings_until_code_change=skip_enabled,
        force=force,
        remote=state_cfg.remote,
        sync=do_sync,
    )

    if not gate["should_run"]:
        summary_obj: dict[str, object] = {
            "status": "skipped",
            "triggered": False,
            "gate": gate,
        }
        return (2 if use_exit_code else 0), summary_obj

    if check_only:
        summary_obj = {
            "status": "trigger",
            "triggered": False,
            "gate": gate,
        }
        return 0, summary_obj

    assert command is not None
    pre_head_sha = str(gate["current_head_sha"])
    pre_state_commit_sha = gate["state_commit_sha"]
    normalized_scope = gate["target_scope"]
    assert isinstance(normalized_scope, list)

    with tempfile.TemporaryDirectory() as tmpdir:
        result_file = Path(tmpdir) / "result.json"
        child_env = os.environ.copy()
        child_env.update(
            {
                "CODE_SKILLS_WORKFLOW": "auto-refactor",
                "CODE_SKILLS_REPO_ROOT": str(resolved_root),
                "CODE_SKILLS_CONFIG": str(resolved_config),
                "CODE_SKILLS_HEAD_SHA": pre_head_sha,
                "CODE_SKILLS_SCOPE_KEY": str(gate["scope_key"]),
                "CODE_SKILLS_TARGET_SCOPE": json.dumps(normalized_scope),
                "CODE_SKILLS_STATE_REF": state_cfg.git_ref,
                "CODE_SKILLS_STATE_SCRIPT": str(STATE_SCRIPT_PATH),
                "CODE_SKILLS_RESULT_FILE": str(result_file),
            }
        )

        try:
            completed = subprocess.run(
                list(command),
                cwd=str(resolved_root),
                env=child_env,
                check=False,
            )
        except OSError as exc:
            raise RuntimeError(f"Failed to execute wrapped command {list(command)!r}: {exc}") from exc

        if completed.returncode != 0:
            summary_obj = {
                "status": "failed",
                "triggered": True,
                "command_exit_code": completed.returncode,
                "gate": gate,
            }
            return completed.returncode, summary_obj

        post_head_sha = _workflow_state.resolve_commit_sha(resolved_root, head_ref)
        post_state_commit_sha = _workflow_state.resolve_optional_ref(
            resolved_root, state_cfg.git_ref
        )
        ref_advanced = (
            post_state_commit_sha is not None
            and post_state_commit_sha != pre_state_commit_sha
        )
        result_exists = result_file.is_file()

        if ref_advanced and result_exists:
            raise RuntimeError(
                "Wrapped command both updated the Git state ref directly and wrote CODE_SKILLS_RESULT_FILE"
            )

        allowed_shas = {pre_head_sha, post_head_sha}

        if result_exists:
            record = _parse_result_file(
                result_file,
                allowed_head_shas=allowed_shas,
                default_head_sha=pre_head_sha,
                target_scope=normalized_scope,
            )
            state_update = _workflow_state.write_workflow_state(
                repo_root=resolved_root,
                state_ref=state_cfg.git_ref,
                record=record,
                remote=state_cfg.remote,
                sync=do_sync,
            )
        elif ref_advanced:
            read_back = _workflow_state.read_workflow_state(
                repo_root=resolved_root,
                state_ref=state_cfg.git_ref,
                workflow="auto-refactor",
                target_scope=normalized_scope,
                remote=state_cfg.remote,
                sync=False,
            )
            record_dict = read_back["record"]
            if not read_back["exists"] or not isinstance(record_dict, dict):
                raise RuntimeError(
                    f"State ref {state_cfg.git_ref} changed during execution, "
                    f"but no valid inter-workflow record was found for scope {gate['scope_key']}"
                )
            if record_dict["last_run_head_sha"] not in allowed_shas:
                raise ValueError(
                    f"Committed state last_run_head_sha {record_dict['last_run_head_sha']!r} "
                    f"does not match execution head SHAs {sorted(allowed_shas)}"
                )
            push_info = None
            if do_sync:
                push_info = _workflow_state.push_state_ref(
                    resolved_root, state_cfg.git_ref, state_cfg.remote
                )
            state_update = {
                "written": True,
                "state_ref": state_cfg.git_ref,
                "state_commit_sha": post_state_commit_sha,
                "blob_path": read_back["blob_path"],
                "push": push_info,
                "record": record_dict,
            }
        else:
            raise RuntimeError(
                "Wrapped auto-refactor command exited 0 without recording inter-workflow state "
                "(write CODE_SKILLS_RESULT_FILE or call skills/git-workflow-state/scripts/workflow_state.py write)"
            )

        summary_obj = {
            "status": "completed",
            "triggered": True,
            "command_exit_code": 0,
            "gate": gate,
            "state_update": state_update,
        }
        return 0, summary_obj


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for periodic auto-refactor wrapper."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    wrapper_args, command = split_wrapper_argv(raw_argv)

    parser = argparse.ArgumentParser(
        description=(
            "Periodic wrapper for auto-refactor that skips runs after a no-findings "
            "run until non-excluded code changes are committed."
        )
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
        help="Optional target path(s) inside repo_root.",
    )
    parser.add_argument(
        "--head-ref",
        default="HEAD",
        help="Git revision to inspect (default: HEAD).",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Disable fetching/pushing workflow_state.git_ref against remote.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass the periodic skip gate and force execution.",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Evaluate the periodic gate and print JSON without running a command.",
    )
    parser.add_argument(
        "--exit-code",
        action="store_true",
        help="Exit with code 2 when skipped, 0 when triggered/completed, 1 on wrapper error.",
    )
    parser.add_argument(
        "--summary-file",
        type=Path,
        default=None,
        help="Optional path to write the full JSON execution summary.",
    )

    args = parser.parse_args(wrapper_args)

    try:
        exit_code, summary = run_periodic(
            repo_root=args.repo_root,
            config_path=args.config,
            target_scope=args.scope,
            head_ref=args.head_ref,
            sync=False if args.no_sync else None,
            force=args.force,
            check_only=args.check_only,
            use_exit_code=args.exit_code,
            command=command,
        )
        if args.summary_file is not None:
            args.summary_file.parent.mkdir(parents=True, exist_ok=True)
            args.summary_file.write_text(
                json.dumps(summary, indent=2) + "\n", encoding="utf-8"
            )

        status = summary["status"]
        if status in ("skipped", "trigger"):
            sys.stdout.write(json.dumps(summary, indent=2) + "\n")
        elif status == "completed":
            state_rec = summary["state_update"]["record"]  # type: ignore[index]
            sys.stderr.write(
                f"auto-refactor periodic run completed: outcome={state_rec['outcome']} "
                f"head={state_rec['last_run_head_sha'][:12]}\n"
            )
        return exit_code
    except (ValueError, RuntimeError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
