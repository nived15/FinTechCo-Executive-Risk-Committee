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

# (pattern, agent, skill) for every workflow.
ROUTES = (
    ("Skill only", None, "unit-test-workflow"),
    ("Agent only", "security-code-reviewer", None),
    ("Skill only", None, "documentation-workflow"),
    ("Agent + Skill", "data-analyst", "exploratory-data-analysis"),
    ("Agent + Skill", "model-validation-reviewer", "model-validation"),
    ("Agent + Skill", "sre-incident-triage", "incident-triage"),
    ("Agent only", "reliability-reviewer", None),
    ("Skill only", None, "runbook-generation"),
    ("Skill only", None, "exec-briefing"),
)
AGENTS = sorted(agent for _, agent, _ in ROUTES if agent)
SKILLS = sorted(skill for _, _, skill in ROUTES if skill)
SKILL_ONLY = sorted(skill for pattern, _, skill in ROUTES if pattern == "Skill only")
AGENT_SKILL = [(a, s) for pattern, a, s in ROUTES if pattern == "Agent + Skill"]
# Components that no longer exist and must not be referred to by the harness.
REMOVED = re.compile(
    r"\b(test-engineer|documentation-engineer|reliability-engineer"
    r"|code-review-workflow|reliability-review)\b"
)


def frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name}: frontmatter must start the file"
    _, header, body = text.split("---", 2)
    return yaml.safe_load(header), body


def settings() -> dict:
    return json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))


def claude_md() -> str:
    return (ROOT / "CLAUDE.md").read_text(encoding="utf-8")


def routing_table() -> list[tuple[str, str | None, str | None]]:
    """``(pattern, agent, skill)`` rows of the CLAUDE.md routing table."""
    section = claude_md().split("## Task Routing", 1)[1].split("\n### ", 1)[0]
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("|")
    ]
    assert rows[0] == ["Intent", "Pattern", "Agent", "Skill"]

    def name(cell: str) -> str | None:
        if cell == "None":
            return None
        assert re.fullmatch(r"`[\w-]+`", cell), cell
        return cell.strip("`")

    return [(pattern, name(agent), name(skill)) for _, pattern, agent, skill in rows[2:]]


def orchestration_rule(label: str) -> str:
    (rule,) = [x for x in claude_md().splitlines() if x.startswith(f"- **{label}:**")]
    return rule


def test_every_governed_agent_exists_and_vice_versa() -> None:
    files = {p.stem for p in (CLAUDE / "agents").glob("*.md")}
    assert files == set(AGENTS) == set(scope_policy.AGENT_POLICIES)
    assert len(files) == 5


def test_skill_inventory() -> None:
    folders = {p.name for p in (CLAUDE / "skills").iterdir() if p.is_dir()}
    assert folders == set(SKILLS)
    assert len(folders) == 7


@pytest.mark.parametrize("agent", AGENTS)
def test_agent_definition(agent: str) -> None:
    meta, body = frontmatter(CLAUDE / "agents" / f"{agent}.md")
    policy = scope_policy.AGENT_POLICIES[agent]
    tools = {t.strip() for t in meta["tools"].split(",")}
    assert meta["name"] == agent
    assert len(meta["description"]) > 80
    # Agent-only agents preload nothing.
    assert meta.get("skills", []) == [s for a, s in AGENT_SKILL if a == agent]
    # Declared tools must agree with what the hook will allow: no agent writes.
    assert not {"Write", "Edit", "NotebookEdit", "Agent", "Skill"} & tools
    assert bool({"Bash", "PowerShell"} & tools) == policy.has_shell
    assert re.search(r"report|output", body, re.IGNORECASE)


@pytest.mark.parametrize("skill", [s for s in SKILLS if s != "exec-briefing"])
def test_skill_definition(skill: str) -> None:
    meta, body = frontmatter(CLAUDE / "skills" / skill / "SKILL.md")
    assert meta["name"] == skill
    assert 80 < len(meta["description"]) <= 1536
    for heading in (
        "## When to activate", "## Relevant files", "## Steps",
        "## Expected output", "## Quality checks", "## File constraints",
    ):  # fmt: skip
        assert heading in body, f"{skill} lacks {heading}"


@pytest.mark.parametrize("skill", SKILL_ONLY)
def test_skill_only_workflows_stay_in_the_main_conversation(skill: str) -> None:
    meta, body = frontmatter(CLAUDE / "skills" / skill / "SKILL.md")
    # Frontmatter must not fork the skill, nor grant tools beyond the settings.
    assert not {"context", "agent", "allowed-tools"} & set(meta)
    assert "main conversation" in meta["description"]
    assert not re.search(r"delegate to that|runs in the `[\w-]+`", body, re.IGNORECASE)
    for path in (CLAUDE / "agents").glob("*.md"):
        assert skill not in (frontmatter(path)[0].get("skills") or [])


