"""Validation unit tests for the code-skills two-layer file-based plugin."""

from pathlib import Path, PurePosixPath
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent

VALID_STATES = frozenset(
    {
        "uninitialized",
        "awaiting_evidence",
        "awaiting_intent_approval",
        "in_progress_quality_review",
        "review_complete",
    }
)

VALID_EVIDENCE_TYPES = frozenset(
    {
        "none",
        "automated_tests",
        "screenshots_or_artifacts",
        "tests_and_screenshots",
    }
)

VALID_EVIDENCE_STATUSES = frozenset(
    {
        "not_required",
        "present",
        "missing",
    }
)

VALID_CLASSIFICATIONS = frozenset(
    {
        "Upstream",
        "Downstream",
        "Upstream/Downstream",
    }
)

VALID_EXEMPTION_CATEGORIES = frozenset(
    {
        "none",
        "no_structured_data_behavior_change",
        "quality_latency_cost_optimization",
    }
)

VALID_CLAIM_VERDICTS = frozenset(
    {
        "Verified",
        "Unverified",
        "Refuted",
    }
)

AUTO_REFACTOR_STATES = frozenset(
    {
        "uninitialized",
        "awaiting_refactor_approval",
        "in_progress_refactor",
        "refactor_complete",
    }
)

VALIDATION_STAGE_PRIORITY = ("static", "startup", "runtime")

VALID_FAILURE_SOURCES = frozenset(
    {
        "genuine_user_error",
        "internal_invariant_violation",
        "legitimate_operational_condition",
    }
)

VALID_CONSOLIDATION_VERDICTS = frozenset(
    {
        "Consolidate",
        "Group",
        "Shift-Left & Delete",
        "Defer",
    }
)

AUTO_REFACTOR_STATE_MARKER_RE = re.compile(
    r"<!--\s*code-skills:v1\s+"
    r"workflow=auto-refactor\s+"
    r"state=(?P<state>[a-z_]+)\s+"
    r"head_sha=(?P<head_sha>[0-9a-f]{40})\s+"
    r"plan_hash=(?P<plan_hash>[0-9a-f]{12})\s+"
    r"updated_at=(?P<updated_at>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\s*-->"
)

STATE_MARKER_RE = re.compile(
    r"<!--\s*code-skills:v1\s+"
    r"workflow=(?P<workflow>[a-z0-9-]+)\s+"
    r"state=(?P<state>[a-z_]+)\s+"
    r"head_sha=(?P<head_sha>[0-9a-f]{40})\s+"
    r"intent_hash=(?P<intent_hash>[0-9a-f]{12})\s+"
    r"updated_at=(?P<updated_at>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\s*-->"
)


def parse_state_marker(text: str) -> dict[str, str]:
    """Strictly parse a single code-skills:v1 hidden HTML state marker."""
    if "code-skills:v1" not in text:
        raise ValueError("Missing code-skills:v1 state marker")
    match = STATE_MARKER_RE.search(text)
    if match is None:
        raise ValueError(f"Malformed code-skills:v1 state marker: {text!r}")
    data = match.groupdict()
    if data["state"] not in VALID_STATES:
        raise ValueError(f"Invalid workflow state: {data['state']!r}")
    return data


def validate_classification(label: str) -> str:
    """Strictly validate an impact-fact classification label."""
    if label not in VALID_CLASSIFICATIONS:
        raise ValueError(
            f"Invalid classification {label!r}; expected one of {sorted(VALID_CLASSIFICATIONS)}"
        )
    return label


ANCHOR_LOCATION_RE = re.compile(r"^(?P<path>.+):(?P<line>[1-9]\d*)$")


def validate_finding_anchor(assigned_file: str, anchor_location: str) -> tuple[str, int]:
    """Strictly validate that a finding anchor points to a positive line in assigned_file."""
    if not assigned_file or not anchor_location:
        raise ValueError("assigned_file and anchor_location must be non-empty")
    match = ANCHOR_LOCATION_RE.fullmatch(anchor_location.strip())
    if match is None:
        raise ValueError(
            f"Malformed anchor_location {anchor_location!r}; expected '<path>:<positive_line>'"
        )
    normalized_assigned = PurePosixPath(assigned_file.replace("\\", "/")).as_posix()
    normalized_anchor_path = PurePosixPath(match.group("path").replace("\\", "/")).as_posix()
    if normalized_anchor_path != normalized_assigned:
        raise ValueError(
            f"Finding anchor {normalized_anchor_path!r} does not match assigned_file {normalized_assigned!r}"
        )
    return normalized_anchor_path, int(match.group("line"))


def validate_exemption_category(category: str) -> str:
    """Strictly validate an exemption_category label."""
    if category not in VALID_EXEMPTION_CATEGORIES:
        raise ValueError(
            f"Invalid exemption_category {category!r}; expected one of {sorted(VALID_EXEMPTION_CATEGORIES)}"
        )
    return category


def validate_claim_verdict(verdict: str) -> str:
    """Strictly validate a claim-audit verdict label."""
    if verdict not in VALID_CLAIM_VERDICTS:
        raise ValueError(
            f"Invalid claim verdict {verdict!r}; expected one of {sorted(VALID_CLAIM_VERDICTS)}"
        )
    return verdict


