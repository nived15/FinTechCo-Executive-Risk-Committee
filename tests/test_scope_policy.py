
"""Deterministic enforcement tests for file-scope governance.

Most tests run the hook as Claude Code does (JSON on stdin). Nothing in the real
repository is written: the hook only inspects payloads. Cases that need files on
disk point the policy module at a temporary repository.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "security_guard.py"
POLICY = ROOT / ".claude" / "hooks" / "scope_policy.py"
EDA = ".claude/skills/exploratory-data-analysis/scripts/eda_profile.py"
VALIDATE = ".claude/skills/model-validation/scripts/validate_macro_model.py"

READ_ONLY_AGENTS = (
    "security-code-reviewer",
    "sre-incident-triage",
    "data-analyst",
    "model-validation-reviewer",
    "reliability-reviewer",
)
# Every governed agent is read-only.
ALL_AGENTS = READ_ONLY_AGENTS
PROTECTED = (
    "data/internal/credit_portfolio_monthly.csv",
    "data/cache/UNRATE.json",
    "data/processed/macro_risk_summary.json",
    "dashboard/macro_risk_brief.html",
    "ops/payment_gateway_incident.log",
    ".git/config",
)


def call(
    tool: str, agent: str | None = None, cwd: str | None = str(ROOT), **tool_input: object
) -> subprocess.CompletedProcess:
    payload: dict = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }
    if cwd is not None:
        payload["cwd"] = cwd
    if agent is not None:
        payload.update(agent_type=agent, agent_id="agent-test")
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        timeout=60,
    )


def decision(result: subprocess.CompletedProcess) -> str:
    """``allow`` (silent), ``ask`` or ``deny``; anything else fails the test."""
    if result.returncode == 2:
        assert b"BLOCKED by FinTechCo security policy" in result.stderr
        return "deny"
    assert result.returncode == 0, result.stderr.decode()
    if not result.stdout:
        return "allow"
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    return output["permissionDecision"]


def absolute(relative: str) -> str:
    return str(ROOT / relative)


# ------------------------------------------------------------------ read access


@pytest.mark.parametrize("agent", [None, *ALL_AGENTS])
@pytest.mark.parametrize("path", [*PROTECTED[:-1], "src/payments/velocity_guard.py"])
def test_reads_are_never_blocked_by_scope(agent: str | None, path: str) -> None:
    assert decision(call("Read", agent, file_path=absolute(path))) == "allow"
    assert decision(call("Grep", agent, pattern="x", path=absolute(path))) == "allow"
    assert decision(call("Glob", agent, pattern="**/*.py")) == "allow"


@pytest.mark.parametrize("agent", ALL_AGENTS)
def test_secret_rules_apply_to_governed_agents(agent: str) -> None:
    assert decision(call("Read", agent, file_path=absolute(".env"))) == "deny"


@pytest.mark.parametrize("agent", ALL_AGENTS)
def test_subagent_report_tool_is_allowed(agent: str) -> None:
    assert decision(call("SubagentHandback", agent, result="done")) == "allow"


# -------------------------------------------------------------- read-only agents


@pytest.mark.parametrize("agent", READ_ONLY_AGENTS)
@pytest.mark.parametrize(
    "path",
    ["src/payments/velocity_guard.py", "tests/test_new.py", "docs/a.md", *PROTECTED],
)
@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_read_only_agents_cannot_write(agent: str, path: str, tool: str) -> None:
    result = call(tool, agent, file_path=absolute(path), content="x",
                  old_string="a", new_string="b")  # fmt: skip
    assert decision(result) == "deny"


@pytest.mark.parametrize("agent", ALL_AGENTS)
@pytest.mark.parametrize("tool", ["Agent", "NotebookEdit", "mcp__files__write", "Monitor"])
def test_governed_agents_are_deny_by_default(agent: str, tool: str) -> None:
    assert decision(call(tool, agent, command="git status")) == "deny"


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_reliability_reviewer_cannot_write_runbooks(tool: str) -> None:
    result = call(
        tool,
        "reliability-reviewer",
        file_path=absolute("docs/runbooks/gateway.md"),
        content="x",
        old_string="a",
        new_string="b",
    )
    assert decision(result) == "deny"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_reliability_reviewer_has_no_shell(tool: str) -> None:
    assert decision(call(tool, "reliability-reviewer", command="git status")) == "deny"


def test_code_reviewer_has_no_shell() -> None:
    result = call("PowerShell", "security-code-reviewer", command="git status")
    assert decision(result) == "deny"


# ---------------------------------------------------------------- write targets


@pytest.mark.parametrize(
    "path",
    ["tests/test_new.py", "docs/velocity-guard.md", "docs/runbooks/gateway.md"],
)
def test_skill_only_targets_are_not_blocked_in_the_main_conversation(path: str) -> None:
    """Skill write limits are instructions; the hook does not enforce them."""
    assert decision(call("Write", file_path=absolute(path), content="x")) == "allow"


@pytest.mark.parametrize(
    "path",
    [
        "",
        "//server/share/docs/a.md",
        "\\\\?\\C:\\repo\\docs\\a.md",
        "docs/a.md:stream",
        "docs./a.md",
    ],
)
def test_unverifiable_targets_fail_closed(path: str) -> None:
    for agent in ("data-analyst", None):
        assert decision(call("Write", agent, file_path=path, content="x")) == "deny"


def test_missing_target_fails_closed() -> None:
    assert decision(call("Write", "data-analyst", content="x")) == "deny"
    assert decision(call("Write", content="x")) == "deny"


def test_outside_repository_writes(tmp_path: Path) -> None:
    target = str(tmp_path / "docs" / "a.md")
    assert decision(call("Write", "data-analyst", file_path=target, content="x")) == "deny"
    # The main conversation keeps Claude Code's own permission prompts instead.
    assert decision(call("Write", file_path=target, content="x")) == "allow"


@pytest.mark.parametrize("agent", [None, "general-purpose"])
def test_unlisted_callers_use_general_rules(agent: str | None) -> None:
    result = call("Edit", agent, file_path=absolute("src/fred_client.py"),
                  old_string="a", new_string="b")  # fmt: skip
    assert decision(result) == "allow"  # settings.json "ask" rules prompt for this.


def test_non_string_agent_type_fails_closed() -> None:
    payload = {"tool_name": "Read", "tool_input": {}, "agent_type": ["x"]}
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload).encode(),
        capture_output=True, timeout=60,
    )  # fmt: skip
    assert result.returncode == 2


# ------------------------------------------------------- protected paths (anyone)


@pytest.mark.parametrize("path", PROTECTED)
@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
def test_protected_paths_are_blocked_for_the_main_conversation(
    path: str, tool: str
) -> None:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    assert decision(call(tool, **{key: absolute(path)})) == "deny"


def test_protected_path_is_blocked_through_traversal() -> None:
    for path in ("src/../data/cache/UNRATE.json", "docs\\..\\data\\cache\\UNRATE.json"):
        assert decision(call("Write", file_path=path, content="x")) == "deny"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "echo x > data/internal/credit_portfolio_monthly.csv",
        "echo x >> ops/payment_gateway_incident.log",
        "rm data/cache/UNRATE.json",
        "rm -r data",
        "mv data/cache/UNRATE.json /tmp/x",
        "Set-Content .\\data\\processed\\macro_risk_summary.json x",
        "Clear-Content ops\\payment_gateway_incident.log",
        "sed -i s/a/b/ data/internal/credit_portfolio_monthly.csv",
        "python -c \"open('data/cache/UNRATE.json', 'w')\"",
        "git checkout -- data/cache/UNRATE.json",
        "echo x > .git/hooks/pre-commit",
        "python scripts/setup_demo_data.py",
        r".\.venv\Scripts\python.exe -m scripts.setup_demo_data",
    ],
)
def test_shell_changes_to_protected_data_are_blocked(tool: str, command: str) -> None:
    assert decision(call(tool, command=command)) == "deny"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "cat data/internal/credit_portfolio_monthly.csv",
        "Get-Content ops/payment_gateway_incident.log -TotalCount 5",
        "grep -c WARN ops/payment_gateway_incident.log 2>/dev/null",
        "ls data/cache 2>&1",
        "git diff --stat data/",
        "git status --short",
        "git log --oneline -5",
        "git stash list",
        "cat .claude/settings.json",
        "cat scripts/setup_demo_data.py",
        "ls .claude/agents",
        "python -m pytest tests/test_build_dashboard.py",
        "python evals/run_evals.py --mode offline",
    ],
)
def test_legitimate_read_and_run_commands_are_allowed(tool: str, command: str) -> None:
    assert decision(call(tool, command=command)) == "allow"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "git add -A",
        "git reset --hard HEAD",
        "git -C . reset HEAD",
        "git checkout main",
        "git restore src/fred_client.py",
        "git clean -fd",
        "git stash",
        "git -C . commit -m x",
        "git -c core.x=y push origin main",
        "git branch -D old",
        "rm .claude/hooks/security_guard.py",
        "echo {} > .claude/settings.json",
        "Set-Content CLAUDE.md x",
    ],
)
def test_state_changing_commands_need_approval(tool: str, command: str) -> None:
    assert decision(call(tool, command=command)) == "ask"


# ----------------------------------------------------------- source code runs

PY = r".\.venv\Scripts\python.exe"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "python -m src.macro_risk_analysis",
        "python -m src.build_dashboard",
        f"{PY} -m src.macro_risk_analysis",
        f"{PY} -B -m src.build_dashboard",
        ".venv/Scripts/python -m src.fred_client",
        ".venv/bin/python3.11 -msrc.build_dashboard",
        'py -m "src.macro_risk_analysis"',
        "python -Bm src.build_dashboard",
        "python src/macro_risk_analysis.py",
        rf"{PY} .\src\build_dashboard.py",
        "python -m pytest -q && python -m src.build_dashboard",
    ],
)
def test_running_source_code_needs_approval(tool: str, command: str) -> None:
    assert decision(call(tool, command=command)) == "ask"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "python -m pytest -v",
        "python -m pytest tests/test_macro_risk_analysis.py -q",
        f"{PY} -m pytest -v",
        f"{PY} -B {EDA}",
        f"{PY} -B {VALIDATE} --json",
        "cat src/macro_risk_analysis.py",
        "git diff src/build_dashboard.py",
    ],
)
def test_tests_scripts_and_reads_need_no_hook_approval(tool: str, command: str) -> None:
    assert decision(call(tool, command=command)) == "allow"


def test_refresh_brief_pipeline_steps_need_approval() -> None:
    text = (ROOT / ".claude" / "commands" / "refresh-brief.md").read_text(encoding="utf-8")
    steps = re.findall(r"^\d\. `([^`]+)`$", text, re.MULTILINE)
    assert [decision(call("PowerShell", command=step)) for step in steps] == [
        "ask",
        "ask",
        "allow",
    ]


# -------------------------------------------------------- governed agent commands


@pytest.mark.parametrize(
    ("agent", "tool", "command"),
    [
        ("data-analyst", "PowerShell", f"{PY} -B {EDA}"),
        ("data-analyst", "Bash", f"python {EDA} --json"),
        ("data-analyst", "Bash", "git status --short"),
        ("model-validation-reviewer", "PowerShell", f"{PY} -B {VALIDATE}"),
        ("model-validation-reviewer", "Bash", "git diff --stat"),
    ],
)
def test_allowlisted_agent_commands(agent: str, tool: str, command: str) -> None:
    assert decision(call(tool, agent, command=command)) == "allow"


@pytest.mark.parametrize(
    ("agent", "tool", "command"),
    [
        ("data-analyst", "Bash", "python -m src.macro_risk_analysis"),
        ("data-analyst", "Bash", 'python -c "print(1)"'),
        ("data-analyst", "Bash", f"python {VALIDATE}"),
        ("data-analyst", "Bash", f"python {EDA} --out data/x"),
        ("data-analyst", "Bash", f"python {EDA} > data/cache/UNRATE.json"),
        ("data-analyst", "Bash", f"python {EDA} && rm data/cache/UNRATE.json"),
        ("data-analyst", "Bash", f"python {EDA}\nrm x"),
        ("data-analyst", "PowerShell", f"python {EDA}; Remove-Item src"),
        ("data-analyst", "PowerShell", f"python {EDA} $env:X"),
        ("data-analyst", "PowerShell", f"python {EDA},--json"),
        ("data-analyst", "Bash", rf"python .\{EDA}"),
        ("data-analyst", "Bash", f"/tmp/python {EDA}"),
        ("data-analyst", "Bash", "pip install requests"),
        ("data-analyst", "Bash", "git commit -am x"),
        ("data-analyst", "PowerShell", "Get-Content data/internal/credit_portfolio_monthly.csv"),
        ("model-validation-reviewer", "Bash", "python src/build_dashboard.py"),
        ("model-validation-reviewer", "Bash", "git diff --output=src/x.py"),
        ("model-validation-reviewer", "Bash", "git checkout ."),
        ("reliability-reviewer", "Bash", "python ops/healthcheck.py"),
        ("security-code-reviewer", "Bash", "git status"),
    ],
)
def test_other_agent_commands_are_blocked(agent: str, tool: str, command: str) -> None:
    assert decision(call(tool, agent, command=command)) == "deny"


@pytest.mark.parametrize("agent", ALL_AGENTS)
@pytest.mark.parametrize("command", ["pytest", "python -m pytest tests"])
def test_no_agent_may_run_pytest(agent: str, command: str) -> None:
    assert decision(call("Bash", agent, command=command)) == "deny"


@pytest.mark.parametrize("cwd", [None, str(ROOT / "src")])
def test_agent_commands_require_the_repository_root(cwd: str | None) -> None:
    result = call("Bash", "data-analyst", cwd=cwd, command="git status")
    assert decision(result) == "deny"


# ------------------------------------------------ cases that need files on disk


@pytest.fixture
def policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("scope_policy_under_test", POLICY)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / "data" / "cache").mkdir(parents=True)
    return module


@pytest.mark.parametrize("linked", ["docs", "docs/inner"])
def test_symlink_into_protected_data_is_blocked(
    policy: ModuleType, tmp_path: Path, linked: str
) -> None:
    link = tmp_path / linked
    link.parent.mkdir(exist_ok=True)
    try:
        link.symlink_to(tmp_path / "data" / "cache", target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create symlinks")
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(link / "a.json")}}
    assert policy.check_scope(payload)


# --------------------------------------------- analysis scripts change nothing


def digests() -> dict[str, str]:
    return {
        path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in ("data", "dashboard", "ops", "src", "config")
        for path in (ROOT / folder).rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


@pytest.mark.parametrize("script", [EDA, VALIDATE])
def test_analysis_scripts_do_not_modify_datasets(script: str) -> None:
    before = digests()
    result = subprocess.run(
        [sys.executable, "-B", script, "--json"],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["classification"] == "synthetic demo data"
    assert digests() == before


def test_validation_script_reproduces_the_reported_fits() -> None:
    result = subprocess.run(
        [sys.executable, "-B", VALIDATE, "--json"],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    report = json.loads(result.stdout)
    assert all(row["matches_reported_r_squared"] for row in report["by_lag"])
    assert report["sample"]["n_obs"] > 0
