"""Unit and real-git integration tests for skills/quota-deferral/scripts/quota_deferral.py."""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "skills" / "quota-deferral" / "scripts" / "quota_deferral.py"
CONFIG_PATH = REPO_ROOT / "config.yaml"

SPEC = importlib.util.spec_from_file_location("quota_deferral", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
qd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(qd)

UTC = timezone.utc


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        capture_output=True,
        check=True,
    )
    return res.stdout.strip()


class QuotaDeferralUnitTests(unittest.TestCase):
    def test_load_quota_deferral_config_strict_validation(self) -> None:
        cfg = qd.load_quota_deferral_config(CONFIG_PATH)
        self.assertEqual(cfg["min_remaining_pct"], 15)
        self.assertEqual(cfg["wip_commit_prefix"], "wip(task):")

        with tempfile.TemporaryDirectory() as tmp:
            bad_cfg = Path(tmp) / "bad.yaml"
            bad_cfg.write_text(
                "quota_deferral:\n"
                "  min_remaining_pct: 100\n"
                "  poll_interval_seconds: 60\n"
                "  resume_buffer_seconds: 60\n"
                "  post_resume_work_window_minutes: 120\n"
                "  wip_commit_prefix: \"wip(task):\"\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                qd.load_quota_deferral_config(bad_cfg)

    def test_detect_provider_zero_config(self) -> None:
        self.assertEqual(qd.detect_provider({"ANTIGRAVITY_SESSION_ID": "abc"}), "antigravity")
        self.assertEqual(qd.detect_provider({"CLAUDECODE": "1"}), "claude-code")
        self.assertEqual(qd.detect_provider({"CODEX_SESSION_ID": "xyz"}), "codex")
        self.assertEqual(qd.detect_provider({}), "unknown")

    def test_parse_claude_rate_limits_selects_most_constrained_window(self) -> None:
        now = datetime(2026, 12, 12, 15, 0, 0, tzinfo=UTC)
        payload = {
            "rate_limits": {
                "five_hour": {"used_percentage": 88, "resets_at": int(datetime(2026, 12, 12, 18, 0, 0, tzinfo=UTC).timestamp())},
                "seven_day": {"used_percentage": 40, "resets_at": int(datetime(2026, 12, 18, 0, 0, 0, tzinfo=UTC).timestamp())},
            }
        }
        res = qd.evaluate_quota_probe(
            min_remaining_pct=15,
            resume_buffer_seconds=60,
            provider="claude-code",
            quota_json_raw=json.dumps(payload),
            now_utc=now,
        )
        self.assertEqual(res["status"], "below_threshold")
        self.assertTrue(res["should_defer"])
        self.assertAlmostEqual(res["remaining_pct"], 12.0)
        self.assertEqual(res["window"], "five_hour")
        self.assertEqual(res["resets_at"], "2026-12-12T18:00:00Z")
        self.assertEqual(res["resume_at"], "2026-12-12T18:01:00Z")
        self.assertEqual(res["wait_seconds"], 3 * 3600 + 60)

    def test_threshold_boundary_and_rate_limit_text_parsing(self) -> None:
        now = datetime(2026, 12, 12, 15, 0, 0, tzinfo=UTC)
        at_threshold = qd.evaluate_quota_probe(
            min_remaining_pct=15,
            resume_buffer_seconds=60,
            provider="antigravity",
            quota_json_raw=json.dumps({"remaining_pct": 15.0, "resets_at": "2026-12-12T17:00:00Z"}),
            now_utc=now,
        )
        self.assertEqual(at_threshold["status"], "ok")
        self.assertFalse(at_threshold["should_defer"])

        below = qd.evaluate_quota_probe(
            min_remaining_pct=15,
            resume_buffer_seconds=60,
            provider="antigravity",
            quota_json_raw=json.dumps({"remaining_pct": 14.9, "resets_at": "2026-12-12T17:00:00Z"}),
            now_utc=now,
        )
        self.assertEqual(below["status"], "below_threshold")
        self.assertTrue(below["should_defer"])

        exhausted = qd.evaluate_quota_probe(
            min_remaining_pct=15,
            resume_buffer_seconds=60,
            provider="antigravity",
            rate_limit_text="Individual quota reached. Resets in 2h 15m",
            now_utc=now,
        )
        self.assertEqual(exhausted["status"], "exhausted")
        self.assertTrue(exhausted["should_defer"])
        self.assertEqual(exhausted["resets_at"], "2026-12-12T17:15:00Z")
        self.assertEqual(exhausted["resume_at"], "2026-12-12T17:16:00Z")

        with self.assertRaises(ValueError):
            qd.parse_rate_limit_text("No reset info here", "antigravity", now)

    def test_unavailable_probe_fails_loudly_in_cli(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_PATH),
                "monitor",
                "--config",
                str(CONFIG_PATH),
                "--provider",
                "unknown",
                "--interval",
                "0.05",
                "--max-checks",
                "1",
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        err_payload = json.loads(proc.stderr)
        self.assertEqual(err_payload["event"], "QUOTA_MONITOR_UNAVAILABLE")
        self.assertEqual(err_payload["status"], "unavailable")

    def test_monitor_alerts_when_quota_dips_below_15_percent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_file = Path(tmp) / "quota.json"
            status_file.write_text(
                json.dumps({"remaining_pct": 11.5, "resets_at": "2026-12-12T19:00:00Z"}),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "monitor",
                    "--config",
                    str(CONFIG_PATH),
                    "--provider",
                    "claude-code",
                    "--quota-json-file",
                    str(status_file),
                    "--interval",
                    "0.05",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            alert = json.loads(proc.stdout)
            self.assertEqual(alert["event"], "QUOTA_DEFERRAL_ALERT")
            self.assertTrue(alert["alert_triggered"])
            self.assertEqual(alert["action"], "execute_defer_protocol")
            self.assertAlmostEqual(alert["remaining_pct"], 11.5)

    def test_extend_tasklist_deadline_strict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tl = Path(tmp) / "TASKLIST.md"
            tl.write_text(
                "# Tasks\n"
                "- [ ] [Claimed: Agent-Alpha | Deadline: 2026-12-12T16:00:00Z] Build quota deferral skill\n"
                "- [x] [Completed: Agent-Beta] Already done task\n"
                "- [ ] Unclaimed task\n",
                encoding="utf-8",
            )
            info = qd.extend_tasklist_deadline(
                tl,
                "Build quota deferral skill",
                "2026-12-12T20:00:00Z",
                agent_name="Agent-Alpha",
            )
            self.assertEqual(info["old_deadline"], "2026-12-12T16:00:00Z")
            self.assertEqual(info["new_deadline"], "2026-12-12T20:00:00Z")
            self.assertIn("Deadline: 2026-12-12T20:00:00Z", tl.read_text(encoding="utf-8"))

            # Reject shrinking/same deadline, wrong agent, completed, unclaimed.
            with self.assertRaises(ValueError):
                qd.extend_tasklist_deadline(tl, "Build quota deferral skill", "2026-12-12T20:00:00Z")
            with self.assertRaises(ValueError):
                qd.extend_tasklist_deadline(tl, "Build quota deferral skill", "2026-12-12T22:00:00Z", agent_name="Wrong-Agent")
            with self.assertRaises(ValueError):
                qd.extend_tasklist_deadline(tl, "Already done task", "2026-12-12T22:00:00Z")
            with self.assertRaises(ValueError):
                qd.extend_tasklist_deadline(tl, "Unclaimed task", "2026-12-12T22:00:00Z")


class QuotaDeferralGitIntegrationTests(unittest.TestCase):
    def test_defer_extends_deadline_auto_squashes_local_wip_and_completes_cleanly(self) -> None:
        cfg = qd.load_quota_deferral_config(CONFIG_PATH)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare_remote = root / "remote.git"
            work = root / "work"
            bare_remote.mkdir()
            work.mkdir()

            _git(bare_remote, "init", "--bare")
            _git(work, "init", "-b", "next-release")
            _git(work, "config", "user.name", "Test Agent")
            _git(work, "config", "user.email", "agent@example.com")
            _git(work, "remote", "add", "origin", str(bare_remote))

            # Initial Commit 1: claim task on next-release and push.
            tasklist = work / "TASKLIST.md"
            tasklist.write_text(
                "# Tasks\n"
                "- [ ] [Claimed: Agent-01 | Deadline: 2026-12-12T16:00:00Z] Implement feature X\n",
                encoding="utf-8",
            )
            _git(work, "add", "TASKLIST.md")
            _git(work, "commit", "-m", "chore(task): claim 'Implement feature X' by Agent-01 [deadline: 2026-12-12T16:00:00Z]")
            _git(work, "push", "-u", "origin", "next-release")

            # Partial work before first quota <15% alert.
            (work / "feature_a.py").write_text("VALUE = 1\n", encoding="utf-8")

            first_defer = qd.execute_defer_protocol(
                repo_root=work,
                config=cfg,
                resume_at_iso="2026-12-12T18:01:00Z",
                remaining_work="Finish feature_b.py and unit tests",
                remote="origin",
                provider="antigravity",
                tasklist_rel="TASKLIST.md",
                task_match="Implement feature X",
                agent_name="Agent-01",
                now_utc=datetime(2026, 12, 12, 15, 0, 0, tzinfo=UTC),
            )
            self.assertFalse(first_defer["squashed_prior_wip"])
            self.assertEqual(first_defer["extended_deadline"], "2026-12-12T20:01:00Z")
            self.assertIsNotNone(first_defer["wip_commit_sha"])
            self.assertEqual(first_defer["harness_schedule"]["antigravity_tool"], "schedule")

            # Verify remote got deadline extension ONLY, never the local WIP commit.
            remote_subjects = _git(bare_remote, "log", "next-release", "--format=%s").splitlines()
            self.assertTrue(remote_subjects[0].startswith("chore(task): extend deadline"))
            self.assertFalse(any(s.startswith("wip(task):") for s in remote_subjects))

            # Verify resume-check sees exactly 1 unpushed local WIP commit.
            rc = qd.resume_check(work, cfg, remote="origin")
            self.assertTrue(rc["has_local_wip_commit"])
            self.assertTrue(rc["working_tree_clean"])
            self.assertIn("feature_a.py", rc["wip_changed_files"])

            # Agent resumes, writes more work, and hits <15% quota a SECOND time -> must auto-squash prior WIP!
            (work / "feature_b.py").write_text("VALUE = 2\n", encoding="utf-8")
            second_defer = qd.execute_defer_protocol(
                repo_root=work,
                config=cfg,
                resume_at_iso="2026-12-12T22:01:00Z",
                remaining_work="Run final tests and Commit 2",
                remote="origin",
                provider="antigravity",
                tasklist_rel="TASKLIST.md",
                task_match="Implement feature X",
                agent_name="Agent-01",
                now_utc=datetime(2026, 12, 12, 19, 0, 0, tzinfo=UTC),
            )
            self.assertTrue(second_defer["squashed_prior_wip"])
            self.assertEqual(second_defer["extended_deadline"], "2026-12-13T00:01:00Z")

            # Still exactly ONE unpushed WIP commit locally, containing both feature_a.py and feature_b.py.
            unpushed = qd.get_unpushed_commits(work, "origin", "next-release")
            self.assertEqual(len(unpushed), 1)
            self.assertTrue(unpushed[0][1].startswith("wip(task):"))
            rc2 = qd.resume_check(work, cfg, remote="origin")
            self.assertEqual(sorted(rc2["wip_changed_files"]), ["feature_a.py", "feature_b.py"])

            # Pre-completion squash-wip -> single clean Commit 2 pushed to remote.
            sq = qd.squash_wip_for_completion(work, cfg, remote="origin")
            self.assertEqual(sq["status"], "wip_squashed_staged")
            tasklist.write_text(
                "# Tasks\n"
                "- [x] [Completed: Agent-01] Implement feature X\n",
                encoding="utf-8",
            )
            _git(work, "add", "TASKLIST.md")
            _git(work, "commit", "-m", "feat: implement feature X")
            _git(work, "push", "origin", "next-release")

            final_remote_subjects = _git(bare_remote, "log", "next-release", "--format=%s").splitlines()
            self.assertEqual(final_remote_subjects[0], "feat: implement feature X")
            self.assertFalse(any(s.startswith("wip(task):") for s in final_remote_subjects))


if __name__ == "__main__":
    unittest.main()
