"""Unit and real-git integration tests for committed inter-workflow state and run_periodic."""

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
STATE_HELPER_PATH = (
    REPO_ROOT / "skills" / "git-workflow-state" / "scripts" / "workflow_state.py"
)
WRAPPER_PATH = (
    REPO_ROOT / "workflows" / "auto-refactor" / "scripts" / "run_periodic.py"
)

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


def _handle_windows_readonly(func, path: str, _exc: BaseException) -> None:
    """Clear read-only bits on Windows .git pack/index objects during test cleanup."""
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


def _init_repo_with_commit(repo_dir: Path) -> str:
    """Initialize a normal git repo with user config and one initial commit."""
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.com")
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    (repo_dir / "docs").mkdir(parents=True, exist_ok=True)
    (repo_dir / "docs" / "notes.md").write_text("# Notes\n", encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "Initial commit")
    return _git(repo_dir, "rev-parse", "HEAD")


def _write_test_config(
    config_path: Path,
    *,
    git_ref: str = "refs/code-skills/state",
    remote: str = "origin",
    sync_with_remote: bool = True,
    periodic_skip: bool = True,
) -> Path:
    """Write a minimal valid config.yaml for git-workflow-state and run_periodic tests."""
    sync_str = "true" if sync_with_remote else "false"
    skip_str = "true" if periodic_skip else "false"
    config_path.write_text(
        "\n".join(
            [
                "plugin_version: 1",
                "default_workflow: code-review",
                "workflow_state:",
                f"  git_ref: {git_ref}",
                f"  remote: {remote}",
                f"  sync_with_remote: {sync_str}",
                "auto_refactor:",
                "  history_commit_limit: 50",
                "  min_co_change_commits: 2",
                "  min_co_change_confidence_pct: 40",
                "  max_files_per_commit: 25",
                "  exclude_path_patterns:",
                '    - "*.lock"',
                '    - "docs/*"',
                f"  periodic_skip_if_no_findings_until_code_change: {skip_str}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return config_path


def _commit_custom_blob_to_ref(
    repo_dir: Path, state_ref: str, blob_path: str, content: str
) -> str:
    """Directly commit arbitrary text onto state_ref using git plumbing (for negative tests)."""
    env = os.environ.copy()
    with tempfile.TemporaryDirectory() as tmpdir:
        env["GIT_INDEX_FILE"] = str(Path(tmpdir) / "index")
        blob_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "hash-object", "-w", "--stdin"],
            input=content.encode("utf-8"),
            capture_output=True,
            env=env,
            check=True,
        )
        blob_sha = blob_proc.stdout.decode("utf-8").strip()
        subprocess.run(
            [
                "git",
                "-C",
                str(repo_dir),
                "update-index",
                "--add",
                "--cacheinfo",
                f"100644,{blob_sha},{blob_path}",
            ],
            env=env,
            check=True,
        )
        tree_sha = subprocess.run(
            ["git", "-C", str(repo_dir), "write-tree"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        ).stdout.strip()
        commit_sha = subprocess.run(
            ["git", "-C", str(repo_dir), "commit-tree", tree_sha, "-m", "corrupt state"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        ).stdout.strip()
        subprocess.run(
            ["git", "-C", str(repo_dir), "update-ref", state_ref, commit_sha],
            check=True,
        )
        return commit_sha


class WorkflowStateUnitTests(unittest.TestCase):
    def test_config_loading_and_git_ref_validation_strict(self) -> None:
        cfg = ws_mod.load_workflow_state_config(REPO_ROOT / "config.yaml")
        self.assertEqual(cfg.git_ref, "refs/code-skills/state")
        self.assertEqual(cfg.remote, "origin")
        self.assertIs(cfg.sync_with_remote, True)

        skip_enabled, excludes = ws_mod.load_auto_refactor_periodic_config(
            REPO_ROOT / "config.yaml"
        )
        self.assertIs(skip_enabled, True)
        self.assertIn("docs/*", excludes)

        invalid_refs = [
            "",
            "refs/heads/main",
            "refs/heads/master",
            "refs/stash",
            "refs/pull/1/head",
            "refs/remotes/origin/state",
            "refs/tags/v1.0",
            "heads/main",
            "refs/code-skills",
            "refs/code-skills//state",
            "refs/code-skills/bad..name",
            "refs/code-skills/bad.lock",
            "refs/code-skills/with space",
            "-refs/code-skills/state",
        ]
        for bad_ref in invalid_refs:
            with self.assertRaises(ValueError, msg=f"Should reject ref: {bad_ref!r}"):
                ws_mod.validate_state_git_ref(bad_ref)

        tmpdir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmpdir)
            missing = tmp_path / "missing.yaml"
            with self.assertRaises(ValueError):
                ws_mod.load_workflow_state_config(missing)

            repo_dir = tmp_path / "repo"
            repo_dir.mkdir()
            _init_repo_with_commit(repo_dir)
            _git(repo_dir, "checkout", "-b", "feature/state-check")
            with self.assertRaises(ValueError):
                ws_mod.validate_state_git_ref(
                    "refs/heads/feature/state-check", repo_root=repo_dir
                )

            bad_sync = tmp_path / "bad_sync.yaml"
            bad_sync.write_text(
                "\n".join(
                    [
                        "workflow_state:",
                        "  git_ref: refs/code-skills/state",
                        "  remote: origin",
                        '  sync_with_remote: "yes"',
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                ws_mod.load_workflow_state_config(bad_sync)

            bad_periodic = tmp_path / "bad_periodic.yaml"
            bad_periodic.write_text(
                "\n".join(
                    [
                        "auto_refactor:",
                        '  periodic_skip_if_no_findings_until_code_change: "true"',
                        "  exclude_path_patterns:",
                        '    - "docs/*"',
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                ws_mod.load_auto_refactor_periodic_config(bad_periodic)
        finally:
            shutil.rmtree(tmpdir, onerror=_handle_windows_readonly)

    def test_inter_workflow_schema_strictly_rejects_intra_workflow_state(self) -> None:
        sample_sha = "a" * 40
        rec_no_findings = ws_mod.build_inter_workflow_record(
            workflow="auto-refactor",
            last_run_head_sha=sample_sha,
            outcome="no_findings",
            summary="0 qualifying clusters",
            recorded_at="2026-12-06T22:00:00Z",
        )
        self.assertIs(rec_no_findings.findings_pushed, False)
        self.assertEqual(rec_no_findings.scope_key, "default")
        self.assertEqual(rec_no_findings.target_scope, (".",))

        rec_pushed = ws_mod.build_inter_workflow_record(
            workflow="auto-refactor",
            last_run_head_sha=sample_sha,
            outcome="findings_pushed",
            target_scope=["src/backend/"],
            summary="Proposed R1",
            recorded_at="2026-12-06T22:05:00Z",
        )
        self.assertIs(rec_pushed.findings_pushed, True)
        self.assertEqual(rec_pushed.target_scope, ("src/backend",))
        self.assertTrue(rec_pushed.scope_key.startswith("src_backend-"))

        # Every single intra-workflow key must be explicitly rejected.
        for forbidden_key in sorted(ws_mod.FORBIDDEN_INTRA_WORKFLOW_KEYS):
            bad_payload = rec_no_findings.to_dict()
            bad_payload[forbidden_key] = "intra-workflow-artifact"
            with self.assertRaises(ValueError) as ctx:
                ws_mod.validate_inter_workflow_record(bad_payload)
            self.assertIn("inter-workflow", str(ctx.exception).lower())
            self.assertIn(forbidden_key, str(ctx.exception))

        # Contradictions, unknown keys, bad SHAs, bad timestamps, bad scopes must raise.
        bad_cases = [
            {**rec_no_findings.to_dict(), "findings_pushed": True},
            {**rec_pushed.to_dict(), "findings_pushed": False},
            {**rec_no_findings.to_dict(), "extra": 1},
            {**rec_no_findings.to_dict(), "schema_version": True},
            {**rec_no_findings.to_dict(), "schema_version": 2},
            {**rec_no_findings.to_dict(), "last_run_head_sha": "short"},
            {**rec_no_findings.to_dict(), "recorded_at": "2026-13-45T00:00:00Z"},
            {**rec_no_findings.to_dict(), "scope_key": "wrong"},
        ]
        for bad_case in bad_cases:
            with self.assertRaises(ValueError):
                ws_mod.validate_inter_workflow_record(bad_case)

        for bad_scope in ("/etc/passwd", "../escape", "src/../outside", "C:/abs", ""):
            with self.assertRaises(ValueError):
                ws_mod.normalize_target_scope(bad_scope)


class WorkflowStateGitIntegrationTests(unittest.TestCase):
    def test_plumbing_preserves_dirty_worktree_and_isolates_scopes(self) -> None:
        tmpdir = tempfile.mkdtemp()
        try:
            repo_dir = Path(tmpdir) / "repo"
            repo_dir.mkdir()
            head_sha = _init_repo_with_commit(repo_dir)

            # Dirty tracked file, staged file, and untracked file.
            (repo_dir / "src" / "app.py").write_text(
                "def hello():\n    return 99\n", encoding="utf-8"
            )
            (repo_dir / "src" / "staged.py").write_text("X = 1\n", encoding="utf-8")
            _git(repo_dir, "add", "src/staged.py")
            (repo_dir / "scratch.tmp").write_text("untracked", encoding="utf-8")

            status_before = _git(repo_dir, "status", "--porcelain")

            rec_default = ws_mod.build_inter_workflow_record(
                workflow="auto-refactor",
                last_run_head_sha=head_sha,
                outcome="no_findings",
                summary="clean default",
            )
            ws_mod.write_workflow_state(
                repo_dir, "refs/code-skills/state", rec_default, sync=False
            )

            rec_scoped = ws_mod.build_inter_workflow_record(
                workflow="auto-refactor",
                last_run_head_sha=head_sha,
                outcome="findings_pushed",
                target_scope=["src"],
                summary="R1 in src",
            )
            ws_mod.write_workflow_state(
                repo_dir, "refs/code-skills/state", rec_scoped, sync=False
            )

            rec_other_wf = ws_mod.build_inter_workflow_record(
                workflow="code-review",
                last_run_head_sha=head_sha,
                outcome="findings_pushed",
                summary="PR review",
            )
            ws_mod.write_workflow_state(
                repo_dir, "refs/code-skills/state", rec_other_wf, sync=False
            )

            self.assertEqual(_git(repo_dir, "rev-parse", "HEAD"), head_sha)
            self.assertEqual(_git(repo_dir, "status", "--porcelain"), status_before)

            read_default = ws_mod.read_workflow_state(
                repo_dir, "refs/code-skills/state", "auto-refactor", sync=False
            )
            read_scoped = ws_mod.read_workflow_state(
                repo_dir,
                "refs/code-skills/state",
                "auto-refactor",
                target_scope=["src"],
                sync=False,
            )
            read_other = ws_mod.read_workflow_state(
                repo_dir, "refs/code-skills/state", "code-review", sync=False
            )
            self.assertEqual(read_default["record"]["outcome"], "no_findings")
            self.assertEqual(read_scoped["record"]["outcome"], "findings_pushed")
            self.assertEqual(read_other["record"]["outcome"], "findings_pushed")

            # Corrupt JSON on state ref fails loudly on read.
            _commit_custom_blob_to_ref(
                repo_dir,
                "refs/code-skills/state",
                ws_mod.state_blob_path("auto-refactor", "default"),
                "{not-valid-json",
            )
            with self.assertRaises(ValueError):
                ws_mod.read_workflow_state(
                    repo_dir, "refs/code-skills/state", "auto-refactor", sync=False
                )
        finally:
            shutil.rmtree(tmpdir, onerror=_handle_windows_readonly)

    def test_multi_checkout_portability_skip_and_retrigger_lifecycle(self) -> None:
        tmpdir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmpdir)
            bare_origin = tmp_path / "origin.git"
            bare_origin.mkdir()
            _git(bare_origin, "init", "--bare", "-b", "main")

            seed = tmp_path / "seed"
            seed.mkdir()
            sha_1 = _init_repo_with_commit(seed)
            (seed / "src" / "backend").mkdir(parents=True, exist_ok=True)
            (seed / "src" / "backend" / "api.py").write_text("API = 1\n", encoding="utf-8")
            (seed / "src" / "frontend").mkdir(parents=True, exist_ok=True)
            (seed / "src" / "frontend" / "ui.ts").write_text("export const UI = 1;\n", encoding="utf-8")
            _git(seed, "add", ".")
            _git(seed, "commit", "-m", "Add backend and frontend")
            sha_1 = _git(seed, "rev-parse", "HEAD")
            _git(seed, "remote", "add", "origin", str(bare_origin))
            _git(seed, "push", "-u", "origin", "main")

            clone_a = tmp_path / "clone_a"
            clone_b = tmp_path / "clone_b"
            subprocess.run(["git", "clone", str(bare_origin), str(clone_a)], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(bare_origin), str(clone_b)], check=True, capture_output=True)
            for clone in (clone_a, clone_b):
                _git(clone, "config", "user.name", "Clone Bot")
                _git(clone, "config", "user.email", "bot@example.com")

            excludes = ("*.lock", "docs/*")

            # 1. Initial gate on clone_a -> no previous run -> trigger.
            g1 = ws_mod.evaluate_periodic_gate(
                clone_a,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g1["should_run"], True)
            self.assertEqual(g1["reason"], "no_previous_run")

            # 2. clone_a records no_findings at sha_1 and pushes to origin.
            ws_mod.write_workflow_state(
                clone_a,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_1,
                    outcome="no_findings",
                    summary="0 clusters",
                ),
                remote="origin",
                sync=True,
            )

            # 3. Fresh checkout clone_b sees state and skips at sha_1.
            g2 = ws_mod.evaluate_periodic_gate(
                clone_b,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g2["should_run"], False)
            self.assertEqual(g2["reason"], "head_unchanged_since_no_findings")

            # 4. Docs-only change pushed from clone_a, pulled on clone_b -> still skips!
            (clone_a / "docs" / "notes.md").write_text("# Updated notes\n", encoding="utf-8")
            _git(clone_a, "add", "docs/notes.md")
            _git(clone_a, "commit", "-m", "Update docs only")
            _git(clone_a, "push", "origin", "main")
            _git(clone_b, "pull", "--ff-only", "origin", "main")

            g3 = ws_mod.evaluate_periodic_gate(
                clone_b,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g3["should_run"], False)
            self.assertEqual(g3["reason"], "no_code_changes_in_scope_since_no_findings")
            self.assertEqual(g3["excluded_changed_files"], ["docs/notes.md"])
            self.assertEqual(g3["changed_code_files"], [])

            # 5. Also verify scoped gating: frontend change skips backend scope, triggers default scope.
            (clone_a / "src" / "frontend" / "ui.ts").write_text("export const UI = 2;\n", encoding="utf-8")
            _git(clone_a, "add", "src/frontend/ui.ts")
            _git(clone_a, "commit", "-m", "Update frontend UI")
            sha_frontend = _git(clone_a, "rev-parse", "HEAD")
            _git(clone_a, "push", "origin", "main")
            _git(clone_b, "pull", "--ff-only", "origin", "main")

            ws_mod.write_workflow_state(
                clone_a,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_1,
                    outcome="no_findings",
                    target_scope=["src/backend"],
                    summary="backend clean",
                ),
                remote="origin",
                sync=True,
            )
            g_scoped_skip = ws_mod.evaluate_periodic_gate(
                clone_b,
                "refs/code-skills/state",
                "auto-refactor",
                target_scope=["src/backend"],
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g_scoped_skip["should_run"], False)
            self.assertEqual(g_scoped_skip["reason"], "no_code_changes_in_scope_since_no_findings")

            # Default scope sees frontend code change -> triggers!
            g4 = ws_mod.evaluate_periodic_gate(
                clone_b,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g4["should_run"], True)
            self.assertEqual(g4["reason"], "code_changes_detected")
            self.assertEqual(g4["changed_code_files"], ["src/frontend/ui.ts"])

            # 6. Findings pushed on sha_frontend -> next run on same sha_frontend triggers!
            ws_mod.write_workflow_state(
                clone_b,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_frontend,
                    outcome="findings_pushed",
                    summary="Proposed R1",
                ),
                remote="origin",
                sync=True,
            )
            g5 = ws_mod.evaluate_periodic_gate(
                clone_a,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g5["should_run"], True)
            self.assertEqual(g5["reason"], "previous_run_pushed_findings")

            # 7. Resetting history after no_findings -> triggers with history_diverged.
            ws_mod.write_workflow_state(
                clone_a,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_frontend,
                    outcome="no_findings",
                    summary="clean at frontend",
                ),
                remote="origin",
                sync=True,
            )
            _git(clone_a, "reset", "--hard", "HEAD~1")
            g_diverged = ws_mod.evaluate_periodic_gate(
                clone_a,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=excludes,
                remote="origin",
                sync=True,
            )
            self.assertIs(g_diverged["should_run"], True)
            self.assertEqual(g_diverged["reason"], "history_diverged")

            # 8. Diverged state ref between clones must fail loudly without silent overwrite.
            _git(clone_b, "fetch", "origin", "+refs/code-skills/state:refs/code-skills/state")
            ws_mod.write_workflow_state(
                clone_a,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_1,
                    outcome="no_findings",
                    summary="clone_a commit",
                ),
                remote="origin",
                sync=True,
            )
            # clone_b writes locally without syncing first -> creates diverged commit.
            ws_mod.write_workflow_state(
                clone_b,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_1,
                    outcome="findings_pushed",
                    summary="clone_b conflict",
                ),
                remote="origin",
                sync=False,
            )
            with self.assertRaises(RuntimeError) as div_ctx:
                ws_mod.fetch_state_ref(clone_b, "refs/code-skills/state", "origin")
            self.assertIn("diverged", str(div_ctx.exception).lower())
            with self.assertRaises(RuntimeError):
                ws_mod.push_state_ref(clone_b, "refs/code-skills/state", "origin")
        finally:
            shutil.rmtree(tmpdir, onerror=_handle_windows_readonly)


