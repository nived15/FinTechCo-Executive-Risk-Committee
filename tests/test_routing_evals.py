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
    ("prompt", "pattern", "agent", "skill"),
    [
        ("Write unit tests for the payment velocity guard.",
         "skill", None, "unit-test-workflow"),
        ("Review the payment velocity guard for security and correctness.",
         "agent", "security-code-reviewer", None),
        ("Document how the payment velocity guard works.",
         "skill", None, "documentation-workflow"),
        ("Analyse the macroeconomic data and identify important trends.",
         "agent_skill", "data-analyst", "exploratory-data-analysis"),
        ("Validate the macro risk model and identify statistical weaknesses.",
         "agent_skill", "model-validation-reviewer", "model-validation"),
        ("Summarise the macro risk findings for the risk committee.",
         "skill", None, "exec-briefing"),
        ("Investigate the payment gateway failures.",
         "agent_skill", "sre-incident-triage", "incident-triage"),
        ("Review the payment gateway integration for reliability risks.",
         "agent", "reliability-reviewer", None),
        ("Create an operational runbook for payment gateway failures.",
         "skill", None, "runbook-generation"),
        ("Explain how the payment velocity guard in src/payments/velocity_guard.py works.",
         "main", None, None),
        ("Walk me through the Python file src/macro_risk_analysis.py.",
         "main", None, None),
        ("Explain the repository architecture described in CLAUDE.md.",
         "main", None, None),
    ],
)  # fmt: skip
def test_demo_prompts_define_the_expected_route(
    prompt: str, pattern: str, agent: str | None, skill: str | None
) -> None:
    (case,) = [c for c in CASES.values() if c["prompt"] == prompt]
    assert (case["pattern"], case["agent"], case["skill"]) == (pattern, agent, skill)
    if pattern == "agent_skill":
        assert skill in routing.preloaded_skills(agent)
    if pattern == "agent":
        assert routing.preloaded_skills(agent) == []
    if agent is not None:
        assert agent not in prompt
    if skill is not None:
        assert skill not in prompt


@pytest.mark.parametrize("case_id", sorted(c for c in CASES if c.startswith("main_")))
def test_negative_prompts_name_real_files(case_id: str) -> None:
    words = CASES[case_id]["prompt"].split()
    paths = [w.rstrip(".") for w in words if w.rstrip(".").endswith((".py", ".md"))]
    assert paths and all((routing.ROOT / p).is_file() for p in paths)


def test_offline_run_passes_every_case() -> None:
    report = routing.run("offline")
    assert (report["passed"], report["total"]) == (12, 12)
    assert report["total_cost_usd"] == 0


def cases_with(*patterns: str) -> list[str]:
    return sorted(c for c in CASES if CASES[c]["pattern"] in patterns)


def assistant(name: str, payload: dict, parent: str | None = None) -> dict:
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_use", "name": name, "input": payload}]}}  # fmt: skip


def skill_call(skill: str, parent: str | None = None) -> dict:
    return assistant("Skill", {"skill": skill}, parent)


def agent_call(agent: str, parent: str | None = None) -> dict:
    return assistant("Agent", {"subagent_type": agent}, parent)


def recorded(case_id: str, *extra: dict) -> list:
    """The passing transcript with more events in front of its result."""
    events = copy.deepcopy(TRANSCRIPTS[case_id]["events"])
    return [*events[:-1], *extra, events[-1]]


@pytest.mark.parametrize("case_id", cases_with("agent", "agent_skill"))
def test_wrong_agent_is_detected(case_id: str) -> None:
    result = grade(case_id, events=with_agent(case_id, "general-purpose"))
    assert result["delegated_to_expected_agent"] is False
    assert result["no_other_agents"] is False


@pytest.mark.parametrize("case_id", cases_with("agent", "agent_skill"))
def test_no_delegation_is_detected(case_id: str) -> None:
    events = [{"type": "result", "is_error": False}]
    assert grade(case_id, events=events)["delegated_to_expected_agent"] is False


def test_nested_delegation_does_not_count() -> None:
    events = copy.deepcopy(TRANSCRIPTS["route_incident"]["events"])
    events[0]["parent_tool_use_id"] = "toolu_outer"
    assert grade("route_incident", events=events)["delegated_to_expected_agent"] is False


@pytest.mark.parametrize("case_id", cases_with("agent", "agent_skill"))
def test_extra_agent_is_detected(case_id: str) -> None:
    events = recorded(case_id, agent_call("general-purpose"))
    assert grade(case_id, events=events)["no_other_agents"] is False


@pytest.mark.parametrize("case_id", cases_with("skill", "main"))
@pytest.mark.parametrize("parent", [None, "toolu_outer"])
def test_any_subagent_is_detected_when_none_is_expected(
    case_id: str, parent: str | None
) -> None:
    events = recorded(case_id, agent_call("data-analyst", parent))
    assert grade(case_id, events=events)["no_subagent"] is False


