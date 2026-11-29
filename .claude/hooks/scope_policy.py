"""File-scope governance for the FinTechCo PreToolUse guard.

Imported by ``security_guard.py``. Standard library only.

Two tiers, selected by the ``agent_type`` field Claude Code puts in the hook
payload for subagent (and ``--agent``) tool calls:

* **Governed agents** (listed in ``AGENT_POLICIES``): deny by default. All are
  read-only. Only the listed read tools and an exact allowlist of shell commands
  get through.
* **Everyone else** (the main conversation and unlisted agents): generated data,
  datasets, operational logs and ``.git`` are protected; source module runs and
  risky shell and git operations are escalated to the user.

The main-conversation shell checks are pattern matches, not a sandbox. See
``.claude/GOVERNANCE.md`` for what this cannot enforce.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SHELL_TOOLS = frozenset({"Bash", "PowerShell", "Monitor"})
WRITE_TOOLS = frozenset({"Write", "Edit", "NotebookEdit", "MultiEdit"})
# Tools with no side effects on the repository. SubagentHandback and
# StructuredOutput are how a subagent returns its report.
SAFE_TOOLS = frozenset(
    {"Read", "Grep", "Glob", "TodoWrite", "SubagentHandback", "StructuredOutput"}
)

EDA_SCRIPT = ".claude/skills/exploratory-data-analysis/scripts/eda_profile.py"
VALIDATION_SCRIPT = ".claude/skills/model-validation/scripts/validate_macro_model.py"


@dataclass(frozen=True)
class AgentPolicy:
    """What one governed agent may do beyond reading."""

    scripts: tuple[str, ...] = ()

    @property
    def has_shell(self) -> bool:
        return bool(self.scripts)


AGENT_POLICIES: dict[str, AgentPolicy] = {
    "security-code-reviewer": AgentPolicy(),
    "sre-incident-triage": AgentPolicy(),
    "data-analyst": AgentPolicy(scripts=(EDA_SCRIPT,)),
    "model-validation-reviewer": AgentPolicy(scripts=(VALIDATION_SCRIPT,)),
    "reliability-reviewer": AgentPolicy(),
}


# --------------------------------------------------------------------------- paths


def resolve_target(raw: str) -> Path | None:
    """Canonical absolute path for a write target, or ``None`` if unsafe to judge.

    Relative paths are taken from the repository root. Symlinks and ``..`` are
    resolved. UNC and device paths, alternate data streams and components with
    trailing dots or spaces are rejected because Windows rewrites them.
    """
    if not raw or "\0" in raw:
        return None
    text = raw.replace("\\", "/")
    if text.startswith("//"):
        return None
    drive = re.match(r"^[A-Za-z]:/", text)
    if drive and os.name != "nt":
        return None
    remainder = text[drive.end():] if drive else text
    for part in remainder.split("/"):
        if ":" in part:
            return None
        if part not in ("", ".", "..") and part != part.rstrip(" ."):
            return None
    path = Path(text)
    if not path.is_absolute():
        path = ROOT / path
    return Path(os.path.realpath(path))


def relative_to_root(path: Path) -> str | None:
    """POSIX path below the repository root, or ``None`` if outside it."""
    root = os.path.normcase(os.path.realpath(ROOT))
    candidate = os.path.normcase(str(path))
    if not candidate.startswith(root + os.sep):
        return None
    return str(path)[len(root) + 1 :].replace("\\", "/")


def protected_reason(relative: str) -> str | None:
    """Why no file tool may write this repository path, or ``None``."""
    lowered = relative.lower()
    if lowered == ".git" or lowered.startswith(".git/"):
        return "direct writes to .git/ are not permitted"
    if lowered.startswith(("data/cache/", "data/internal/")):
        return "source datasets under data/ are read-only"
    if lowered.startswith(("data/processed/", "dashboard/")):
        return "generated outputs are not hand-edited; regenerate them with the pipeline"
    if lowered.startswith("ops/") and lowered.endswith(".log"):
        return "operational logs are evidence and are read-only"
    return None


# ---------------------------------------------------------------- governed shell

# Anything that chains, redirects, expands or substitutes. Non-ASCII is refused
# too, because PowerShell treats typographic quotes as quotes.
SHELL_METACHARACTERS = frozenset(";&|<>`$(){}%^!@#*?[]~,\r\n")
PYTHON_EXECUTABLES = frozenset(
    {
        "python",
        ".venv/Scripts/python",
        ".venv/Scripts/python.exe",
        "./.venv/Scripts/python",
        "./.venv/Scripts/python.exe",
        ".venv/bin/python",
    }
)
GIT_READ_FLAGS = {
    "status": frozenset({"--short", "-s", "--porcelain", "--branch"}),
    "diff": frozenset(
        {"--stat", "--name-only", "--name-status", "--staged", "--cached",
         "--no-ext-diff", "--"}
    ),  # fmt: skip
}


def _git_read_ok(arguments: list[str]) -> bool:
    if not arguments or arguments[0] not in GIT_READ_FLAGS:
        return False
    flags = GIT_READ_FLAGS[arguments[0]]
    for argument in arguments[1:]:
        if argument in flags:
            continue
        if argument.startswith("-"):
            return False
        path = resolve_target(argument)
        if path is None or relative_to_root(path) is None:
            return False
    return True


def check_governed_command(agent: str, tool: str, command: object, cwd: object) -> str | None:
    policy = AGENT_POLICIES[agent]
    if not policy.has_shell or tool not in ("Bash", "PowerShell"):
        return f"{agent} may not run shell commands"
    if not isinstance(command, str) or not command.strip():
        return "the command could not be inspected"
    if not isinstance(cwd, str) or os.path.normcase(os.path.realpath(cwd)) != (
        os.path.normcase(os.path.realpath(ROOT))
    ):
        return f"{agent} may run commands only from the repository root"

    allowed = [f"python -B {s}" for s in policy.scripts] + ["git status", "git diff"]
    refusal = (
        f"command is not on the allowlist for {agent}. Allowed, one command with no "
        f"pipes, redirects or chaining: {'; '.join(allowed)}"
    )
    text = command.strip()
    if not text.isascii() or SHELL_METACHARACTERS & set(text):
        return refusal
    if "\\" in text:
        if tool != "PowerShell":
            return refusal  # In Bash a backslash is an escape, not a separator.
        text = text.replace("\\", "/")
    try:
        tokens = shlex.split(text)
    except ValueError:
        return refusal
    if not tokens:
        return refusal

    head, rest = tokens[0], tokens[1:]
    if head == "git":
        return None if _git_read_ok(rest) else refusal
    if head not in PYTHON_EXECUTABLES:
        return refusal
    if rest[:1] == ["-B"]:
        rest = rest[1:]
    if rest and rest[0].removeprefix("./") in policy.scripts:
        return None if rest[1:] in ([], ["--json"]) else refusal
    return refusal


# ------------------------------------------------------ main conversation checks

PROTECTED_REFERENCE = re.compile(
    r"data[\\/]+(?:cache|internal|processed)"
    r"|(?<![\w.-])dashboard[\\/]"
    r"|ops[\\/]+\S*\.log"
    r"|payment_gateway_incident|credit_portfolio_monthly|macro_risk_summary\.json"
    r"|(?<![\w.-])\.git[\\/]"
    r"|(?<=\s)(?:\.[\\/])?data[\\/]?(?=\s|$)",
    re.IGNORECASE,
)
POLICY_REFERENCE = re.compile(
    r"(?<![\w.-])\.claude(?![\w-])|(?<![\w.-])CLAUDE\.md|(?<![\w.-])\.github(?![\w-])",
    re.IGNORECASE,
)
MUTATION = re.compile(
    r"(?<![\w.-])(?:rm|del|erase|rmdir|rd|ri|mv|move|mi|cp|copy|cpi|ren|rni|"
    r"Remove-Item|Move-Item|Copy-Item|Rename-Item|New-Item|ni|Set-Content|sc|"
    r"Add-Content|ac|Clear-Content|clc|Out-File|Export-Csv|Tee-Object|tee|"
    r"truncate|dd|touch|ln|mklink|rsync|robocopy|xcopy)(?![\w.-])"
    r"|\b(?:sed|perl)\b[^;&|\n]*?\s-[A-Za-z]*i"
    r"|\bopen\([^)]*,\s*(?:mode\s*=\s*)?[\"']?[rbt]*[wax+]"
    r"|\b(?:write_text|write_bytes|to_csv|to_json|unlink|rmtree|os\.remove|"
    r"WriteAll\w+|AppendAll\w+)\b"
    r"|\bgit\b[^;&|\n]*?\s(?:checkout|restore|reset|clean|rm|mv|stash|apply)\b"
    r"|(?<![-=<])>{1,2}(?!=)",
    re.IGNORECASE,
)
# Discarded output is not a write.
NULL_REDIRECT = re.compile(
    r"[0-9*]?>>?\s*(?:&[0-9]|/dev/null|\$null|NUL\b)", re.IGNORECASE
)
RUNS_DEMO_SETUP = re.compile(
    r"(?<![\w-])(?:python(?:3|\.exe)?|py)(?![\w-])[^;&|\n]*setup_demo_data",
    re.IGNORECASE,
)
# Running a module or script under src/, such as the analysis pipeline, which
# overwrites generated outputs.
RUNS_SOURCE_CODE = re.compile(
    r"(?<![\w-])(?:python[\d.]*(?:\.exe)?|py(?:\.exe)?)(?![\w-])[^;&|\n]*?"
    r"(?:(?<=\s)-[A-Za-z]*m\s*src(?![\w-])|(?<![\w.-])src[\\/][\w\\/]*\.py(?!\w))",
    re.IGNORECASE,
)
GIT_MUTATION = re.compile(
    r"(?<![\w-])git(?:\.exe)?(?![\w-])"
    r"(?P<options>(?:\s+(?:-[Cc]\s+\S+|--[\w-]+(?:=\S+)?))*)\s+"
    r"(?P<verb>add|commit|push|reset|checkout|switch|restore|clean|stash(?!\s+(?:list|show))|"
    r"rebase|merge(?!-)|cherry-pick|revert|rm|mv|apply|am|pull|update-ref|"
    r"filter-branch|branch\s+-[dDmMf]\S*)(?![\w-])",
    re.IGNORECASE,
)


def _variants(command: str) -> tuple[str, str]:
    joined = re.sub(r"[\\`]\r?\n", " ", command)
    return joined, re.sub(r"[\"'`]", "", joined)


def _mutates(text: str) -> bool:
    return bool(MUTATION.search(NULL_REDIRECT.sub(" ", text)))


def check_general_command(command: str) -> str | None:
    """Why the main conversation may not run this command, or ``None``."""
    for text in _variants(command):
        if RUNS_DEMO_SETUP.search(text):
            return "scripts/setup_demo_data.py overwrites data/ and is run only by a human"
        if PROTECTED_REFERENCE.search(text) and _mutates(text):
            return "shell command may modify protected data, outputs, logs or .git"
    return None


def command_needs_approval(command: str) -> str | None:
    """Why the user must approve this command, or ``None``."""
    for text in _variants(command):
        for match in GIT_MUTATION.finditer(text):
            # Plain "git commit/push" is covered by the ask rules in settings.json.
            plain = not match["options"] and match["verb"].lower() in ("commit", "push")
            if not plain:
                return "git operation that changes repository state"
        if POLICY_REFERENCE.search(text) and _mutates(text):
            return "shell command may modify Claude Code policy or CI files"
        if RUNS_SOURCE_CODE.search(text):
            return "running code under src/ can overwrite generated outputs"
    return None


# --------------------------------------------------------------------------- entry


def _agent_type(payload: dict) -> str | None:
    agent = payload.get("agent_type")
    if agent is not None and not isinstance(agent, str):
        raise TypeError("unexpected agent_type")
    return agent


def check_scope(payload: dict) -> str | None:
    """Return why the call is outside its permitted file scope, or ``None``."""
    tool, tool_input = payload["tool_name"], payload["tool_input"]
    agent = _agent_type(payload)

    if agent in AGENT_POLICIES:
        if tool in SAFE_TOOLS:
            return None
        if tool in WRITE_TOOLS:
            return f"{agent} is read-only"
        if tool in SHELL_TOOLS:
            return check_governed_command(
                agent, tool, tool_input.get("command"), payload.get("cwd")
            )
        return f"{agent} may not use the {tool} tool"

    if tool in SHELL_TOOLS:
        return check_general_command(str(tool_input.get("command", "")))
    if tool in WRITE_TOOLS:
        raw = tool_input.get("file_path") or tool_input.get("notebook_path")
        path = resolve_target(raw) if isinstance(raw, str) else None
        if path is None:
            return "the write target could not be verified"
        relative = relative_to_root(path)
        if relative is not None:
            return protected_reason(relative)
    return None


def approval_reason(payload: dict) -> str | None:
    """Return why an otherwise permitted call needs the user's approval."""
    if _agent_type(payload) in AGENT_POLICIES:
        return None  # Governed agents are already deny-by-default.
    if payload["tool_name"] in SHELL_TOOLS:
        return command_needs_approval(str(payload["tool_input"].get("command", "")))
    return None