class PeriodicWrapperCliTests(unittest.TestCase):
    def _setup_remote_and_clones(
        self, tmp_path: Path, *, periodic_skip: bool = True
    ) -> tuple[Path, Path, Path, Path]:
        bare_origin = tmp_path / "origin.git"
        bare_origin.mkdir()
        _git(bare_origin, "init", "--bare", "-b", "main")

        seed = tmp_path / "seed"
        seed.mkdir()
        _init_repo_with_commit(seed)
        _git(seed, "remote", "add", "origin", str(bare_origin))
        _git(seed, "push", "-u", "origin", "main")

        clone_a = tmp_path / "clone_a"
        clone_b = tmp_path / "clone_b"
        subprocess.run(["git", "clone", str(bare_origin), str(clone_a)], check=True, capture_output=True)
        subprocess.run(["git", "clone", str(bare_origin), str(clone_b)], check=True, capture_output=True)
        for clone in (clone_a, clone_b):
            _git(clone, "config", "user.name", "Periodic Bot")
            _git(clone, "config", "user.email", "periodic@example.com")

        cfg_path = _write_test_config(tmp_path / "config.yaml", periodic_skip=periodic_skip)
        return bare_origin, clone_a, clone_b, cfg_path

    def test_periodic_wrapper_end_to_end_skip_retrigger_and_errors(self) -> None:
        tmpdir = tempfile.mkdtemp()
        try:
            tmp_path = Path(tmpdir)
            _origin, clone_a, clone_b, cfg_path = self._setup_remote_and_clones(tmp_path)

            marker_file = tmp_path / "child_invoked.txt"
            summary_file = tmp_path / "summary.json"
            child_script = tmp_path / "fake_agent.py"
            child_script.write_text(
                "\n".join(
                    [
                        "import json, os, sys",
                        "from pathlib import Path",
                        "Path(sys.argv[1]).write_text('ran', encoding='utf-8')",
                        "assert os.environ['CODE_SKILLS_WORKFLOW'] == 'auto-refactor'",
                        "assert len(os.environ['CODE_SKILLS_HEAD_SHA']) == 40",
                        "assert os.environ['CODE_SKILLS_STATE_REF'] == 'refs/code-skills/state'",
                        "Path(os.environ['CODE_SKILLS_RESULT_FILE']).write_text(",
                        "    json.dumps({'outcome': 'no_findings', 'summary': 'clean run'})",
                        ")",
                    ]
                ),
                encoding="utf-8",
            )

            # 1. First run on clone_a triggers child and writes/pushes state.
            run1 = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_a),
                    "--config",
                    str(cfg_path),
                    "--summary-file",
                    str(summary_file),
                    "--",
                    sys.executable,
                    str(child_script),
                    str(marker_file),
                    "--no-sync",
                    "--force",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run1.returncode, 0, msg=run1.stderr)
            self.assertTrue(marker_file.is_file())
            s1 = json.loads(summary_file.read_text(encoding="utf-8"))
            self.assertEqual(s1["status"], "completed")
            self.assertIs(s1["triggered"], True)
            self.assertEqual(s1["state_update"]["record"]["outcome"], "no_findings")

            # 2. --check-only --exit-code on clone_b exits 2 (skipped).
            marker_file.unlink()
            check_skip = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_b),
                    "--config",
                    str(cfg_path),
                    "--check-only",
                    "--exit-code",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check_skip.returncode, 2, msg=check_skip.stderr)
            self.assertEqual(json.loads(check_skip.stdout)["status"], "skipped")

            # 3. Wrapped run on clone_b skips without invoking child at all!
            run2 = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_b),
                    "--config",
                    str(cfg_path),
                    "--",
                    sys.executable,
                    str(child_script),
                    str(marker_file),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run2.returncode, 0, msg=run2.stderr)
            self.assertFalse(marker_file.is_file())
            self.assertEqual(json.loads(run2.stdout)["status"], "skipped")

            # 4. --force overrides skip and executes child.
            run_forced = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_b),
                    "--config",
                    str(cfg_path),
                    "--force",
                    "--",
                    sys.executable,
                    str(child_script),
                    str(marker_file),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run_forced.returncode, 0, msg=run_forced.stderr)
            self.assertTrue(marker_file.is_file())

            # 5. Code change pushed from clone_a triggers clone_b again (and check-only exits 0).
            marker_file.unlink()
            (clone_a / "src" / "app.py").write_text("def hello():\n    return 2\n", encoding="utf-8")
            _git(clone_a, "add", "src/app.py")
            _git(clone_a, "commit", "-m", "Change code")
            _git(clone_a, "push", "origin", "main")
            _git(clone_b, "pull", "--ff-only", "origin", "main")

            check_trig = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_b),
                    "--config",
                    str(cfg_path),
                    "--check-only",
                    "--exit-code",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check_trig.returncode, 0, msg=check_trig.stderr)
            self.assertEqual(json.loads(check_trig.stdout)["status"], "trigger")

            # 6. Child directly calling workflow_state.py write (--no-sync) is accepted and pushed.
            direct_write_child = tmp_path / "direct_child.py"
            direct_write_child.write_text(
                "\n".join(
                    [
                        "import os, subprocess, sys",
                        "subprocess.run([",
                        "    sys.executable,",
                        "    os.environ['CODE_SKILLS_STATE_SCRIPT'],",
                        "    'write',",
                        "    '--repo-root', os.environ['CODE_SKILLS_REPO_ROOT'],",
                        "    '--config', os.environ['CODE_SKILLS_CONFIG'],",
                        "    '--workflow', 'auto-refactor',",
                        "    '--outcome', 'no_findings',",
                        "    '--head-sha', os.environ['CODE_SKILLS_HEAD_SHA'],",
                        "    '--no-sync',",
                        "], check=True)",
                    ]
                ),
                encoding="utf-8",
            )
            run_direct = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_b),
                    "--config",
                    str(cfg_path),
                    "--",
                    sys.executable,
                    str(direct_write_child),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run_direct.returncode, 0, msg=run_direct.stderr)
            clone_a_check = ws_mod.evaluate_periodic_gate(
                clone_a,
                "refs/code-skills/state",
                "auto-refactor",
                exclude_path_patterns=("*.lock", "docs/*"),
                head_ref="origin/main",
                remote="origin",
                sync=True,
            )
            self.assertIs(clone_a_check["should_run"], False)

            # 7. Child failing with non-zero exit code does NOT record no_findings.
            (clone_a / "src" / "app.py").write_text("def hello():\n    return 3\n", encoding="utf-8")
            _git(clone_a, "add", "src/app.py")
            _git(clone_a, "commit", "-m", "Change code again")
            _git(clone_a, "push", "origin", "main")
            sha_3 = _git(clone_a, "rev-parse", "HEAD")

            fail_run = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_a),
                    "--config",
                    str(cfg_path),
                    "--",
                    sys.executable,
                    "-c",
                    "import sys; sys.exit(7)",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(fail_run.returncode, 7)
            after_fail = ws_mod.read_workflow_state(
                clone_a, "refs/code-skills/state", "auto-refactor", remote="origin", sync=True
            )
            self.assertNotEqual(after_fail["record"]["last_run_head_sha"], sha_3)

            # 8. Child exiting 0 without recording outcome fails loudly.
            noop_child = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_a),
                    "--config",
                    str(cfg_path),
                    "--",
                    sys.executable,
                    "-c",
                    "pass",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(noop_child.returncode, 1)
            self.assertIn("ERROR:", noop_child.stderr)

            # 9. Child writing intra-workflow keys into CODE_SKILLS_RESULT_FILE fails loudly.
            intra_child = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_a),
                    "--config",
                    str(cfg_path),
                    "--",
                    sys.executable,
                    "-c",
                    (
                        "import json, os; from pathlib import Path; "
                        "Path(os.environ['CODE_SKILLS_RESULT_FILE']).write_text("
                        "json.dumps({'outcome': 'no_findings', 'state': 'awaiting_refactor_approval', 'plan_hash': 'abcdef123456'}))"
                    ),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(intra_child.returncode, 1)
            self.assertIn("ERROR:", intra_child.stderr)

            # 10. periodic_skip_if_no_findings_until_code_change: false disables skipping.
            cfg_disabled = _write_test_config(
                tmp_path / "config_disabled.yaml", periodic_skip=False
            )
            ws_mod.write_workflow_state(
                clone_a,
                "refs/code-skills/state",
                ws_mod.build_inter_workflow_record(
                    workflow="auto-refactor",
                    last_run_head_sha=sha_3,
                    outcome="no_findings",
                ),
                remote="origin",
                sync=True,
            )
            check_disabled = subprocess.run(
                [
                    sys.executable,
                    str(WRAPPER_PATH),
                    "--repo-root",
                    str(clone_a),
                    "--config",
                    str(cfg_disabled),
                    "--check-only",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check_disabled.returncode, 0, msg=check_disabled.stderr)
            disabled_json = json.loads(check_disabled.stdout)
            self.assertEqual(disabled_json["status"], "trigger")
            self.assertEqual(disabled_json["gate"]["reason"], "periodic_skip_disabled")
        finally:
            shutil.rmtree(tmpdir, onerror=_handle_windows_readonly)


if __name__ == "__main__":
    unittest.main()
