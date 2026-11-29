
"""Deterministic enforcement tests for file-scope governance.

Most tests run the hook as Claude Code does (JSON on stdin). Nothing in the real
repository is written: the hook only inspects payloads. Cases that need files on
disk point the policy module at a temporary repository.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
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
ALL_AGENTS = (*READ_ONLY_AGENTS, "test-engineer", "documentation-engineer",
              "reliability-engineer")  # fmt: skip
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


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize(
    "path",
    [
        "docs/runbooks/gateway.md",
        "docs/runbooks/oncall/payment-gateway.md",
    ],
)
def test_documentation_engineer_cannot_write_runbooks(
    tool: str, path: str
) -> None:
    result = call(
        tool,
        "documentation-engineer",
        file_path=absolute(path),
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


# ------------------------------------------------------------------ write scopes


@pytest.mark.parametrize(
    ("agent", "path"),
    [
        ("documentation-engineer", "docs/velocity-guard.md"),
        ("reliability-engineer", "docs/runbooks/gateway.md"),
        ("test-engineer", "tests/test_velocity_guard_boundaries_new.py"),
    ],
)
def test_permitted_writes_are_allowed(agent: str, path: str) -> None:
    assert decision(call("Write", agent, file_path=absolute(path), content="x")) == "allow"


def test_relative_and_backslash_paths_are_resolved() -> None:
    for path in ("docs/a.md", "docs\\a.md"):
        result = call("Write", "documentation-engineer", file_path=path, content="x")
        assert decision(result) == "allow"


@pytest.mark.parametrize(
    ("agent", "path"),
    [
        ("documentation-engineer", "src/payments/velocity_guard.py"),
        ("documentation-engineer", "README.md"),
        ("documentation-engineer", "docs/../src/notes.md"),
        ("documentation-engineer", "docs/../CLAUDE.md"),
        ("documentation-engineer", "docs-other/a.md"),
        ("documentation-engineer", "docs/tool.py"),
        ("documentation-engineer", "docs/a.md:stream"),
        ("documentation-engineer", "docs./a.md"),
        ("documentation-engineer", "docs"),
        ("reliability-engineer", "docs/architecture.md"),
        ("reliability-engineer", "docs/runbooks/../a.md"),
        ("reliability-engineer", "ops/healthcheck.py"),
        ("test-engineer", "src/payments/velocity_guard.py"),
        ("test-engineer", "tests/../src/test_x.py"),
        ("test-engineer", "tests/conftest.py"),
        ("test-engineer", "tests/numpy.py"),
        ("test-engineer", "tests/test_data.json"),
        ("test-engineer", ".claude/hooks/test_x.py"),
    ],
)
def test_out_of_scope_writes_are_blocked(agent: str, path: str) -> None:
    assert decision(call("Write", agent, file_path=path, content="x")) == "deny"


@pytest.mark.parametrize(
    "path", ["", "//server/share/docs/a.md", "\\\\?\\C:\\repo\\docs\\a.md"]
)
def test_unverifiable_targets_fail_closed(path: str) -> None:
    for agent in ("documentation-engineer", None):
        assert decision(call("Write", agent, file_path=path, content="x")) == "deny"


def test_missing_target_fails_closed() -> None:
    assert decision(call("Write", "documentation-engineer", content="x")) == "deny"
    assert decision(call("Write", content="x")) == "deny"


def test_outside_repository_is_out_of_scope_for_agents(tmp_path: Path) -> None:
    target = str(tmp_path / "docs" / "a.md")
    assert decision(call("Write", "documentation-engineer", file_path=target, content="x")) == "deny"
    # The main conversation keeps Claude Code's own permission prompts instead.
    assert decision(call("Write", file_path=target, content="x")) == "allow"


def test_write_cannot_overwrite_an_existing_file() -> None:
    result = call("Write", "test-engineer",
                  file_path=absolute("tests/test_velocity_guard.py"), content="")  # fmt: skip
    assert decision(result) == "deny"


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
    result = call("Write", file_path="src/../data/cache/UNRATE.json", content="x")
    assert decision(result) == "deny"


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


# -------------------------------------------------------- governed agent commands

PY = r".\.venv\Scripts\python.exe"


@pytest.mark.parametrize(
    ("agent", "tool", "command"),
    [
        ("test-engineer", "PowerShell", f"{PY} -m pytest -v"),
        ("test-engineer", "PowerShell", rf"{PY} -m pytest tests\test_velocity_guard.py -q"),
        ("test-engineer", "Bash", ".venv/Scripts/python -m pytest tests -x --tb=short"),
        ("test-engineer", "Bash", 'python -m pytest -k "tier and limit"'),
        ("test-engineer", "Bash", "pytest tests/test_velocity_guard.py::test_x -p no:cacheprovider"),
        ("test-engineer", "Bash", "git status --short"),
        ("data-analyst", "PowerShell", f"{PY} -B {EDA}"),
        ("data-analyst", "Bash", f"python {EDA} --json"),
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
        ("data-analyst", "Bash", "python -m pytest"),
        ("data-analyst", "PowerShell", "Get-Content data/internal/credit_portfolio_monthly.csv"),
        ("model-validation-reviewer", "Bash", "python src/build_dashboard.py"),
        ("model-validation-reviewer", "Bash", "git diff --output=src/x.py"),
        ("model-validation-reviewer", "Bash", "git checkout ."),
        ("test-engineer", "Bash", "python -m pytest --basetemp=src"),
        ("test-engineer", "Bash", "python -m pytest --junitxml=data/x.xml"),
        ("test-engineer", "Bash", "python -m pytest -p evil"),
        ("test-engineer", "Bash", "python -m pytest src"),
        ("test-engineer", "Bash", "python -m pytest tests/../src"),
        ("test-engineer", "Bash", r"python -m pytest tests/\. \./src"),
        ("test-engineer", "PowerShell", "python -m pytest tests,--basetemp=src"),
        ("test-engineer", "PowerShell", "python -m pytest $env:X"),
        ("test-engineer", "PowerShell", "python -m pytest -q; Remove-Item src"),
        ("test-engineer", "Bash", "pip install requests"),
        ("test-engineer", "Bash", "git commit -am x"),
        ("test-engineer", "Bash", "/tmp/python -m pytest"),
        ("reliability-engineer", "Bash", "python ops/healthcheck.py"),
        ("documentation-engineer", "Bash", "git status"),
    ],
)
def test_other_agent_commands_are_blocked(agent: str, tool: str, command: str) -> None:
    assert decision(call(tool, agent, command=command)) == "deny"


@pytest.mark.parametrize("cwd", [None, str(ROOT / "src")])
def test_agent_commands_require_the_repository_root(cwd: str | None) -> None:
    result = call("Bash", "test-engineer", cwd=cwd, command="python -m pytest")
    assert decision(result) == "deny"


# ------------------------------------------------------ existing tests protected

TEST_FILE = "tests/test_velocity_guard.py"


def edit(old: str, new: str) -> str:
    return decision(call("Edit", "test-engineer", file_path=absolute(TEST_FILE),
                         old_string=old, new_string=new))  # fmt: skip


def last_line() -> str:
    """A unique, complete trailing statement to anchor an append on."""
    text = (ROOT / TEST_FILE).read_text(encoding="utf-8")
    lines = text.rstrip("\n").split("\n")
    for start in range(len(lines) - 1, -1, -1):
        block = "\n".join(lines[start:])
        if text.count(block) == 1:
            return block
    raise AssertionError("no unique anchor")


def test_appending_a_test_to_a_tracked_file_is_allowed() -> None:
    anchor = last_line()
    assert edit(anchor, anchor + "\n\n\ndef test_zz_new_case():\n    assert True\n") == "allow"


@pytest.mark.parametrize(
    "addition",
    [
        "\n\nimport pytest\npytestmark = pytest.mark.skip\n",
        "\n\nimport pytest\npytest.skip(allow_module_level=True)\n",
        "\n\n@pytest.mark.xfail\ndef test_zz():\n    assert False\n",
        "\n\n@pytest.fixture(autouse=True)\ndef zz():\n    pass\n",
        "\n\nevaluate_payment_velocity = None\n",
        "\n\n__test__ = False\n",
        "\n    return\n",
    ],
)
def test_additions_that_disable_tests_are_blocked(addition: str) -> None:
    anchor = last_line()
    assert edit(anchor, anchor + addition) == "deny"


def test_changing_or_deleting_existing_test_code_is_blocked() -> None:
    anchor = last_line()
    assert edit(anchor, "") == "deny"
    assert edit("POLICY_VERSION", "RENAMED") == "deny"
    assert edit("text that is not in the file", "x") == "deny"


# ------------------------------------------------ cases that need files on disk


@pytest.fixture
def policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("scope_policy_under_test", POLICY)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src").mkdir()
    return module


def scope(policy: ModuleType, tool: str, agent: str, path: Path, **extra: str) -> str | None:
    return policy.check_scope(
        {"tool_name": tool, "agent_type": agent,
         "tool_input": {"file_path": str(path), **extra}}
    )  # fmt: skip


def test_untracked_test_files_can_be_revised(policy: ModuleType, tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    target = tmp_path / "tests" / "test_new.py"
    target.write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    assert scope(policy, "Edit", "test-engineer", target,
                 old_string="assert 1", new_string="assert 2") is None  # fmt: skip


def test_unknown_git_state_is_treated_as_tracked(
    policy: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    target = tmp_path / "tests" / "test_new.py"
    target.write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    assert scope(policy, "Edit", "test-engineer", target,
                 old_string="assert 1", new_string="assert 2")  # fmt: skip


def test_hard_link_into_scope_is_blocked(policy: ModuleType, tmp_path: Path) -> None:
    source = tmp_path / "src" / "app.py"
    source.write_text("A = 1\n", encoding="utf-8")
    os.link(source, tmp_path / "tests" / "test_link.py")
    reason = scope(policy, "Edit", "test-engineer", tmp_path / "tests" / "test_link.py",
                   old_string="A = 1", new_string="A = 2")  # fmt: skip
    assert reason and "singly linked" in reason


@pytest.mark.parametrize("linked", ["docs", "docs/inner"])
def test_symlink_out_of_scope_is_blocked(
    policy: ModuleType, tmp_path: Path, linked: str
) -> None:
    link = tmp_path / linked
    link.parent.mkdir(exist_ok=True)
    try:
        link.symlink_to(tmp_path / "src", target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create symlinks")
    assert scope(policy, "Write", "documentation-engineer", link / "a.md")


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