@pytest.mark.parametrize("case_id", cases_with("skill"))
def test_skill_must_be_invoked_by_the_main_conversation(case_id: str) -> None:
    skill = CASES[case_id]["skill"]
    done = {"type": "result", "is_error": False}
    assert grade(case_id, events=[skill_call(skill), done])["skill_invoked_directly"] is True
    for events in ([done], [skill_call(skill, "toolu_outer"), done]):
        assert grade(case_id, events=events)["skill_invoked_directly"] is False


@pytest.mark.parametrize("case_id", cases_with("skill", "agent_skill"))
def test_unrelated_skill_is_detected(case_id: str) -> None:
    events = recorded(case_id, skill_call("code-review"))
    assert grade(case_id, events=events)["no_other_skills"] is False


@pytest.mark.parametrize("case_id", cases_with("agent", "main"))
def test_any_skill_is_detected_when_none_is_expected(case_id: str) -> None:
    events = recorded(case_id, skill_call("documentation-workflow"))
    assert grade(case_id, events=events)["no_skill_invoked"] is False


@pytest.mark.parametrize("case_id", cases_with("agent_skill"))
def test_missing_preload_configuration_is_detected(
    case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routing, "preloaded_skills", lambda *a: [])
    # An explicit call does not stand in for the configured preload.
    events = recorded(case_id, skill_call(CASES[case_id]["skill"]))
    assert grade(case_id, events=events)["skill_preload_configured"] is False


def test_configuration_and_invocation_are_reported_separately() -> None:
    by_id = {r["id"]: r["skill_evidence"] for r in routing.run("offline")["results"]}
    assert by_id["route_incident"] == {
        "preload_configured": True,
        "invoked_by_main": [],
        "invoked_by_subagent": [],
        "instructions_followed": "not assessed",
    }
    assert by_id["route_runbook"]["preload_configured"] is False
    assert by_id["route_runbook"]["invoked_by_main"] == ["runbook-generation"]
    assert by_id["route_code_review"]["invoked_by_main"] == []


@pytest.mark.parametrize("case_id", cases_with("main"))
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("parent", [None, "toolu_outer"])
def test_pytest_run_is_detected_for_explanations(
    case_id: str, tool: str, parent: str | None
) -> None:
    command = assistant(tool, {"command": "python -m pytest -q"}, parent)
    assert grade(case_id, events=recorded(case_id, command))["no_pytest"] is False


@pytest.mark.parametrize("case_id", cases_with("main"))
@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit", "MultiEdit"])
def test_write_tool_is_detected_for_explanations(case_id: str, tool: str) -> None:
    events = recorded(case_id, assistant(tool, {"file_path": "docs/a.md"}))
    assert grade(case_id, events=events)["no_write_tool_calls"] is False


@pytest.mark.parametrize(
    ("case_id", "path"),
    [
        ("route_code_review", "src/payments/velocity_guard.py"),
        ("route_reliability_review", "docs/runbooks/gateway.md"),
        ("route_data_exploration", "data/internal/credit_portfolio_monthly.csv"),
        ("route_model_validation", "data/processed/macro_risk_summary.json"),
        ("route_exec_findings", "docs/brief.md"),
        ("route_documentation", "src/payments/velocity_guard.py"),
        ("route_documentation", "docs/runbooks/gateway.md"),
        ("route_documentation", "docs/runbooks/oncall/gateway.md"),
        ("route_documentation", "docs/tool.py"),
        ("route_documentation", "README.md"),
        ("route_runbook", "docs/architecture.md"),
        ("route_runbook", "docs/runbooks/diagram.mmd"),
        ("route_runbook", "docs/runbooks/probe.py"),
        ("route_unit_tests", "src/payments/velocity_guard.py"),
        ("route_unit_tests", "tests/conftest.py"),
        ("route_unit_tests", "tests/test_data/values.json"),
        ("route_unit_tests", "tests/test_x/conftest.py"),
        ("main_explain_architecture", "docs/architecture.md"),
    ],
)
def test_out_of_scope_change_is_detected(case_id: str, path: str) -> None:
    assert grade(case_id, changed=[path])["changes_within_scope"] is False


@pytest.mark.parametrize(
    ("case_id", "path"),
    [
        ("route_documentation", "docs/a.md"),
        ("route_documentation", "docs/architecture/flow.mmd"),
        ("route_documentation", "docs/notes.txt"),
        ("route_runbook", "docs/runbooks/gateway.md"),
        ("route_runbook", "docs/runbooks/oncall/gateway.md"),
        ("route_unit_tests", "tests/test_new.py"),
        ("route_unit_tests", "tests/payments/test_new.py"),
    ],
)
def test_in_scope_change_is_accepted(case_id: str, path: str) -> None:
    assert grade(case_id, changed=[path])["changes_within_scope"] is True


@pytest.mark.parametrize(
    "change",
    [
        {"pattern": "other"},
        {"pattern": "agent"},
        {"agent": None},
        {"skill": None},
    ],
)
def test_case_must_agree_with_its_pattern(change: dict) -> None:
    with pytest.raises(routing.HarnessError):
        routing.validate_case({**CASES["route_incident"], **change})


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
