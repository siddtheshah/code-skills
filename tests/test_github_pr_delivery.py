"""Unit and real-git integration tests for refactor-execution & github-pr-delivery."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
DELIVER_PR_PATH = (
    REPO_ROOT / "skills" / "github-pr-delivery" / "scripts" / "deliver_pr.py"
)
STATE_HELPER_PATH = (
    REPO_ROOT / "skills" / "git-workflow-state" / "scripts" / "workflow_state.py"
)
WRAPPER_PATH = (
    REPO_ROOT / "workflows" / "auto-refactor" / "scripts" / "run_periodic.py"
)

_DELIVER_SPEC = importlib.util.spec_from_file_location("deliver_pr", DELIVER_PR_PATH)
assert _DELIVER_SPEC is not None and _DELIVER_SPEC.loader is not None
dp_mod = importlib.util.module_from_spec(_DELIVER_SPEC)
sys.modules["deliver_pr"] = dp_mod
_DELIVER_SPEC.loader.exec_module(dp_mod)

_STATE_SPEC = importlib.util.spec_from_file_location("workflow_state", STATE_HELPER_PATH)
assert _STATE_SPEC is not None and _STATE_SPEC.loader is not None
ws_mod = importlib.util.module_from_spec(_STATE_SPEC)
sys.modules["workflow_state"] = ws_mod
_STATE_SPEC.loader.exec_module(ws_mod)

_WRAP_SPEC = importlib.util.spec_from_file_location("run_periodic", WRAPPER_PATH)
assert _WRAP_SPEC is not None and _WRAP_SPEC.loader is not None
rp_mod = importlib.util.module_from_spec(_WRAP_SPEC)
sys.modules["run_periodic"] = rp_mod
_WRAP_SPEC.loader.exec_module(rp_mod)

SAMPLE_PLAN_HASH = "0123456789ab"
SAMPLE_TS = "2026-12-06T22:15:00Z"


def _handle_windows_readonly(func, path: str, _exc: BaseException) -> None:
    """Clear read-only bits on Windows .git objects during cleanup."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _git(cwd: Path, *args: str) -> str:
    """Run git in cwd and assert exit 0."""
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed in {cwd}: {proc.stderr or proc.stdout}"
        )
    return proc.stdout.strip()


def _write_pr_delivery_config(
    config_path: Path,
    *,
    create_pr: bool = True,
    pr_draft: bool = False,
    pr_remote: str = "origin",
    pr_base_branch: str = "auto",
    pr_branch_prefix: str = "auto-refactor/",
    pr_labels: list[str] | None = None,
    sync_with_remote: bool = True,
) -> Path:
    """Write a complete valid config.yaml for PR delivery and periodic wrapper tests."""
    lines = [
        "plugin_version: 1",
        "default_workflow: code-review",
        "workflow_state:",
        "  git_ref: refs/code-skills/state",
        f"  remote: {pr_remote}",
        f"  sync_with_remote: {'true' if sync_with_remote else 'false'}",
        "auto_refactor:",
        "  history_commit_limit: 50",
        "  min_co_change_commits: 2",
        "  min_co_change_confidence_pct: 40",
        "  max_files_per_commit: 25",
        "  exclude_path_patterns:",
        '    - "*.lock"',
        '    - "docs/*"',
        "  periodic_skip_if_no_findings_until_code_change: true",
        f"  create_pr: {'true' if create_pr else 'false'}",
        f"  pr_draft: {'true' if pr_draft else 'false'}",
        f"  pr_remote: {pr_remote}",
        f"  pr_base_branch: {pr_base_branch}",
        f'  pr_branch_prefix: "{pr_branch_prefix}"',
    ]
    if pr_labels is not None:
        lines.append("  pr_labels:")
        for label in pr_labels:
            lines.append(f'    - "{label}"')
    lines.append("")
    config_path.write_text("\n".join(lines), encoding="utf-8")
    return config_path


