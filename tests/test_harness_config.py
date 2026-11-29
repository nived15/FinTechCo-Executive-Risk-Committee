"""Structural checks that agents, skills, rules, routing and settings agree."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CLAUDE = ROOT / ".claude"
sys.path.insert(0, str(CLAUDE / "hooks"))
sys.dont_write_bytecode = True
import scope_policy  # noqa: E402

ROUTES = (
    ("test-engineer", "unit-test-workflow"),
    ("security-code-reviewer", "code-review-workflow"),
    ("documentation-engineer", "documentation-workflow"),
    ("data-analyst", "exploratory-data-analysis"),
    ("model-validation-reviewer", "model-validation"),
    ("sre-incident-triage", "incident-triage"),
    ("reliability-engineer", "reliability-review"),
    ("reliability-engineer", "runbook-generation"),
)
AGENTS = sorted({agent for agent, _ in ROUTES})
# exec-briefing is not listed: it has no agent and runs in the main conversation.
NEW_SKILLS = sorted({skill for _, skill in ROUTES})


def frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name}: frontmatter must start the file"
    _, header, body = text.split("---", 2)
    return yaml.safe_load(header), body


def settings() -> dict:
    return json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))


def test_every_governed_agent_exists_and_vice_versa() -> None:
    files = {p.stem for p in (CLAUDE / "agents").glob("*.md")}
    assert files == set(AGENTS) == set(scope_policy.AGENT_POLICIES)


@pytest.mark.parametrize("agent", AGENTS)
def test_agent_definition(agent: str) -> None:
    meta, body = frontmatter(CLAUDE / "agents" / f"{agent}.md")
    policy = scope_policy.AGENT_POLICIES[agent]
    tools = {t.strip() for t in meta["tools"].split(",")}
    assert meta["name"] == agent
    assert len(meta["description"]) > 80
    assert set(meta["skills"]) == {s for a, s in ROUTES if a == agent}
    # Declared tools must agree with what the hook will allow.
    assert bool({"Write", "Edit"} & tools) == (policy.write_dir is not None)
    assert bool({"Bash", "PowerShell"} & tools) == policy.has_shell
    assert not {"Agent", "NotebookEdit"} & tools
    assert re.search(r"report|output", body, re.IGNORECASE)


@pytest.mark.parametrize("skill", NEW_SKILLS)
def test_skill_definition(skill: str) -> None:
    meta, body = frontmatter(CLAUDE / "skills" / skill / "SKILL.md")
    assert meta["name"] == skill
    assert 80 < len(meta["description"]) <= 1536
    for heading in (
        "## When to activate", "## Relevant files", "## Steps",
        "## Expected output", "## Quality checks", "## File constraints",
    ):  # fmt: skip
        assert heading in body, f"{skill} lacks {heading}"


def test_existing_skill_and_commands_remain() -> None:
    assert (CLAUDE / "skills" / "exec-briefing" / "SKILL.md").is_file()
    commands = {p.stem for p in (CLAUDE / "commands").glob("*.md")}
    assert {"compliance-review", "refresh-brief", "ship-feature", "triage-incident"} <= commands


def test_exec_briefing_routes_directly_to_the_skill() -> None:
    meta, _ = frontmatter(CLAUDE / "skills" / "exec-briefing" / "SKILL.md")
    assert meta["name"] == "exec-briefing"
    for path in (CLAUDE / "agents").glob("*.md"):
        assert "exec-briefing" not in (frontmatter(path)[0].get("skills") or [])
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Invoke the\n`exec-briefing` skill with the **Skill** tool" in text
    assert not re.search(r"\| `[\w-]+` \| `exec-briefing` \|", text)


@pytest.mark.parametrize("script",[scope_policy.EDA_SCRIPT, scope_policy.VALIDATION_SCRIPT])
def test_allowlisted_scripts_exist_and_are_preapproved(script: str) -> None:
    assert (ROOT / script).is_file()
    allow = settings()["permissions"]["allow"]
    assert any(script in rule for rule in allow)


@pytest.mark.parametrize("name", ["software-development", "data-science", "sre-operations"])
def test_rules_are_path_scoped(name: str) -> None:
    meta, body = frontmatter(CLAUDE / "rules" / f"{name}.md")
    assert meta["paths"] and all(isinstance(p, str) for p in meta["paths"])
    assert "**/*" not in meta["paths"]
    assert body.strip()


@pytest.mark.parametrize(("agent", "skill"), ROUTES)
def test_claude_md_routes(agent: str, skill: str) -> None:
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert re.search(rf"\| `{agent}` \| `{skill}` \|", text)


def test_hook_registration_covers_all_tools_and_fails_closed() -> None:
    (entry,) = settings()["hooks"]["PreToolUse"]
    for tool in ("Write", "NotebookEdit", "Agent", "Skill", "mcp__x__y"):
        assert re.search(entry["matcher"], tool)
    assert entry["hooks"][0]["onFailure"] == "block"


def test_permission_rules() -> None:
    permissions = settings()["permissions"]
    for rule in (
        "Edit(/data/cache/**)", "Edit(/data/internal/**)", "Edit(/data/processed/**)",
        "Edit(/dashboard/**)", "Edit(/ops/*.log)", "Read(.env)", "Bash(rm -rf *)",
    ):  # fmt: skip
        assert rule in permissions["deny"]
    for rule in (
        "Edit(/src/**)", "Edit(/.claude/**)", "Edit(/CLAUDE.md)",
        "Bash(git push *)", "Bash(git commit *)",
    ):  # fmt: skip
        assert rule in permissions["ask"]
    # Approved write directories are neither denied nor pre-approved.
    assert not any(
        r.startswith(("Edit(/tests", "Edit(/docs"))
        for group in permissions.values()
        for r in group
    )
