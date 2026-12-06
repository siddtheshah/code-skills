"""Unit and real-git integration tests for skills/co-change-mining/scripts/mine_co_changes.py."""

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
HELPER_PATH = (
    REPO_ROOT / "skills" / "co-change-mining" / "scripts" / "mine_co_changes.py"
)

_SPEC = importlib.util.spec_from_file_location("mine_co_changes", HELPER_PATH)
assert _SPEC is not None and _SPEC.loader is not None
mine_co_changes_mod = importlib.util.module_from_spec(_SPEC)
sys.modules["mine_co_changes"] = mine_co_changes_mod
_SPEC.loader.exec_module(mine_co_changes_mod)

CoChangeConfig = mine_co_changes_mod.CoChangeConfig
NumstatEntry = mine_co_changes_mod.NumstatEntry
RawCommit = mine_co_changes_mod.RawCommit
load_auto_refactor_config = mine_co_changes_mod.load_auto_refactor_config
mine_co_changes = mine_co_changes_mod.mine_co_changes
mine_co_changes_from_commits = mine_co_changes_mod.mine_co_changes_from_commits
parse_git_numstat_z = mine_co_changes_mod.parse_git_numstat_z


def _handle_windows_readonly(func, path: str, _exc: BaseException) -> None:
    """Clear read-only bits on Windows .git pack/index objects during test cleanup."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


class CoChangeMiningUnitTests(unittest.TestCase):
    def test_parse_git_numstat_z_normal_rename_binary_and_empty(self) -> None:
        raw = (
            "\x1e" + ("a" * 40) + "\x1fRefactor auth and config\x00\n"
            "10\t2\tsrc/auth.py\x00"
            "4\t0\t\x00src/old_cfg.py\x00src/cfg.py\x00"
            "-\t-\tassets/logo.png\x00"
            "\x1e" + ("b" * 40) + "\x1fEmpty marker commit\x00\n"
        )
        commits = parse_git_numstat_z(raw)
        self.assertEqual(len(commits), 2)
        self.assertEqual(commits[0].commit_sha, "a" * 40)
        self.assertEqual(commits[0].subject, "Refactor auth and config")
        self.assertEqual(
            commits[0].entries,
            (
                NumstatEntry(path="src/auth.py", old_path=None, is_binary=False),
                NumstatEntry(path="src/cfg.py", old_path="src/old_cfg.py", is_binary=False),
                NumstatEntry(path="assets/logo.png", old_path=None, is_binary=True),
            ),
        )
        self.assertEqual(commits[1].commit_sha, "b" * 40)
        self.assertEqual(commits[1].entries, ())

        for bad_raw in (
            "missing-leading-separator",
            "\x1e" + ("a" * 40) + "\x1fNoNul",
            "\x1e" + ("a" * 40) + "NoUnitSep\x00",
            "\x1e" + ("a" * 40) + "\x1fBadNumstat\x00\n10\t2\t\x00only_old\x00",
            "\x1e" + ("a" * 40) + "\x1fMissingTrailingNul\x00\n1\t1\tsrc/a.py",
        ):
            with self.assertRaises(ValueError):
                parse_git_numstat_z(bad_raw)

    def test_load_auto_refactor_config_strict_validation(self) -> None:
        cfg = load_auto_refactor_config(REPO_ROOT / "config.yaml")
        self.assertEqual(cfg.history_commit_limit, 200)
        self.assertEqual(cfg.min_co_change_commits, 3)
        self.assertEqual(cfg.min_co_change_confidence_pct, 40)
        self.assertEqual(cfg.max_files_per_commit, 25)
        self.assertIn("*.lock", cfg.exclude_path_patterns)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            missing_path = tmp_path / "missing.yaml"
            with self.assertRaises(ValueError):
                load_auto_refactor_config(missing_path)

            invalid_configs = [
                "plugin_version: 1\n",
                "auto_refactor:\n  history_commit_limit: true\n",
                (
                    "auto_refactor:\n"
                    "  history_commit_limit: 0\n"
                    "  min_co_change_commits: 3\n"
                    "  min_co_change_confidence_pct: 40\n"
                    "  max_files_per_commit: 25\n"
                    "  exclude_path_patterns:\n    - '*.lock'\n"
                ),
                (
                    "auto_refactor:\n"
                    "  history_commit_limit: 50\n"
                    "  min_co_change_commits: 3\n"
                    "  min_co_change_confidence_pct: 101\n"
                    "  max_files_per_commit: 25\n"
                    "  exclude_path_patterns:\n    - '*.lock'\n"
                ),
                (
                    "auto_refactor:\n"
                    "  history_commit_limit: 50\n"
                    "  min_co_change_commits: 3\n"
                    "  min_co_change_confidence_pct: 40\n"
                    "  max_files_per_commit: 25\n"
                    "  exclude_path_patterns: []\n"
                ),
            ]
            for idx, content in enumerate(invalid_configs):
                bad_cfg = tmp_path / f"bad_{idx}.yaml"
                bad_cfg.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_auto_refactor_config(bad_cfg)

    def test_mining_rename_continuity_noise_filtering_and_metrics(self) -> None:
        config = CoChangeConfig(
            history_commit_limit=50,
            min_co_change_commits=3,
            min_co_change_confidence_pct=50,
            max_files_per_commit=3,
            exclude_path_patterns=("*.lock", "docs/*"),
        )
        head_files = frozenset(
            {
                "src/auth.py",
                "src/config.py",
                "src/server.py",
                "src/solo.py",
                "package-lock.json",
                "docs/guide.md",
            }
        )
        # Commits ordered newest -> oldest.
        commits = [
            RawCommit(
                "1" * 40,
                "Bulk reformat",
                (
                    NumstatEntry("src/auth.py", None, False),
                    NumstatEntry("src/config.py", None, False),
                    NumstatEntry("src/server.py", None, False),
                    NumstatEntry("src/solo.py", None, False),
                ),
            ),
            RawCommit(
                "2" * 40,
                "Rename old_config and update auth",
                (
                    NumstatEntry("src/auth.py", None, False),
                    NumstatEntry("src/config.py", "src/old_config.py", False),
                    NumstatEntry("poetry.lock", None, False),
                    NumstatEntry("docs/guide.md", None, False),
                ),
            ),
            RawCommit(
                "3" * 40,
                "Update auth and old_config plus deleted legacy",
                (
                    NumstatEntry("src/auth.py", None, False),
                    NumstatEntry("src/old_config.py", None, False),
                    NumstatEntry("src/deleted.py", None, False),
                    NumstatEntry("assets/img.bin", None, True),
                ),
            ),
            RawCommit(
                "4" * 40,
                "Auth, old_config, and server startup validation",
                (
                    NumstatEntry("src/auth.py", None, False),
                    NumstatEntry("src/old_config.py", None, False),
                    NumstatEntry("src/server.py", None, False),
                ),
            ),
            RawCommit(
                "5" * 40,
                "Auth standalone tweak",
                (NumstatEntry("src/auth.py", None, False),),
            ),
            RawCommit(
                "6" * 40,
                "Docs only commit",
                (NumstatEntry("docs/guide.md", None, False),),
            ),
        ]

        result = mine_co_changes_from_commits(commits, head_files, config)
        metrics = result["co_change_metrics"]
        clusters = result["co_change_clusters"]
        excluded = result["excluded_noise_commits"]

        self.assertEqual(metrics["commits_inspected"], 6)
        self.assertEqual(metrics["commits_retained"], 4)
        self.assertEqual(metrics["commits_excluded"], 2)
        self.assertEqual(
            [(e["commit_sha"], e["reason"]) for e in excluded],
            [
                ("1" * 40, "exceeds_max_files_per_commit"),
                ("6" * 40, "no_eligible_head_source_files"),
            ],
        )

        self.assertEqual(len(clusters), 1)
        c1 = clusters[0]
        self.assertEqual(c1["cluster_id"], "C1")
        self.assertEqual(c1["cluster_files"], ["src/auth.py", "src/config.py"])
        edge = c1["pairwise_metrics"][0]
        # auth.py touched in commits 2,3,4,5 (4); config.py touched in 2,3,4 (3); co=3
        self.assertEqual(edge["co_change_count"], 3)
        self.assertEqual(edge["commits_a"], 4)
        self.assertEqual(edge["commits_b"], 3)
        self.assertEqual(edge["confidence_a_to_b_pct"], 75)
        self.assertEqual(edge["confidence_b_to_a_pct"], 100)
        self.assertEqual(edge["max_confidence_pct"], 100)
        self.assertEqual(edge["jaccard_pct"], 75)
        self.assertEqual(len(c1["co_change_commits"]), 3)

    def test_zero_qualifying_pairs_and_insufficient_history(self) -> None:
        config = CoChangeConfig(
            history_commit_limit=50,
            min_co_change_commits=3,
            min_co_change_confidence_pct=40,
            max_files_per_commit=25,
            exclude_path_patterns=("*.lock",),
        )
        head_files = frozenset({"a.py", "b.py"})

        with self.assertRaises(ValueError):
            mine_co_changes_from_commits(
                [RawCommit("a" * 40, "one", (NumstatEntry("a.py", None, False),))],
                head_files,
                config,
            )

        commits = [
            RawCommit(
                "1" * 40,
                "first",
                (NumstatEntry("a.py", None, False), NumstatEntry("b.py", None, False)),
            ),
            RawCommit("2" * 40, "second", (NumstatEntry("a.py", None, False),)),
            RawCommit("3" * 40, "third", (NumstatEntry("b.py", None, False),)),
        ]
        result = mine_co_changes_from_commits(commits, head_files, config)
        self.assertEqual(result["co_change_clusters"], [])
        self.assertEqual(result["co_change_metrics"]["qualified_pairs_count"], 0)
        self.assertEqual(len(result["co_change_metrics"]["top_sub_threshold_pairs"]), 1)


class CoChangeMiningGitIntegrationTests(unittest.TestCase):
    def _git(self, repo: Path, *args: str) -> str:
        completed = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return completed.stdout

    def _commit(self, repo: Path, message: str) -> None:
        self._git(repo, "add", "-A")
        self._git(
            repo,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-m",
            message,
        )

    def test_end_to_end_real_git_repo_and_cli(self) -> None:
        tmpdir = Path(tempfile.mkdtemp(prefix="co_change_test_"))
        self.addCleanup(shutil.rmtree, tmpdir, onexc=_handle_windows_readonly)

        repo = tmpdir / "repo"
        repo.mkdir()
        self._git(repo, "init")
        self._git(repo, "config", "core.autocrlf", "false")

        (repo / "src").mkdir()
        (repo / "docs").mkdir()
        (repo / "other").mkdir()

        base_cfg = "\n".join(
            [
                "HOST = 'localhost'",
                "PORT = 8080",
                "TIMEOUT = 30",
                "RETRIES = 3",
                "LOG_LEVEL = 'INFO'",
                "KEY = {val}",
                "",
            ]
        )

        # Commit 1: coupled files old_cfg.py + handler.py + deleted.py + lockfile
        (repo / "src" / "old_cfg.py").write_text(base_cfg.format(val=1), encoding="utf-8")
        (repo / "src" / "handler.py").write_text("import old_cfg\n", encoding="utf-8")
        (repo / "src" / "deleted.py").write_text("temp = 1\n", encoding="utf-8")
        (repo / "poetry.lock").write_text("v1\n", encoding="utf-8")
        (repo / "other" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (repo / "other" / "b.py").write_text("y = 1\n", encoding="utf-8")
        self._commit(repo, "Initial setup")

        # Commit 2: co-change old_cfg.py + handler.py + docs
        (repo / "src" / "old_cfg.py").write_text(base_cfg.format(val=2), encoding="utf-8")
        (repo / "src" / "handler.py").write_text("v = 2\n", encoding="utf-8")
        (repo / "docs" / "notes.md").write_text("doc\n", encoding="utf-8")
        self._commit(repo, "Update key 2")

        # Commit 3: git mv old_cfg.py -> cfg.py and co-change handler.py; remove deleted.py
        self._git(repo, "mv", "src/old_cfg.py", "src/cfg.py")
        self._git(repo, "rm", "src/deleted.py")
        (repo / "src" / "cfg.py").write_text(base_cfg.format(val=3), encoding="utf-8")
        (repo / "src" / "handler.py").write_text("v = 3\n", encoding="utf-8")
        self._commit(repo, "Rename config and update handler")

        # Commit 4: bulk commit touching 6 files (> max_files_per_commit=4)
        for idx in range(6):
            (repo / "other" / f"bulk_{idx}.py").write_text(f"{idx}\n", encoding="utf-8")
        self._commit(repo, "Bulk generated files")

        cfg_path = tmpdir / "config.yaml"
        cfg_path.write_text(
            "auto_refactor:\n"
            "  history_commit_limit: 50\n"
            "  min_co_change_commits: 3\n"
            "  min_co_change_confidence_pct: 50\n"
            "  max_files_per_commit: 4\n"
            "  exclude_path_patterns:\n"
            '    - "*.lock"\n'
            '    - "docs/*"\n',
            encoding="utf-8",
        )

        result = mine_co_changes(repo, cfg_path, target_scope="src")
        clusters = result["co_change_clusters"]
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["cluster_files"], ["src/cfg.py", "src/handler.py"])
        self.assertEqual(clusters[0]["pairwise_metrics"][0]["co_change_count"], 3)

        # CLI JSON output verification
        cli_json = subprocess.run(
            [
                sys.executable,
                str(HELPER_PATH),
                "--repo-root",
                str(repo),
                "--config",
                str(cfg_path),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        parsed_json = json.loads(cli_json.stdout)
        self.assertEqual(parsed_json["co_change_clusters"][0]["cluster_id"], "C1")
        self.assertEqual(
            parsed_json["co_change_clusters"][0]["cluster_files"],
            ["src/cfg.py", "src/handler.py"],
        )
        self.assertEqual(parsed_json["co_change_metrics"]["commits_excluded"], 1)

        # CLI Markdown output verification
        cli_md = subprocess.run(
            [
                sys.executable,
                str(HELPER_PATH),
                "--repo-root",
                str(repo),
                "--config",
                str(cfg_path),
                "--format",
                "markdown",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        self.assertIn("# Co-Change Mining Report", cli_md.stdout)
        self.assertIn("`src/cfg.py`", cli_md.stdout)

        # CLI fails loudly on non-git directory
        non_git = tmpdir / "not_a_repo"
        non_git.mkdir()
        bad_run = subprocess.run(
            [
                sys.executable,
                str(HELPER_PATH),
                "--repo-root",
                str(non_git),
                "--config",
                str(cfg_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertNotEqual(bad_run.returncode, 0)


if __name__ == "__main__":
    unittest.main()