def _create_stub_gh(stub_dir: Path) -> tuple[str, Path, Path]:
    """Create a cross-platform stub gh executable driven by a JSON behavior file."""
    stub_dir.mkdir(parents=True, exist_ok=True)
    log_path = stub_dir / "gh_calls.jsonl"
    state_path = stub_dir / "gh_state.json"
    state_path.write_text(
        json.dumps(
            {
                "auth_exit": 0,
                "open_prs": [],
                "create_url": "https://github.com/example/repo/pull/42",
                "create_exit": 0,
            }
        ),
        encoding="utf-8",
    )

    py_stub = stub_dir / "gh_stub.py"
    py_stub.write_text(
        """import json
import sys
from pathlib import Path

stub_dir = Path(__file__).resolve().parent
state = json.loads((stub_dir / "gh_state.json").read_text(encoding="utf-8"))
with (stub_dir / "gh_calls.jsonl").open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")

args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    code = int(state.get("auth_exit", 0))
    if code != 0:
        sys.stderr.write("not logged into any GitHub hosts\\n")
    else:
        sys.stdout.write("github.com: Logged in\\n")
    raise SystemExit(code)

if args[:2] == ["pr", "list"]:
    sys.stdout.write(json.dumps(state.get("open_prs", [])) + "\\n")
    raise SystemExit(0)

if args[:2] == ["pr", "create"]:
    code = int(state.get("create_exit", 0))
    if code != 0:
        sys.stderr.write("pull request create failed\\n")
        raise SystemExit(code)
    sys.stdout.write(str(state.get("create_url", "")) + "\\n")
    raise SystemExit(0)

sys.stderr.write(f"unexpected gh invocation: {args!r}\\n")
raise SystemExit(2)
""",
        encoding="utf-8",
    )

    if os.name == "nt":
        wrapper = stub_dir / "gh.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{py_stub}" %*\r\n',
            encoding="utf-8",
        )
    else:
        wrapper = stub_dir / "gh"
        wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{py_stub}" "$@"\n',
            encoding="utf-8",
        )
        os.chmod(wrapper, 0o755)
    return str(wrapper), log_path, state_path


