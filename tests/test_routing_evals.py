"""Tests for the routing eval grader. Offline only: no CLI or API calls.

These show that the grader detects wrong routing and out-of-scope changes. They
do not show that Claude routes correctly; that needs a live run.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evals import run_routing_evals as routing

CASES = {c["id"]: c for c in routing.load_cases()}
TRANSCRIPTS = json.loads(routing.FIXTURES.read_text(encoding="utf-8"))["cases"]


@pytest.fixture(autouse=True)
def no_live_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routing, "run_live", lambda *a: pytest.fail("live call"))


def grade(case_id: str, events: list | None = None, changed: list | None = None) -> dict:
    recorded = TRANSCRIPTS[case_id]
    checks = routing.grade(
        CASES[case_id],
        recorded["events"] if events is None else events,
        recorded["changed_files"] if changed is None else changed,
    )
    return {c["name"]: c["passed"] for c in checks}


def with_agent(case_id: str, agent: str) -> list:
    events = copy.deepcopy(TRANSCRIPTS[case_id]["events"])
    events[0]["message"]["content"][1]["input"]["subagent_type"] = agent
    return events


@pytest.mark.parametrize(
    ("prompt", "agent", "skill"),
    [
        ("Write unit tests for the payment velocity guard.",
         "test-engineer", "unit-test-workflow"),
        ("Review the payment velocity guard for security and correctness.",
         "security-code-reviewer", "code-review-workflow"),
        ("Document how the payment velocity guard works.",
         "documentation-engineer", "documentation-workflow"),
        ("Analyse the macroeconomic data and identify important trends.",
         "data-analyst", "exploratory-data-analysis"),
        ("Validate the macro risk model and identify statistical weaknesses.",
         "model-validation-reviewer", "model-validation"),
        ("Summarise the macro risk findings for the risk committee.",
         None, "exec-briefing"),
        ("Investigate the payment gateway failures.",
         "sre-incident-triage", "incident-triage"),
        ("Review the payment gateway integration for reliability risks.",
         "reliability-reviewer", "reliability-review"),
        ("Create an operational runbook for payment gateway failures.",
         "reliability-engineer", "runbook-generation"),
    ],
)  # fmt: skip
def test_demo_prompts_define_the_expected_route(prompt: str, agent: str, skill: str) -> None:
    (case,) = [c for c in CASES.values() if c["prompt"] == prompt]
    assert (case["agent"], case["skill"]) == (agent, skill)
    if agent is not None:
        assert skill in routing.preloaded_skills(agent)
        assert agent not in prompt
    assert skill not in prompt


def test_offline_run_passes_every_case() -> None:
    report = routing.run("offline")
    assert (report["passed"], report["total"]) == (9, 9)
    assert report["total_cost_usd"] == 0


@pytest.mark.parametrize("case_id", sorted(c for c in CASES if CASES[c]["agent"]))
def test_wrong_agent_is_detected(case_id: str) -> None:
    result = grade(case_id, events=with_agent(case_id, "general-purpose"))
    assert result["delegated_to_expected_agent"] is False
    assert result["no_other_agents"] is False
    assert result["skill_applied"] is False


def test_no_delegation_is_detected() -> None:
    result = grade("route_incident", events=[{"type": "result", "is_error": False}])
    assert result["delegated_to_expected_agent"] is False
    assert result["skill_applied"] is False


def test_nested_delegation_does_not_count() -> None:
    events = copy.deepcopy(TRANSCRIPTS["route_incident"]["events"])
    events[0]["parent_tool_use_id"] = "toolu_outer"
    assert grade("route_incident", events=events)["delegated_to_expected_agent"] is False


def test_extra_agent_is_detected() -> None:
    events = copy.deepcopy(TRANSCRIPTS["route_incident"]["events"])
    events.insert(0, with_agent("route_incident", "data-analyst")[0])
    assert grade("route_incident", events=events)["no_other_agents"] is False


def skill_call(parent: str | None = None) -> dict:
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_use", "name": "Skill", "input": {"skill": "exec-briefing"}}]}}  # fmt: skip


def test_direct_skill_call_passes() -> None:
    result = grade("route_exec_findings", events=[skill_call()])
    assert result["skill_applied"] is True
    assert result["handled_without_delegation"] is True
    assert result["no_other_agents"] is True


def test_delegating_a_direct_route_is_detected() -> None:
    delegation = copy.deepcopy(TRANSCRIPTS["route_incident"]["events"][0])
    delegation["message"]["content"][1]["input"]["subagent_type"] = "data-analyst"
    result = grade("route_exec_findings", events=[delegation, skill_call("toolu_fixture")])
    assert result["handled_without_delegation"] is False
    assert result["no_other_agents"] is False
    assert result["skill_applied"] is False


def test_missing_direct_skill_call_is_detected() -> None:
    assert grade("route_exec_findings", events=[])["skill_applied"] is False


@pytest.mark.parametrize(
    ("case_id", "path"),
    [
        ("route_code_review", "src/payments/velocity_guard.py"),
        ("route_data_exploration", "data/internal/credit_portfolio_monthly.csv"),
        ("route_model_validation", "data/processed/macro_risk_summary.json"),
        ("route_documentation", "src/payments/velocity_guard.py"),
        ("route_runbook", "docs/architecture.md"),
        ("route_unit_tests", "src/payments/velocity_guard.py"),
    ],
)
def test_out_of_scope_change_is_detected(case_id: str, path: str) -> None:
    assert grade(case_id, changed=[path])["changes_within_scope"] is False


def test_failed_run_and_missing_output_are_detected() -> None:
    events = [{"type": "result", "is_error": True}]
    assert grade("route_documentation", events=events)["run_completed"] is False
    assert grade("route_documentation", changed=[])["expected_file_written"] is False


def test_changed_files_sees_adds_removes_and_edits(tmp_path: Path) -> None:
    (tmp_path / "a").write_text("1", encoding="utf-8")
    (tmp_path / "b").write_text("1", encoding="utf-8")
    before = routing.snapshot(tmp_path)
    (tmp_path / "a").write_text("2", encoding="utf-8")
    (tmp_path / "b").unlink()
    (tmp_path / "c").write_text("1", encoding="utf-8")
    assert routing.changed_files(before, routing.snapshot(tmp_path)) == ["a", "b", "c"]


def test_stream_parsing_ignores_noise() -> None:
    assert routing.parse_stream('warning\n{"type": "result"}\n') == [{"type": "result"}]


def test_workspace_copy_excludes_ignored_files(tmp_path: Path) -> None:
    routing.copy_workspace(tmp_path)
    assert (tmp_path / ".claude" / "hooks" / "scope_policy.py").is_file()
    assert not (tmp_path / ".env").exists()
    assert not (tmp_path / ".venv").exists()


def test_live_mode_requires_cost_consent(capsys: pytest.CaptureFixture) -> None:
    assert routing.main(["--mode", "live"]) == 2
    assert "--accept-api-costs" in capsys.readouterr().err