def determine_evidence_gate_blocked(
    is_flag_config_default_only: bool,
    expected_evidence_type: str,
    evidence_status: str,
) -> bool:
    """Return True when PR is blocked at awaiting_evidence and cannot advance to intent approval."""
    if not isinstance(is_flag_config_default_only, bool):
        raise ValueError("is_flag_config_default_only must be a bool")
    if expected_evidence_type not in VALID_EVIDENCE_TYPES:
        raise ValueError(
            f"Invalid expected_evidence_type {expected_evidence_type!r}; expected one of {sorted(VALID_EVIDENCE_TYPES)}"
        )
    if evidence_status not in VALID_EVIDENCE_STATUSES:
        raise ValueError(
            f"Invalid evidence_status {evidence_status!r}; expected one of {sorted(VALID_EVIDENCE_STATUSES)}"
        )
    if is_flag_config_default_only:
        if expected_evidence_type != "none" or evidence_status != "not_required":
            raise ValueError(
                "Flag/config/default-only changes must have expected_evidence_type='none' and evidence_status='not_required'"
            )
        return False
    if expected_evidence_type == "none":
        raise ValueError("Non-exempt changes must declare a concrete expected_evidence_type")
    if evidence_status == "not_required":
        raise ValueError("Non-exempt changes cannot have evidence_status='not_required'")
    return evidence_status == "missing"


def determine_human_gate_required(
    intent_clarity: str,
    justification_status: str,
    exemption_category: str,
    has_external_dependency_behavior_change: bool,
) -> bool:
    """Determine whether Phase 1 must pause at awaiting_intent_approval."""
    if intent_clarity not in ("clear", "unclear"):
        raise ValueError(f"Invalid intent_clarity: {intent_clarity!r}")
    if justification_status not in ("found", "missing"):
        raise ValueError(f"Invalid justification_status: {justification_status!r}")
    validate_exemption_category(exemption_category)
    if not isinstance(has_external_dependency_behavior_change, bool):
        raise ValueError(
            "has_external_dependency_behavior_change must be a bool"
        )
    if (
        intent_clarity == "clear"
        and justification_status == "found"
        and has_external_dependency_behavior_change is False
        and exemption_category != "none"
    ):
        return False
    return True


def parse_auto_refactor_state_marker(text: str) -> dict[str, str]:
    """Strictly parse a single code-skills:v1 auto-refactor state marker."""
    if "code-skills:v1" not in text:
        raise ValueError("Missing code-skills:v1 state marker")
    match = AUTO_REFACTOR_STATE_MARKER_RE.search(text)
    if match is None:
        raise ValueError(f"Malformed auto-refactor state marker: {text!r}")
    data = match.groupdict()
    if data["state"] not in AUTO_REFACTOR_STATES:
        raise ValueError(f"Invalid auto-refactor state: {data['state']!r}")
    return data


def validate_delegation_shift(
    current_stage: str,
    target_stage: str,
    failure_source: str,
) -> bool:
    """Validate static -> startup -> runtime priority and fail-fast error eligibility."""
    if current_stage not in VALIDATION_STAGE_PRIORITY:
        raise ValueError(f"Invalid current_stage: {current_stage!r}")
    if target_stage not in VALIDATION_STAGE_PRIORITY:
        raise ValueError(f"Invalid target_stage: {target_stage!r}")
    if failure_source not in VALID_FAILURE_SOURCES:
        raise ValueError(f"Invalid failure_source: {failure_source!r}")

    if VALIDATION_STAGE_PRIORITY.index(target_stage) > VALIDATION_STAGE_PRIORITY.index(
        current_stage
    ):
        raise ValueError(
            f"Validation cannot shift right to lower priority: {current_stage!r} -> {target_stage!r}"
        )
    if failure_source == "legitimate_operational_condition" and target_stage != "runtime":
        raise ValueError(
            "legitimate_operational_condition must remain at 'runtime'"
        )
    return failure_source in (
        "genuine_user_error",
        "internal_invariant_violation",
    )


def validate_consolidation_verdict(verdict: str) -> str:
    """Strictly validate a consolidation-assessment verdict label."""
    if verdict not in VALID_CONSOLIDATION_VERDICTS:
        raise ValueError(
            f"Invalid consolidation verdict {verdict!r}; expected one of {sorted(VALID_CONSOLIDATION_VERDICTS)}"
        )
    return verdict


def evaluate_co_change_pair(
    co_change_count: int,
    commits_a: int,
    commits_b: int,
    min_co_change_commits: int,
    min_confidence_pct: int,
) -> bool:
    """Validate co-change counts strictly and return whether the pair qualifies."""
    if min_co_change_commits <= 0:
        raise ValueError("min_co_change_commits must be positive")
    if not (0 < min_confidence_pct <= 100):
        raise ValueError("min_confidence_pct must be in (0, 100]")
    if co_change_count < 0 or commits_a <= 0 or commits_b <= 0:
        raise ValueError("Commit counts must be positive (co_change_count >= 0)")
    if co_change_count > min(commits_a, commits_b):
        raise ValueError(
            f"co_change_count ({co_change_count}) cannot exceed min(commits_a, commits_b) ({min(commits_a, commits_b)})"
        )
    max_confidence_pct = max(
        round((co_change_count / commits_a) * 100),
        round((co_change_count / commits_b) * 100),
    )
    return (
        co_change_count >= min_co_change_commits
        and max_confidence_pct >= min_confidence_pct
    )


def parse_simple_yaml_mapping(lines: list[str]) -> dict[str, object]:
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
            # Peek next non-empty, non-comment line to decide list vs nested mapping.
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


def parse_frontmatter(md_path: Path) -> tuple[dict[str, object], str]:
    """Extract and strictly parse YAML frontmatter from a Markdown file."""
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{md_path} is missing opening '---' frontmatter delimiter")
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError(f"{md_path} is missing closing '---' frontmatter delimiter")
    metadata = parse_simple_yaml_mapping(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :])
    return metadata, body


def strip_fenced_code_blocks(markdown_text: str) -> str:
    """Remove fenced code blocks before scanning markdown links."""
    cleaned_lines: list[str] = []
    in_fence = False
    for line in markdown_text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