def _read_gh_calls(log_path: Path) -> list[list[str]]:
    """Read logged stub gh invocations."""
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _setup_repo_with_origin(tmp_path: Path) -> tuple[Path, Path, str]:
    """Create a bare origin remote and local clone on main with one commit."""
    remote_dir = tmp_path / "origin.git"
    work_dir = tmp_path / "repo"
    remote_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    _git(remote_dir, "init", "--bare")
    _git(work_dir, "init", "-b", "main")
    _git(work_dir, "config", "user.name", "Test User")
    _git(work_dir, "config", "user.email", "test@example.com")
    (work_dir / "src").mkdir(parents=True, exist_ok=True)
    (work_dir / "src" / "service.py").write_text(
        "def run():\n    return 'ok'\n", encoding="utf-8"
    )
    _git(work_dir, "add", ".")
    _git(work_dir, "commit", "-m", "Initial commit")
    _git(work_dir, "remote", "add", "origin", str(remote_dir))
    _git(work_dir, "push", "-u", "origin", "main")
    _git(remote_dir, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(work_dir, "remote", "set-head", "origin", "main")
    head_sha = _git(work_dir, "rev-parse", "HEAD")
    return work_dir, remote_dir, head_sha


def _render_report_body(
    dest_path: Path,
    *,
    head_sha: str,
    plan_hash: str = SAMPLE_PLAN_HASH,
    state: str = "refactor_complete",
) -> Path:
    """Write a valid rendered refactor-report PR body outside the repo worktree."""
    body = (
        f"<!-- code-skills:v1 workflow=auto-refactor state={state} "
        f"head_sha={head_sha} plan_hash={plan_hash} updated_at={SAMPLE_TS} -->\n\n"
        "## Auto-Refactor Report\n\n"
        "- Consolidated duplicated config validation.\n"
    )
    dest_path.write_text(body, encoding="utf-8")
    return dest_path


class PrDeliveryUnitTests(unittest.TestCase):
    def test_load_pr_delivery_config_strict_validation(self) -> None:
        cfg = dp_mod.load_pr_delivery_config(REPO_ROOT / "config.yaml")
        self.assertIs(cfg.create_pr, True)
        self.assertIs(cfg.pr_draft, False)
        self.assertEqual(cfg.pr_remote, "origin")
        self.assertEqual(cfg.pr_base_branch, "auto")
        self.assertEqual(cfg.pr_branch_prefix, "auto-refactor/")
        self.assertEqual(cfg.pr_labels, ())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_with_labels = _write_pr_delivery_config(
                tmp_path / "labels.yaml",
                pr_labels=["refactor", "automated", "refactor"],
            )
            loaded = dp_mod.load_pr_delivery_config(cfg_with_labels)
            self.assertEqual(loaded.pr_labels, ("refactor", "automated"))

            with self.assertRaises(ValueError):
                dp_mod.load_pr_delivery_config(tmp_path / "missing.yaml")

            bad_configs = [
                "plugin_version: 1\n",
                "auto_refactor:\n  create_pr: 'yes'\n  pr_draft: false\n  pr_remote: origin\n  pr_base_branch: auto\n  pr_branch_prefix: 'auto-refactor/'\n",
                "auto_refactor:\n  create_pr: true\n  pr_draft: 0\n  pr_remote: origin\n  pr_base_branch: auto\n  pr_branch_prefix: 'auto-refactor/'\n",
                "auto_refactor:\n  create_pr: true\n  pr_draft: false\n  pr_remote: ''\n  pr_base_branch: auto\n  pr_branch_prefix: 'auto-refactor/'\n",
                "auto_refactor:\n  create_pr: true\n  pr_draft: false\n  pr_remote: origin\n  pr_base_branch: 'refs/heads/main'\n  pr_branch_prefix: 'auto-refactor/'\n",
                "auto_refactor:\n  create_pr: true\n  pr_draft: false\n  pr_remote: origin\n  pr_base_branch: auto\n  pr_branch_prefix: 'auto-refactor'\n",
                "auto_refactor:\n  create_pr: true\n  pr_draft: false\n  pr_remote: origin\n  pr_base_branch: auto\n  pr_branch_prefix: 'auto..refactor/'\n",
                "auto_refactor:\n  create_pr: true\n  pr_draft: false\n  pr_remote: origin\n  pr_base_branch: auto\n  pr_branch_prefix: 'auto-refactor/'\n  pr_labels: bad\n",
            ]
            for idx, content in enumerate(bad_configs):
                bad_path = tmp_path / f"bad_{idx}.yaml"
                bad_path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    dp_mod.load_pr_delivery_config(bad_path)

    def test_branch_naming_and_validation_strict(self) -> None:
        default_branch = dp_mod.build_refactor_branch_name(
            "auto-refactor/", None, SAMPLE_PLAN_HASH
        )
        self.assertEqual(default_branch, f"auto-refactor/default-{SAMPLE_PLAN_HASH}")

        scoped_a = dp_mod.build_refactor_branch_name(
            "auto-refactor/", ["src/auth/login.py", "src/auth/token.py"], SAMPLE_PLAN_HASH
        )
        scoped_b = dp_mod.build_refactor_branch_name(
            "auto-refactor/", ["src/auth/token.py", "src/auth/login.py"], SAMPLE_PLAN_HASH
        )
        self.assertEqual(scoped_a, scoped_b)
        self.assertTrue(scoped_a.startswith("auto-refactor/"))
        self.assertTrue(scoped_a.endswith(f"-{SAMPLE_PLAN_HASH}"))

        for bad_hash in ("short", "A" * 12, "zzzzzzzzzzzz"):
            with self.assertRaises(ValueError):
                dp_mod.build_refactor_branch_name("auto-refactor/", None, bad_hash)

        for bad_branch in (
            "main",
            "master",
            "HEAD",
            "",
            "has space",
            "-leading-dash",
            "/leading-slash",
            "trailing-slash/",
            "refs/heads/auto-refactor/x",
            "auto-refactor//bad",
            "auto-refactor/a..b",
            "auto-refactor/test.lock",
        ):
            with self.assertRaises(ValueError):
                dp_mod.validate_refactor_branch_name(bad_branch, base_branch="develop")

        with self.assertRaises(ValueError):
            dp_mod.validate_refactor_branch_name("release-1", base_branch="release-1")

    def test_pr_body_marker_validation_strict(self) -> None:
        sample_sha = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            valid_body = _render_report_body(tmp_path / "valid.md", head_sha=sample_sha)
            parsed = dp_mod.validate_pr_body_file(
                valid_body,
                base_head_sha=sample_sha,
                plan_hash=SAMPLE_PLAN_HASH,
                require_state_marker=True,
            )
            assert parsed is not None
            self.assertEqual(parsed["state"], "refactor_complete")
            self.assertEqual(parsed["head_sha"], sample_sha)
            self.assertEqual(parsed["plan_hash"], SAMPLE_PLAN_HASH)

            plain_body = tmp_path / "plain.md"
            plain_body.write_text("## Summary\n- Refactored.\n", encoding="utf-8")
            self.assertIsNone(
                dp_mod.validate_pr_body_file(
                    plain_body,
                    base_head_sha=sample_sha,
                    require_state_marker=False,
                )
            )
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(
                    plain_body,
                    base_head_sha=sample_sha,
                    require_state_marker=True,
                )

            empty_body = tmp_path / "empty.md"
            empty_body.write_text("   \n", encoding="utf-8")
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(empty_body, base_head_sha=sample_sha)
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(
                    tmp_path / "missing.md", base_head_sha=sample_sha
                )

            wrong_state = _render_report_body(
                tmp_path / "wrong_state.md",
                head_sha=sample_sha,
                state="awaiting_refactor_approval",
            )
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(
                    wrong_state, base_head_sha=sample_sha, plan_hash=SAMPLE_PLAN_HASH
                )

            wrong_sha = _render_report_body(
                tmp_path / "wrong_sha.md", head_sha="b" * 40
            )
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(
                    wrong_sha, base_head_sha=sample_sha, plan_hash=SAMPLE_PLAN_HASH
                )

            wrong_hash = _render_report_body(
                tmp_path / "wrong_hash.md",
                head_sha=sample_sha,
                plan_hash="fedcba987654",
            )
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(
                    wrong_hash, base_head_sha=sample_sha, plan_hash=SAMPLE_PLAN_HASH
                )

            malformed = tmp_path / "malformed.md"
            malformed.write_text(
                "<!-- code-skills:v1 workflow=auto-refactor broken -->\nbody\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                dp_mod.validate_pr_body_file(malformed, base_head_sha=sample_sha)


class PrDeliveryGitIntegrationTests(unittest.TestCase):
    def test_prepare_branch_and_publish_ready_pr_end_to_end(self) -> None:
        tmp_dir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmp_dir)
            work_dir, remote_dir, base_sha = _setup_repo_with_origin(tmp_path)
            cfg_path = _write_pr_delivery_config(tmp_path / "config.yaml")
            gh_bin, gh_log, _ = _create_stub_gh(tmp_path / "stub_bin")

            prep = dp_mod.prepare_branch(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
            )
            refactor_branch = f"auto-refactor/default-{SAMPLE_PLAN_HASH}"
            self.assertEqual(prep["status"], "branch_prepared")
            self.assertEqual(prep["refactor_branch"], refactor_branch)
            self.assertEqual(prep["base_branch"], "main")
            self.assertEqual(prep["base_head_sha"], base_sha)
            self.assertEqual(
                _git(work_dir, "symbolic-ref", "--short", "HEAD"), refactor_branch
            )

            (work_dir / "src" / "service.py").write_text(
                "def run():\n    return 'refactored'\n", encoding="utf-8"
            )
            _git(work_dir, "add", "src/service.py")
            _git(work_dir, "commit", "-m", "refactor(R1): simplify service")

            body_file = _render_report_body(
                tmp_path / "pr_body.md", head_sha=base_sha
            )
            receipt = dp_mod.publish_pr(
                repo_root=work_dir,
                config_path=cfg_path,
                base_head_sha=base_sha,
                plan_hash=SAMPLE_PLAN_HASH,
                title="auto-refactor: simplify service",
                body_file=body_file,
                require_state_marker=True,
                restore_branch=True,
                gh_bin=gh_bin,
            )
            self.assertEqual(receipt["pr_status"], "pr_created")
            self.assertIs(receipt["create_pr"], True)
            self.assertEqual(receipt["refactor_branch"], refactor_branch)
            self.assertEqual(receipt["base_branch"], "main")
            self.assertEqual(receipt["commits_ahead"], 1)
            self.assertIs(receipt["is_draft"], False)
            self.assertEqual(
                receipt["pr_url"], "https://github.com/example/repo/pull/42"
            )
            self.assertEqual(receipt["pr_number"], 42)
            self.assertEqual(
                receipt["pushed_ref"], f"refs/heads/{refactor_branch}"
            )
            self.assertEqual(_git(work_dir, "symbolic-ref", "--short", "HEAD"), "main")

            remote_refs = _git(remote_dir, "show-ref", "--heads")
            self.assertIn(f"refs/heads/{refactor_branch}", remote_refs)

            gh_calls = _read_gh_calls(gh_log)
            create_calls = [c for c in gh_calls if c[:2] == ["pr", "create"]]
            self.assertEqual(len(create_calls), 1)
            self.assertNotIn("--draft", create_calls[0])
            self.assertIn("--base", create_calls[0])
            self.assertEqual(create_calls[0][create_calls[0].index("--base") + 1], "main")
            self.assertEqual(
                create_calls[0][create_calls[0].index("--head") + 1], refactor_branch
            )
        finally:
            shutil.rmtree(tmp_dir, onerror=_handle_windows_readonly)

    def test_publish_draft_pr_and_labels(self) -> None:
        tmp_dir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmp_dir)
            work_dir, _, base_sha = _setup_repo_with_origin(tmp_path)
            cfg_path = _write_pr_delivery_config(
                tmp_path / "config.yaml",
                pr_draft=True,
                pr_labels=["automated-refactor", "tech-debt"],
            )
            gh_bin, gh_log, _ = _create_stub_gh(tmp_path / "stub_bin")

            dp_mod.prepare_branch(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
            )
            (work_dir / "src" / "service.py").write_text(
                "def run():\n    return 'draft'\n", encoding="utf-8"
            )
            _git(work_dir, "add", "src/service.py")
            _git(work_dir, "commit", "-m", "refactor(R1): draft change")

            body_file = _render_report_body(
                tmp_path / "pr_body.md", head_sha=base_sha
            )
            receipt = dp_mod.publish_pr(
                repo_root=work_dir,
                config_path=cfg_path,
                base_head_sha=base_sha,
                plan_hash=SAMPLE_PLAN_HASH,
                title="auto-refactor: draft PR",
                body_file=body_file,
                labels=["extra"],
                require_state_marker=True,
                gh_bin=gh_bin,
            )
            self.assertIs(receipt["is_draft"], True)
            self.assertEqual(
                receipt["labels"], ["automated-refactor", "tech-debt", "extra"]
            )
            create_calls = [
                c for c in _read_gh_calls(gh_log) if c[:2] == ["pr", "create"]
            ]
            self.assertEqual(len(create_calls), 1)
            self.assertIn("--draft", create_calls[0])
            self.assertEqual(
                [
                    create_calls[0][idx + 1]
                    for idx, tok in enumerate(create_calls[0])
                    if tok == "--label"
                ],
                ["automated-refactor", "tech-debt", "extra"],
            )
        finally:
            shutil.rmtree(tmp_dir, onerror=_handle_windows_readonly)

    def test_check_existing_and_idempotent_publish_pr(self) -> None:
        tmp_dir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmp_dir)
            work_dir, _, base_sha = _setup_repo_with_origin(tmp_path)
            cfg_path = _write_pr_delivery_config(tmp_path / "config.yaml")
            gh_bin, gh_log, gh_state = _create_stub_gh(tmp_path / "stub_bin")
            refactor_branch = f"auto-refactor/default-{SAMPLE_PLAN_HASH}"
            gh_state.write_text(
                json.dumps(
                    {
                        "auth_exit": 0,
                        "open_prs": [
                            {
                                "number": 77,
                                "url": "https://github.com/example/repo/pull/77",
                                "title": "existing PR",
                                "isDraft": False,
                                "baseRefName": "main",
                                "headRefName": refactor_branch,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            existing = dp_mod.check_existing_pr(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
                gh_bin=gh_bin,
            )
            self.assertIs(existing["exists"], True)
            self.assertEqual(existing["existing_pr"]["number"], 77)  # type: ignore[index]

            dp_mod.prepare_branch(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
            )
            (work_dir / "src" / "service.py").write_text(
                "def run():\n    return 'updated'\n", encoding="utf-8"
            )
            _git(work_dir, "add", "src/service.py")
            _git(work_dir, "commit", "-m", "refactor(R1): update")

            body_file = _render_report_body(
                tmp_path / "pr_body.md", head_sha=base_sha
            )
            receipt = dp_mod.publish_pr(
                repo_root=work_dir,
                config_path=cfg_path,
                base_head_sha=base_sha,
                plan_hash=SAMPLE_PLAN_HASH,
                title="auto-refactor: update",
                body_file=body_file,
                require_state_marker=True,
                gh_bin=gh_bin,
            )
            self.assertEqual(receipt["pr_status"], "existing_pr_updated")
            self.assertEqual(
                receipt["pr_url"], "https://github.com/example/repo/pull/77"
            )
            self.assertEqual(receipt["pr_number"], 77)
            create_calls = [
                c for c in _read_gh_calls(gh_log) if c[:2] == ["pr", "create"]
            ]
            self.assertEqual(create_calls, [])
        finally:
            shutil.rmtree(tmp_dir, onerror=_handle_windows_readonly)

    def test_local_only_mode_create_pr_false(self) -> None:
        tmp_dir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmp_dir)
            work_dir, remote_dir, base_sha = _setup_repo_with_origin(tmp_path)
            cfg_path = _write_pr_delivery_config(
                tmp_path / "config.yaml", create_pr=False
            )
            gh_bin, gh_log, _ = _create_stub_gh(tmp_path / "stub_bin")

            existing = dp_mod.check_existing_pr(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
                gh_bin=gh_bin,
            )
            self.assertIs(existing["create_pr"], False)
            self.assertIs(existing["exists"], False)

            dp_mod.prepare_branch(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
            )
            (work_dir / "src" / "service.py").write_text(
                "def run():\n    return 'local'\n", encoding="utf-8"
            )
            _git(work_dir, "add", "src/service.py")
            _git(work_dir, "commit", "-m", "refactor(R1): local change")

            body_file = _render_report_body(
                tmp_path / "pr_body.md", head_sha=base_sha
            )
            receipt = dp_mod.publish_pr(
                repo_root=work_dir,
                config_path=cfg_path,
                base_head_sha=base_sha,
                plan_hash=SAMPLE_PLAN_HASH,
                title="auto-refactor: local",
                body_file=body_file,
                require_state_marker=True,
                gh_bin=gh_bin,
            )
            self.assertEqual(receipt["pr_status"], "skipped_local_only")
            self.assertIs(receipt["create_pr"], False)
            self.assertIsNone(receipt["pushed_ref"])
            self.assertIsNone(receipt["pr_url"])
            self.assertIsNone(receipt["pr_number"])
            self.assertEqual(_read_gh_calls(gh_log), [])
            self.assertNotIn(
                f"refs/heads/auto-refactor/default-{SAMPLE_PLAN_HASH}",
                _git(remote_dir, "show-ref", "--heads"),
            )
        finally:
            shutil.rmtree(tmp_dir, onerror=_handle_windows_readonly)

    def test_fail_loud_hygiene_and_error_guards(self) -> None:
        tmp_dir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmp_dir)
            work_dir, remote_dir, base_sha = _setup_repo_with_origin(tmp_path)
            cfg_path = _write_pr_delivery_config(tmp_path / "config.yaml")
            gh_bin, _, gh_state = _create_stub_gh(tmp_path / "stub_bin")

            # Dirty worktree blocks prepare_branch.
            (work_dir / "untracked.txt").write_text("dirty\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                dp_mod.prepare_branch(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    plan_hash=SAMPLE_PLAN_HASH,
                )
            (work_dir / "untracked.txt").unlink()

            # Protected branch rejected.
            with self.assertRaises(ValueError):
                dp_mod.prepare_branch(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    branch="main",
                )

            # Prepare valid branch.
            prep = dp_mod.prepare_branch(
                repo_root=work_dir,
                config_path=cfg_path,
                plan_hash=SAMPLE_PLAN_HASH,
            )
            refactor_branch = str(prep["refactor_branch"])

            # Existing local branch blocks duplicate prepare_branch.
            with self.assertRaises(RuntimeError):
                dp_mod.prepare_branch(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    plan_hash=SAMPLE_PLAN_HASH,
                )

            body_file = _render_report_body(
                tmp_path / "pr_body.md", head_sha=base_sha
            )

            # 0 commits ahead blocks publish_pr.
            with self.assertRaises(RuntimeError):
                dp_mod.publish_pr(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    base_head_sha=base_sha,
                    plan_hash=SAMPLE_PLAN_HASH,
                    title="empty PR",
                    body_file=body_file,
                    require_state_marker=True,
                    gh_bin=gh_bin,
                )

            # Commit refactor.
            (work_dir / "src" / "service.py").write_text(
                "def run():\n    return 'v2'\n", encoding="utf-8"
            )
            _git(work_dir, "add", "src/service.py")
            _git(work_dir, "commit", "-m", "refactor(R1): v2")

            # Dirty worktree blocks publish_pr.
            (work_dir / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                dp_mod.publish_pr(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    base_head_sha=base_sha,
                    plan_hash=SAMPLE_PLAN_HASH,
                    title="dirty PR",
                    body_file=body_file,
                    require_state_marker=True,
                    gh_bin=gh_bin,
                )
            (work_dir / "dirty.txt").unlink()

            # Unauthenticated gh fails loudly.
            gh_state.write_text(json.dumps({"auth_exit": 1}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                dp_mod.publish_pr(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    base_head_sha=base_sha,
                    plan_hash=SAMPLE_PLAN_HASH,
                    title="unauth PR",
                    body_file=body_file,
                    require_state_marker=True,
                    gh_bin=gh_bin,
                )
            gh_state.write_text(
                json.dumps(
                    {
                        "auth_exit": 0,
                        "open_prs": [],
                        "create_url": "https://github.com/example/repo/pull/55",
                        "create_exit": 0,
                    }
                ),
                encoding="utf-8",
            )

            # Non-ancestor base_head_sha fails loudly.
            _git(work_dir, "checkout", "--orphan", "other-root")
            _git(work_dir, "rm", "-rf", ".")
            (work_dir / "other.txt").write_text("x\n", encoding="utf-8")
            _git(work_dir, "add", ".")
            _git(work_dir, "commit", "-m", "Unrelated root")
            unrelated_sha = _git(work_dir, "rev-parse", "HEAD")
            _git(work_dir, "checkout", refactor_branch)
            with self.assertRaises(RuntimeError):
                dp_mod.publish_pr(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    base_head_sha=unrelated_sha,
                    plan_hash=SAMPLE_PLAN_HASH,
                    title="unrelated base",
                    body_file=_render_report_body(
                        tmp_path / "other_body.md", head_sha=unrelated_sha
                    ),
                    require_state_marker=True,
                    gh_bin=gh_bin,
                )

            # Non-fast-forward push rejection fails loudly (never force-pushes).
            _git(
                work_dir,
                "push",
                "origin",
                f"other-root:refs/heads/{refactor_branch}",
            )
            with self.assertRaises(RuntimeError):
                dp_mod.publish_pr(
                    repo_root=work_dir,
                    config_path=cfg_path,
                    base_head_sha=base_sha,
                    plan_hash=SAMPLE_PLAN_HASH,
                    title="non-ff PR",
                    body_file=body_file,
                    require_state_marker=True,
                    gh_bin=gh_bin,
                )
        finally:
            shutil.rmtree(tmp_dir, onerror=_handle_windows_readonly)

    def test_periodic_wrapper_compatibility_with_branch_and_pr_delivery(self) -> None:
        tmp_dir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmp_dir)
            work_dir, remote_dir, base_sha = _setup_repo_with_origin(tmp_path)
            cfg_path = _write_pr_delivery_config(tmp_path / "config.yaml")
            gh_bin, _, _ = _create_stub_gh(tmp_path / "stub_bin")

            runner_script = tmp_path / "run_refactor_and_pr.py"
            runner_script.write_text(
                f"""import json
import os
from pathlib import Path
import subprocess
import sys

repo = Path(os.environ["CODE_SKILLS_REPO_ROOT"])
cfg = Path(os.environ["CODE_SKILLS_CONFIG"])
head_sha = os.environ["CODE_SKILLS_HEAD_SHA"]
deliver = {str(DELIVER_PR_PATH)!r}
gh_bin = {gh_bin!r}
plan_hash = {SAMPLE_PLAN_HASH!r}

subprocess.run(
    [sys.executable, deliver, "prepare-branch", "--repo-root", str(repo), "--config", str(cfg), "--plan-hash", plan_hash],
    check=True,
)
(repo / "src" / "service.py").write_text("def run():\\n    return 'periodic-pr'\\n", encoding="utf-8")
subprocess.run(["git", "-C", str(repo), "add", "src/service.py"], check=True)
subprocess.run(["git", "-C", str(repo), "commit", "-m", "refactor(R1): periodic"], check=True)

body_path = Path(os.environ["CODE_SKILLS_RESULT_FILE"]).parent / "body.md"
body_path.write_text(
    f"<!-- code-skills:v1 workflow=auto-refactor state=refactor_complete head_sha={{head_sha}} plan_hash={{plan_hash}} updated_at=2026-12-06T22:15:00Z -->\\n\\n## Report\\n\\n- Done\\n",
    encoding="utf-8",
)
pub_proc = subprocess.run(
    [
        sys.executable,
        deliver,
        "publish-pr",
        "--repo-root",
        str(repo),
        "--config",
        str(cfg),
        "--plan-hash",
        plan_hash,
        "--base-head-sha",
        head_sha,
        "--title",
        "auto-refactor: periodic PR",
        "--body-file",
        str(body_path),
        "--require-state-marker",
        "--restore-branch",
        "--gh-bin",
        gh_bin,
    ],
    capture_output=True,
    text=True,
    check=True,
)
receipt = json.loads(pub_proc.stdout)
Path(os.environ["CODE_SKILLS_RESULT_FILE"]).write_text(
    json.dumps(
        {{
            "outcome": "findings_pushed",
            "findings_pushed": True,
            "last_run_head_sha": head_sha,
            "summary": f"Opened PR {{receipt['pr_url']}}",
        }}
    ),
    encoding="utf-8",
)
""",
                encoding="utf-8",
            )

            exit_code, summary = rp_mod.run_periodic(
                repo_root=work_dir,
                config_path=cfg_path,
                command=[sys.executable, str(runner_script)],
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(summary["status"], "completed")
            self.assertEqual(_git(work_dir, "symbolic-ref", "--short", "HEAD"), "main")
            self.assertEqual(_git(work_dir, "rev-parse", "HEAD"), base_sha)

            state_rec = summary["state_update"]["record"]  # type: ignore[index]
            self.assertEqual(state_rec["outcome"], "findings_pushed")
            self.assertIs(state_rec["findings_pushed"], True)
            self.assertEqual(state_rec["last_run_head_sha"], base_sha)
            self.assertIn(
                "https://github.com/example/repo/pull/42", state_rec["summary"]
            )
            self.assertIn(
                f"refs/heads/auto-refactor/default-{SAMPLE_PLAN_HASH}",
                _git(remote_dir, "show-ref", "--heads"),
            )
        finally:
            shutil.rmtree(tmp_dir, onerror=_handle_windows_readonly)


if __name__ == "__main__":
    unittest.main()