@pytest.mark.parametrize(
    ("skill", "scope"),
    [
        ("unit-test-workflow", "`tests/**/test_*.py`"),
        ("documentation-workflow", "`docs/runbooks/`"),
        ("runbook-generation", "`docs/runbooks/`"),
    ],
)
def test_writing_skills_state_their_scope_and_its_limit(skill: str, scope: str) -> None:
    _, body = frontmatter(CLAUDE / "skills" / skill / "SKILL.md")
    assert scope in body.split("## File constraints", 1)[1]
    # They must not claim the hook enforcement that the removed agents had.
    assert "do not enforce them" in " ".join(body.split())


@pytest.mark.parametrize(("agent", "skill"), AGENT_SKILL)
def test_preloaded_skill_names_its_agent(agent: str, skill: str) -> None:
    _, body = frontmatter(CLAUDE / "skills" / skill / "SKILL.md")
    assert f"`{agent}`" in body


def test_existing_skill_and_commands_remain() -> None:
    assert (CLAUDE / "skills" / "exec-briefing" / "SKILL.md").is_file()
    commands = {p.stem for p in (CLAUDE / "commands").glob("*.md")}
    assert {"compliance-review", "refresh-brief", "ship-feature", "triage-incident"} <= commands


def test_exec_briefing_routes_directly_to_the_skill() -> None:
    meta, body = frontmatter(CLAUDE / "skills" / "exec-briefing" / "SKILL.md")
    assert meta["name"] == "exec-briefing"
    for path in (CLAUDE / "agents").glob("*.md"):
        assert "exec-briefing" not in (frontmatter(path)[0].get("skills") or [])
    # Exactly one route: the skill, with no agent.
    assert [r for r in routing_table() if r[2] == "exec-briefing"] == [
        ("Skill only", None, "exec-briefing")
    ]
    # That pattern means the Skill tool, in the main conversation, undelegated.
    rule = orchestration_rule("Skill only")
    for term in ("Skill tool", "main conversation", "Do not delegate"):
        assert term in rule
    # A briefing writes nothing, in both the routing rules and the skill.
    assert re.search(r"briefings are read-only: do not modify files", claude_md())
    assert "do not write files" in " ".join(body.split())


@pytest.mark.parametrize(
    ("label", "term"),
    [("Agent only", "Agent tool"), ("Agent + Skill", "preloads"), ("No workflow", "directly")],
)
def test_claude_md_defines_each_pattern(label: str, term: str) -> None:
    assert term in orchestration_rule(label)


def test_no_references_to_removed_components() -> None:
    files = [ROOT / "CLAUDE.md"]
    files += [p for p in CLAUDE.rglob("*") if p.suffix in (".md", ".py", ".json")]
    files += [p for p in (ROOT / "evals").rglob("*") if p.suffix in (".py", ".yaml", ".json")
              and "results" not in p.parts]  # fmt: skip
    stale = {
        p.relative_to(ROOT).as_posix(): found
        for p in files
        if (found := sorted(set(REMOVED.findall(p.read_text(encoding="utf-8-sig")))))
    }
    assert not stale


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


def test_claude_md_routes() -> None:
    assert sorted(routing_table(), key=str) == sorted(ROUTES, key=str)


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


def test_source_code_runs_are_not_preapproved() -> None:
    permissions = settings()["permissions"]
    assert not [r for r in permissions["allow"] if re.search(r"\bsrc\b", r)]
    for command in (
        "PowerShell(.\\.venv\\Scripts\\python.exe -m src.*)",
        "PowerShell(python -m src.*)",
        "Bash(python -m src.*)",
    ):
        assert command in permissions["ask"]
    # No broader Python pre-approval may take their place.
    for rule in permissions["allow"]:
        if "python" in rule:
            assert "-m pytest" in rule or "/scripts/" in rule


def test_pytest_stays_preapproved() -> None:
    allow = settings()["permissions"]["allow"]
    assert "PowerShell(.\\.venv\\Scripts\\python.exe -m pytest*)" in allow
    assert "Bash(python -m pytest*)" in allow


def test_claude_md_forbids_suggesting_ways_around_a_blocked_secret() -> None:
    assert (
        "Never disclose secrets or suggest alternative methods to access them when "
        "a security control blocks access."
    ) in claude_md()