class PluginFoundationTests(unittest.TestCase):
    def test_required_root_files_exist_and_reference_entrypoint(self) -> None:
        required_files = [
            "ENTRYPOINT.md",
            "AGENTS.md",
            "CLAUDE.md",
            "README.md",
            "config.yaml",
            ".gitignore",
            "workflows/REGISTRY.md",
            "skills/REGISTRY.md",
        ]
        for rel_path in required_files:
            path = REPO_ROOT / rel_path
            self.assertTrue(path.is_file(), f"Missing required file: {rel_path}")
            self.assertGreater(len(path.read_text(encoding="utf-8").strip()), 0)

        entrypoint_text = (REPO_ROOT / "ENTRYPOINT.md").read_text(encoding="utf-8")
        for expected_ref in ("config.yaml", "workflows/REGISTRY.md", "skills/REGISTRY.md"):
            self.assertIn(expected_ref, entrypoint_text)

        for shim in ("AGENTS.md", "CLAUDE.md"):
            shim_text = (REPO_ROOT / shim).read_text(encoding="utf-8")
            self.assertIn("ENTRYPOINT.md", shim_text)

    def test_config_yaml_schema(self) -> None:
        config_lines = (REPO_ROOT / "config.yaml").read_text(encoding="utf-8").splitlines()
        config = parse_simple_yaml_mapping(config_lines)

        for key in (
            "plugin_version",
            "default_workflow",
            "context",
            "github",
            "workflow_state",
            "code_review",
            "auto_refactor",
            "quota_deferral",
            "task_execution",
        ):
            self.assertIn(key, config, f"Missing top-level config key: {key}")

        default_wf = config["default_workflow"]
        self.assertIsInstance(default_wf, str)
        self.assertTrue((REPO_ROOT / "workflows" / str(default_wf) / "WORKFLOW.md").is_file())

        context_cfg = config["context"]
        self.assertIsInstance(context_cfg, dict)
        self.assertIn("adr_paths", context_cfg)
        self.assertTrue(len(context_cfg["adr_paths"]) > 0)

        github_cfg = config["github"]
        self.assertIsInstance(github_cfg, dict)
        self.assertEqual(github_cfg["state_marker_prefix"], "code-skills:v1")
        self.assertTrue(len(github_cfg["approval_commands"]) > 0)

        state_cfg = config["workflow_state"]
        self.assertIsInstance(state_cfg, dict)
        self.assertEqual(state_cfg["git_ref"], "refs/code-skills/state")
        self.assertIsInstance(state_cfg["remote"], str)
        self.assertTrue(len(state_cfg["remote"]) > 0)
        self.assertIs(state_cfg["sync_with_remote"], True)

        review_cfg = config["code_review"]
        self.assertIsInstance(review_cfg, dict)
        self.assertIs(review_cfg["gate_on_intent_by_default"], True)
        self.assertIs(review_cfg["exempt_no_structured_data_behavior_change"], True)
        self.assertIs(review_cfg["exempt_quality_latency_cost_optimization"], True)
        self.assertIs(review_cfg["require_human_gate_on_external_dependency_changes"], True)
        self.assertIs(review_cfg["require_claim_audit_on_exempt_prs"], True)
        self.assertIs(review_cfg["experimentation_is_valid_justification"], True)
        self.assertIs(review_cfg["require_verification_evidence"], True)
        self.assertIs(review_cfg["exempt_evidence_for_flag_config_default_changes"], True)
        max_collectors = review_cfg.get("max_concurrent_fact_collectors")
        self.assertIsInstance(max_collectors, int)
        self.assertGreater(max_collectors, 0)
        self.assertEqual(
            review_cfg["subagent_tiers"],
            {
                "coordinator": "strong",
                "fact_collector": "weak",
                "competitive_reviewer": "strong",
            },
        )

        refactor_cfg = config["auto_refactor"]
        self.assertIsInstance(refactor_cfg, dict)
        for pos_int_key in (
            "history_commit_limit",
            "min_co_change_commits",
            "max_files_per_commit",
            "max_concurrent_cluster_analyzers",
        ):
            val = refactor_cfg.get(pos_int_key)
            self.assertIsInstance(val, int)
            self.assertGreater(val, 0)
        confidence_pct = refactor_cfg.get("min_co_change_confidence_pct")
        self.assertIsInstance(confidence_pct, int)
        self.assertGreater(confidence_pct, 0)
        self.assertLessEqual(confidence_pct, 100)
        exclude_patterns = refactor_cfg.get("exclude_path_patterns")
        self.assertIsInstance(exclude_patterns, list)
        self.assertGreater(len(exclude_patterns), 0)
        self.assertEqual(
            refactor_cfg.get("validation_priority_order"),
            ["static", "startup", "runtime"],
        )
        self.assertIs(refactor_cfg.get("prefer_startup_throw_over_caller_fallback"), True)
        self.assertIs(refactor_cfg.get("require_human_approval_before_edits"), False)
        self.assertIs(
            refactor_cfg.get("periodic_skip_if_no_findings_until_code_change"), True
        )
        self.assertIs(refactor_cfg.get("create_pr"), True)
        self.assertIs(refactor_cfg.get("pr_draft"), False)
        self.assertEqual(refactor_cfg.get("pr_remote"), "origin")
        self.assertEqual(refactor_cfg.get("pr_base_branch"), "auto")
        self.assertEqual(refactor_cfg.get("pr_branch_prefix"), "auto-refactor/")
        self.assertEqual(
            refactor_cfg.get("subagent_tiers"),
            {
                "coordinator": "strong",
                "cluster_analyzer": "weak",
                "refactor_architect": "strong",
                "refactor_executor": "strong",
            },
        )

        quota_cfg = config["quota_deferral"]
        self.assertIsInstance(quota_cfg, dict)
        self.assertEqual(quota_cfg.get("min_remaining_pct"), 15)
        self.assertIsInstance(quota_cfg.get("poll_interval_seconds"), int)
        self.assertGreater(quota_cfg["poll_interval_seconds"], 0)
        self.assertIsInstance(quota_cfg.get("resume_buffer_seconds"), int)
        self.assertGreaterEqual(quota_cfg["resume_buffer_seconds"], 0)
        self.assertIsInstance(quota_cfg.get("post_resume_work_window_minutes"), int)
        self.assertGreater(quota_cfg["post_resume_work_window_minutes"], 0)
        self.assertEqual(quota_cfg.get("wip_commit_prefix"), "wip(task):")

        task_cfg = config["task_execution"]
        self.assertIsInstance(task_cfg, dict)
        self.assertEqual(task_cfg.get("tasklist_path"), "TASKLIST.md")
        self.assertEqual(task_cfg.get("shared_branch"), "next-release")
        self.assertEqual(task_cfg.get("remote"), "origin")
        self.assertIsInstance(task_cfg.get("default_claim_duration_minutes"), int)
        self.assertGreater(task_cfg["default_claim_duration_minutes"], 0)
        self.assertIs(task_cfg.get("require_independent_review"), True)
        self.assertIs(task_cfg.get("enable_quota_monitor"), True)
        self.assertIs(task_cfg.get("create_pr"), True)
        self.assertEqual(task_cfg.get("pr_base_branch"), "auto")
        self.assertIs(task_cfg.get("pr_draft"), False)
        self.assertIs(task_cfg.get("return_to_base_branch"), True)
        self.assertEqual(
            task_cfg.get("subagent_tiers"),
            {
                "coordinator": "strong",
                "reviewer": "strong",
            },
        )

    def test_all_relative_markdown_links_resolve(self) -> None:
        link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        md_files = sorted(REPO_ROOT.rglob("*.md"))
        self.assertGreater(len(md_files), 0)

        for md_file in md_files:
            content = strip_fenced_code_blocks(md_file.read_text(encoding="utf-8"))
            for target in link_re.findall(content):
                if target.startswith(("http://", "https://", "#")):
                    continue
                target_path_str = target.split("#", 1)[0]
                resolved = (md_file.parent / target_path_str).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"Broken link in {md_file.relative_to(REPO_ROOT)}: {target}",
                )

    def test_skills_frontmatter_and_registry_separation(self) -> None:
        skills_dir = REPO_ROOT / "skills"
        registry_text = (skills_dir / "REGISTRY.md").read_text(encoding="utf-8")
        skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
        expected_skills = {
            "github-pr-state",
            "intent-extraction",
            "impact-fact-collection",
            "claim-audit",
            "context-discovery",
            "competitive-review",
            "co-change-mining",
            "responsibility-extraction",
            "validation-delegation-audit",
            "consolidation-assessment",
            "refactor-execution",
            "github-pr-delivery",
            "git-workflow-state",
            "quota-deferral",
        }
        self.assertEqual({p.name for p in skill_dirs}, expected_skills)

        for skill_dir in skill_dirs:
            skill_file = skill_dir / "SKILL.md"
            self.assertTrue(skill_file.is_file(), f"Missing {skill_file}")
            meta, body = parse_frontmatter(skill_file)
            self.assertEqual(meta.get("layer"), "skill")
            self.assertEqual(meta.get("name"), skill_dir.name)
            self.assertTrue(bool(meta.get("description")))
            self.assertIsInstance(meta.get("inputs"), list)
            self.assertGreater(len(meta["inputs"]), 0)
            self.assertIsInstance(meta.get("outputs"), list)
            self.assertGreater(len(meta["outputs"]), 0)
            self.assertGreater(len(body.strip()), 0)
            self.assertIn(f"{skill_dir.name}/SKILL.md", registry_text)

    def test_workflows_frontmatter_registry_and_skill_references(self) -> None:
        workflows_dir = REPO_ROOT / "workflows"
        registry_text = (workflows_dir / "REGISTRY.md").read_text(encoding="utf-8")
        workflow_dirs = sorted(p for p in workflows_dir.iterdir() if p.is_dir())
        self.assertEqual({p.name for p in workflow_dirs}, {"code-review", "auto-refactor", "task-execution"})

        for wf_dir in workflow_dirs:
            wf_file = wf_dir / "WORKFLOW.md"
            self.assertTrue(wf_file.is_file(), f"Missing {wf_file}")
            meta, body = parse_frontmatter(wf_file)
            self.assertEqual(meta.get("layer"), "workflow")
            self.assertEqual(meta.get("name"), wf_dir.name)
            self.assertTrue(bool(meta.get("description")))
            self.assertIsInstance(meta.get("version"), int)
            self.assertIsInstance(meta.get("subagent_tiers"), dict)

            skills_list = meta.get("skills")
            self.assertIsInstance(skills_list, list)
            self.assertGreater(len(skills_list), 0)
            for skill_name in skills_list:
                self.assertTrue(
                    (REPO_ROOT / "skills" / str(skill_name) / "SKILL.md").is_file(),
                    f"Workflow {wf_dir.name} references missing skill: {skill_name}",
                )

            self.assertIn(f"{wf_dir.name}/WORKFLOW.md", registry_text)
            self.assertGreater(len(body.strip()), 0)

    def test_code_review_domain_requirements(self) -> None:
        intent_skill = (REPO_ROOT / "skills" / "intent-extraction" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "experimentation",
            "justification_status",
            "missing",
            "no_structured_data_behavior_change",
            "quality_latency_cost_optimization",
            "has_external_dependency_behavior_change",
            "external dependencies",
            "evidence_required",
            "expected_evidence_type",
            "evidence_status",
            "automated_tests",
            "screenshots_or_artifacts",
            "tests_and_screenshots",
            "awaiting_evidence",
        ):
            self.assertIn(required_term, intent_skill.lower())

        audit_skill = (REPO_ROOT / "skills" / "claim-audit" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "no_structured_data_behavior_change",
            "quality_latency_cost_optimization",
            "external dependencies",
            "exemption_verified",
            "awaiting_intent_approval",
            "Verified",
            "Unverified",
            "Refuted",
        ):
            self.assertIn(required_term, audit_skill)

        fact_skill = (REPO_ROOT / "skills" / "impact-fact-collection" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "Assumptions",
            "Storage Formats",
            "Side Effects",
            "Upstream",
            "Downstream",
            "Upstream/Downstream",
            "re-imports",
            "assigned_file",
            "explore other files",
        ):
            self.assertIn(required_term, fact_skill)

        comp_skill = (REPO_ROOT / "skills" / "competitive-review" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("ADR", comp_skill)
        self.assertIn("falsify", comp_skill.lower())
        self.assertIn("approved_intent", comp_skill)

        wf_text = (REPO_ROOT / "workflows" / "code-review" / "WORKFLOW.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("assigned_file", wf_text)
        self.assertIn("explore other files", wf_text.lower())
        self.assertIn("external dependencies", wf_text.lower())
        self.assertIn("exemption_verified == false", wf_text)
        self.assertIn("awaiting_evidence", wf_text)
        self.assertIn("awaiting_intent_approval", wf_text)
        self.assertIn("automated_tests", wf_text)
        self.assertIn("screenshots_or_artifacts", wf_text)
        for tpl in ("evidence-request.md", "intent-summary.md", "fact-report.md", "review-report.md"):
            tpl_path = REPO_ROOT / "workflows" / "code-review" / "templates" / tpl
            self.assertTrue(tpl_path.is_file(), f"Missing template: {tpl_path}")
            self.assertIn(f"templates/{tpl}", wf_text)

        intent_tpl_text = (
            REPO_ROOT / "workflows" / "code-review" / "templates" / "intent-summary.md"
        ).read_text(encoding="utf-8")
        self.assertIn("{{HAS_EXTERNAL_DEPENDENCY_BEHAVIOR_CHANGE}}", intent_tpl_text)
        self.assertIn("{{EXEMPTION_CATEGORY}}", intent_tpl_text)

        fact_tpl_text = (
            REPO_ROOT / "workflows" / "code-review" / "templates" / "fact-report.md"
        ).read_text(encoding="utf-8")
        self.assertIn("{{ASSIGNED_FILE}}", fact_tpl_text)
        self.assertIn("Supporting Evidence", fact_tpl_text)

        review_tpl_text = (
            REPO_ROOT / "workflows" / "code-review" / "templates" / "review-report.md"
        ).read_text(encoding="utf-8")
        self.assertIn("{{HUMAN_GATE_STATUS}}", review_tpl_text)
        self.assertIn("Claim Audit & Verification", review_tpl_text)

    def test_state_marker_grammar_positive_and_negative(self) -> None:
        sample_sha = "a" * 40
        sample_hash = "0123456789ab"
        sample_ts = "2026-12-06T21:00:00Z"

        for template_name, expected_state in (
            ("evidence-request.md", "awaiting_evidence"),
            ("intent-summary.md", "awaiting_intent_approval"),
            ("review-report.md", "review_complete"),
        ):
            template_text = (
                REPO_ROOT / "workflows" / "code-review" / "templates" / template_name
            ).read_text(encoding="utf-8")
            rendered = (
                template_text.replace("{{HEAD_SHA}}", sample_sha)
                .replace("{{INTENT_HASH}}", sample_hash)
                .replace("{{UPDATED_AT}}", sample_ts)
            )
            parsed = parse_state_marker(rendered)
            self.assertEqual(parsed["workflow"], "code-review")
            self.assertEqual(parsed["state"], expected_state)
            self.assertEqual(parsed["head_sha"], sample_sha)
            self.assertEqual(parsed["intent_hash"], sample_hash)
            self.assertEqual(parsed["updated_at"], sample_ts)

        invalid_markers = [
            "no marker here",
            f"<!-- code-skills:v2 workflow=code-review state=review_complete head_sha={sample_sha} intent_hash={sample_hash} updated_at={sample_ts} -->",
            f"<!-- code-skills:v1 workflow=code-review state=unknown_state head_sha={sample_sha} intent_hash={sample_hash} updated_at={sample_ts} -->",
            f"<!-- code-skills:v1 workflow=code-review state=review_complete head_sha=shortsha intent_hash={sample_hash} updated_at={sample_ts} -->",
            f"<!-- code-skills:v1 workflow=code-review state=review_complete head_sha={sample_sha} updated_at={sample_ts} -->",
        ]
        for bad_marker in invalid_markers:
            with self.assertRaises(ValueError):
                parse_state_marker(bad_marker)

    def test_classification_taxonomy_strict(self) -> None:
        for valid in ("Upstream", "Downstream", "Upstream/Downstream"):
            self.assertEqual(validate_classification(valid), valid)

        for invalid in ("upstream", "Both", "Downstream/Upstream", "N/A", ""):
            with self.assertRaises(ValueError):
                validate_classification(invalid)

    def test_finding_anchor_validation_strict(self) -> None:
        self.assertEqual(
            validate_finding_anchor("src/auth.py", "src/auth.py:42"),
            ("src/auth.py", 42),
        )
        for bad_anchor in (
            "src/other.py:10",
            "src/auth.py",
            "src/auth.py:0",
            "src/auth.py:abc",
            "",
        ):
            with self.assertRaises(ValueError):
                validate_finding_anchor("src/auth.py", bad_anchor)

    def test_human_gate_exemption_and_claim_verdict_strict(self) -> None:
        self.assertFalse(
            determine_human_gate_required(
                "clear", "found", "no_structured_data_behavior_change", False
            )
        )
        self.assertFalse(
            determine_human_gate_required(
                "clear", "found", "quality_latency_cost_optimization", False
            )
        )

        # External dependency behavior changes ALWAYS require human review.
        self.assertTrue(
            determine_human_gate_required(
                "clear", "found", "no_structured_data_behavior_change", True
            )
        )
        self.assertTrue(
            determine_human_gate_required(
                "clear", "found", "quality_latency_cost_optimization", True
            )
        )
        # Non-exempt, unclear intent, or missing justification require human review.
        self.assertTrue(determine_human_gate_required("clear", "found", "none", False))
        self.assertTrue(
            determine_human_gate_required(
                "unclear", "found", "no_structured_data_behavior_change", False
            )
        )
        self.assertTrue(
            determine_human_gate_required(
                "clear", "missing", "quality_latency_cost_optimization", False
            )
        )

        for valid_verdict in ("Verified", "Unverified", "Refuted"):
            self.assertEqual(validate_claim_verdict(valid_verdict), valid_verdict)
        for bad_verdict in ("verified", "Passed", ""):
            with self.assertRaises(ValueError):
                validate_claim_verdict(bad_verdict)

        with self.assertRaises(ValueError):
            validate_exemption_category("other")
        with self.assertRaises(ValueError):
            determine_human_gate_required("maybe", "found", "none", False)
        with self.assertRaises(ValueError):
            determine_human_gate_required("clear", "unknown", "none", False)
        with self.assertRaises(ValueError):
            determine_human_gate_required("clear", "found", "none", "no")  # type: ignore[arg-type]

    def test_evidence_gate_pre_intent_blocking_strict(self) -> None:
        # Pure flag/config/default changes are exempt and never block.
        self.assertFalse(determine_evidence_gate_blocked(True, "none", "not_required"))

        # Hard-verifiable, visual/interactive, and mixed changes block when missing, pass when present.
        for ev_type in ("automated_tests", "screenshots_or_artifacts", "tests_and_screenshots"):
            self.assertTrue(determine_evidence_gate_blocked(False, ev_type, "missing"))
            self.assertFalse(determine_evidence_gate_blocked(False, ev_type, "present"))

        # Strict rejection of invalid combinations.
        with self.assertRaises(ValueError):
            determine_evidence_gate_blocked(False, "none", "missing")
        with self.assertRaises(ValueError):
            determine_evidence_gate_blocked(False, "automated_tests", "not_required")
        with self.assertRaises(ValueError):
            determine_evidence_gate_blocked(True, "automated_tests", "missing")
        with self.assertRaises(ValueError):
            determine_evidence_gate_blocked(False, "invalid_type", "missing")
        with self.assertRaises(ValueError):
            determine_evidence_gate_blocked(False, "automated_tests", "unknown")

    def test_yaml_parser_rejects_malformed_inputs(self) -> None:
        with self.assertRaises(ValueError):
            parse_simple_yaml_mapping(["\tbad: indent"])
        with self.assertRaises(ValueError):
            parse_simple_yaml_mapping(["key: 1", "key: 2"])

    def test_auto_refactor_domain_requirements(self) -> None:
        mining_skill = (REPO_ROOT / "skills" / "co-change-mining" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "co_change_clusters",
            "excluded_noise_commits",
            "min_co_change_commits",
            "min_co_change_confidence_pct",
            "max_files_per_commit",
            "scripts/mine_co_changes.py",
        ):
            self.assertIn(required_term, mining_skill)

        helper_path = REPO_ROOT / "skills" / "co-change-mining" / "scripts" / "mine_co_changes.py"
        self.assertTrue(helper_path.is_file(), f"Missing helper script: {helper_path}")

        extraction_skill = (
            REPO_ROOT / "skills" / "responsibility-extraction" / "SKILL.md"
        ).read_text(encoding="utf-8")
        for required_term in (
            "Shared Data/Schema Contract",
            "Synchronized Control Flow",
            "System-Correctness Check / Fallback",
            "Duplicated Domain / Config Logic",
            "Incidental Co-Modification",
            "enforcement_stage",
            "caller_fallback_present",
            "server-lifetime",
        ):
            self.assertIn(required_term, extraction_skill)

        delegation_skill = (
            REPO_ROOT / "skills" / "validation-delegation-audit" / "SKILL.md"
        ).read_text(encoding="utf-8")
        for required_term in (
            "`static` > `startup` > `runtime`",
            "Fallbacks on server-lifetime object construction MUST NOT be delegated to object callers",
            "genuine_user_error",
            "internal_invariant_violation",
            "legitimate_operational_condition",
            "contract_delta",
        ):
            self.assertIn(required_term, delegation_skill)

        consolidation_skill = (
            REPO_ROOT / "skills" / "consolidation-assessment" / "SKILL.md"
        ).read_text(encoding="utf-8")
        for required_term in (
            "Consolidate",
            "Group",
            "Shift-Left & Delete",
            "Defer",
            "Causal Cohesion",
            "Responsibility Reduction",
            "plan_hash",
        ):
            self.assertIn(required_term, consolidation_skill)

        execution_skill = (
            REPO_ROOT / "skills" / "refactor-execution" / "SKILL.md"
        ).read_text(encoding="utf-8")
        for required_term in (
            "Per-Item Verification Gate",
            "Shift-Left & Delete",
            "Consolidate",
            "refactor_branch",
            "plan_hash",
            "try-catch",
        ):
            self.assertIn(required_term, execution_skill)

        pr_delivery_skill = (
            REPO_ROOT / "skills" / "github-pr-delivery" / "SKILL.md"
        ).read_text(encoding="utf-8")
        for required_term in (
            "scripts/deliver_pr.py",
            "prepare-branch",
            "publish-pr",
            "check-existing",
            "gh pr create",
            "pr_draft",
            "create_pr",
            "code-skills:v1",
        ):
            self.assertIn(required_term, pr_delivery_skill)

        deliver_script_path = (
            REPO_ROOT / "skills" / "github-pr-delivery" / "scripts" / "deliver_pr.py"
        )
        self.assertTrue(
            deliver_script_path.is_file(),
            f"Missing PR delivery helper: {deliver_script_path}",
        )

        wf_text = (REPO_ROOT / "workflows" / "auto-refactor" / "WORKFLOW.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "awaiting_refactor_approval",
            "in_progress_refactor",
            "refactor_complete",
            "`static` -> `startup` -> `runtime`",
            "server-lifetime object construction",
            "genuine_user_error",
            "cluster_analyzer",
            "Coordinator Validation Gate",
            "Per-Item Verification Gate",
            "git-workflow-state",
            "periodic_skip_if_no_findings_until_code_change",
            "no_findings",
            "findings_pushed",
            "scripts/run_periodic.py",
            "refactor-execution",
            "github-pr-delivery",
            "Sub-phase 4A",
            "Sub-phase 4B",
            "create_pr",
            "pr_draft",
            "pr_branch_prefix",
            "pr_base_branch",
            "pr_remote",
            "deliver_pr.py",
        ):
            self.assertIn(required_term, wf_text)

        wrapper_path = REPO_ROOT / "workflows" / "auto-refactor" / "scripts" / "run_periodic.py"
        self.assertTrue(wrapper_path.is_file(), f"Missing periodic wrapper: {wrapper_path}")

        state_skill = (REPO_ROOT / "skills" / "git-workflow-state" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "inter-workflow",
            "intra-workflow",
            "scripts/workflow_state.py",
            "no_findings",
            "findings_pushed",
        ):
            self.assertIn(required_term, state_skill.lower())

        state_script_path = (
            REPO_ROOT / "skills" / "git-workflow-state" / "scripts" / "workflow_state.py"
        )
        self.assertTrue(
            state_script_path.is_file(),
            f"Missing git-workflow-state helper: {state_script_path}",
        )

        adr2_path = (
            REPO_ROOT / "docs" / "adr" / "0002-committed-inter-workflow-state-and-periodic-gating.md"
        )
        self.assertTrue(adr2_path.is_file(), f"Missing ADR-0002: {adr2_path}")
        adr2_text = adr2_path.read_text(encoding="utf-8").lower()
        for required_term in (
            "inter-workflow",
            "intra-workflow",
            "refs/code-skills/state",
            "periodic_skip_if_no_findings_until_code_change",
            "no_findings",
            "findings_pushed",
        ):
            self.assertIn(required_term, adr2_text)

        entrypoint_text = (REPO_ROOT / "ENTRYPOINT.md").read_text(encoding="utf-8").lower()
        self.assertIn("inter-workflow", entrypoint_text)
        self.assertIn("never commit intra-workflow state", entrypoint_text)

        for tpl in ("cluster-dossier.md", "refactor-proposal.md", "refactor-report.md"):
            tpl_path = REPO_ROOT / "workflows" / "auto-refactor" / "templates" / tpl
            self.assertTrue(tpl_path.is_file(), f"Missing template: {tpl_path}")
            self.assertIn(f"templates/{tpl}", wf_text)

        dossier_tpl = (
            REPO_ROOT / "workflows" / "auto-refactor" / "templates" / "cluster-dossier.md"
        ).read_text(encoding="utf-8")
        for placeholder in ("{{CLUSTER_ID}}", "{{ENFORCEMENT_STAGE}}", "{{CALLER_FALLBACK_NOTES}}"):
            self.assertIn(placeholder, dossier_tpl)

        proposal_tpl = (
            REPO_ROOT / "workflows" / "auto-refactor" / "templates" / "refactor-proposal.md"
        ).read_text(encoding="utf-8")
        for placeholder in (
            "{{PLAN_HASH}}",
            "{{SERVER_LIFETIME_CALLER_FALLBACK}}",
            "{{VERDICT}}",
            "{{CONTRACT_DELTA}}",
        ):
            self.assertIn(placeholder, proposal_tpl)

        report_tpl = (
            REPO_ROOT / "workflows" / "auto-refactor" / "templates" / "refactor-report.md"
        ).read_text(encoding="utf-8")
        for placeholder in (
            "{{PLAN_HASH}}",
            "{{STATIC_CHECK_RESULT}}",
            "{{UNIT_TEST_RESULT}}",
            "{{BASE_BRANCH}}",
            "{{REFACTOR_BRANCH}}",
            "{{PR_DELIVERY_MODE}}",
            "{{CONTRACT_DELTA_SUMMARY}}",
            "{{COMMIT_SHA}}",
        ):
            self.assertIn(placeholder, report_tpl)

    def test_auto_refactor_state_marker_grammar_positive_and_negative(self) -> None:
        sample_sha = "b" * 40
        sample_hash = "fedcba987654"
        sample_ts = "2026-12-06T22:15:00Z"

        for template_name, expected_state in (
            ("refactor-proposal.md", "awaiting_refactor_approval"),
            ("refactor-report.md", "refactor_complete"),
        ):
            template_text = (
                REPO_ROOT / "workflows" / "auto-refactor" / "templates" / template_name
            ).read_text(encoding="utf-8")
            rendered = (
                template_text.replace("{{HEAD_SHA}}", sample_sha)
                .replace("{{PLAN_HASH}}", sample_hash)
                .replace("{{UPDATED_AT}}", sample_ts)
            )
            parsed = parse_auto_refactor_state_marker(rendered)
            self.assertEqual(parsed["state"], expected_state)
            self.assertEqual(parsed["head_sha"], sample_sha)
            self.assertEqual(parsed["plan_hash"], sample_hash)
            self.assertEqual(parsed["updated_at"], sample_ts)

        invalid_markers = [
            "no marker here",
            f"<!-- code-skills:v1 workflow=code-review state=awaiting_refactor_approval head_sha={sample_sha} plan_hash={sample_hash} updated_at={sample_ts} -->",
            f"<!-- code-skills:v1 workflow=auto-refactor state=bad_state head_sha={sample_sha} plan_hash={sample_hash} updated_at={sample_ts} -->",
            f"<!-- code-skills:v1 workflow=auto-refactor state=refactor_complete head_sha=short plan_hash={sample_hash} updated_at={sample_ts} -->",
            f"<!-- code-skills:v1 workflow=auto-refactor state=refactor_complete head_sha={sample_sha} plan_hash=short updated_at={sample_ts} -->",
        ]
        for bad_marker in invalid_markers:
            with self.assertRaises(ValueError):
                parse_auto_refactor_state_marker(bad_marker)

    def test_delegation_shift_co_change_and_verdict_validators_strict(self) -> None:
        self.assertTrue(validate_delegation_shift("runtime", "static", "genuine_user_error"))
        self.assertTrue(validate_delegation_shift("runtime", "startup", "genuine_user_error"))
        self.assertTrue(validate_delegation_shift("startup", "static", "internal_invariant_violation"))
        self.assertFalse(
            validate_delegation_shift("runtime", "runtime", "legitimate_operational_condition")
        )

        # Shifting right (lower priority) or dropping runtime operational checks must raise.
        with self.assertRaises(ValueError):
            validate_delegation_shift("static", "startup", "genuine_user_error")
        with self.assertRaises(ValueError):
            validate_delegation_shift("startup", "runtime", "genuine_user_error")
        with self.assertRaises(ValueError):
            validate_delegation_shift("runtime", "startup", "legitimate_operational_condition")
        with self.assertRaises(ValueError):
            validate_delegation_shift("unknown", "static", "genuine_user_error")
        with self.assertRaises(ValueError):
            validate_delegation_shift("runtime", "static", "unknown_source")

        for verdict in ("Consolidate", "Group", "Shift-Left & Delete", "Defer"):
            self.assertEqual(validate_consolidation_verdict(verdict), verdict)
        for bad_verdict in ("Merge", "consolidate", ""):
            with self.assertRaises(ValueError):
                validate_consolidation_verdict(bad_verdict)

        self.assertTrue(evaluate_co_change_pair(3, 5, 6, 3, 40))
        self.assertFalse(evaluate_co_change_pair(2, 5, 6, 3, 40))
        self.assertFalse(evaluate_co_change_pair(3, 10, 10, 3, 40))
        with self.assertRaises(ValueError):
            evaluate_co_change_pair(6, 5, 8, 3, 40)
        with self.assertRaises(ValueError):
            evaluate_co_change_pair(3, 0, 5, 3, 40)
        with self.assertRaises(ValueError):
            evaluate_co_change_pair(3, 5, 5, 0, 40)
        with self.assertRaises(ValueError):
            evaluate_co_change_pair(3, 5, 5, 3, 101)

    def test_quota_deferral_and_task_execution_domain_requirements(self) -> None:
        qd_skill = (REPO_ROOT / "skills" / "quota-deferral" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "scripts/quota_deferral.py",
            "min_remaining_pct",
            "QUOTA_DEFERRAL_ALERT",
            "monitor",
            "defer",
            "resume-check",
            "squash-wip",
            "wip(task):",
            "TASKLIST.md",
            "ADR-0002",
        ):
            self.assertIn(required_term, qd_skill)

        qd_script = REPO_ROOT / "skills" / "quota-deferral" / "scripts" / "quota_deferral.py"
        self.assertTrue(qd_script.is_file(), f"Missing helper script: {qd_script}")

        te_wf = (REPO_ROOT / "workflows" / "task-execution" / "WORKFLOW.md").read_text(
            encoding="utf-8"
        )
        for required_term in (
            "TASKLIST.md",
            "quota-deferral",
            "Commit 1",
            "Commit 2",
            "QUOTA_DEFERRAL_ALERT",
            "squash-wip",
            "resume-check",
            "min_remaining_pct",
            "ADR-0002",
            "create_pr",
            "pr_base_branch",
            "return_to_base_branch",
            "gh pr create",
            "git checkout <base_branch>",
        ):
            self.assertIn(required_term, te_wf)

    def test_self_hosting_code_review_process_files(self) -> None:
        for shim in ("AGENTS.md", "CLAUDE.md"):
            text = (REPO_ROOT / shim).read_text(encoding="utf-8")
            self.assertIn("workflows/code-review/WORKFLOW.md", text)
            self.assertIn("awaiting_evidence", text)
            self.assertIn("review_complete", text)

        pr_tpl = REPO_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"
        self.assertTrue(pr_tpl.is_file(), f"Missing PR template: {pr_tpl}")
        pr_tpl_text = pr_tpl.read_text(encoding="utf-8")
        for required_term in (
            "Intended Behavior Change",
            "Justification",
            "Verification Evidence",
            "workflows/code-review/WORKFLOW.md",
        ):
            self.assertIn(required_term, pr_tpl_text)

        ci_wf = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_wf.is_file(), f"Missing CI workflow: {ci_wf}")
        ci_text = ci_wf.read_text(encoding="utf-8")
        self.assertIn("python -m unittest discover -s tests -v", ci_text)


if __name__ == "__main__":
    unittest.main()
