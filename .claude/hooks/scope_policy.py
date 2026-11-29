"""File-scope governance for the FinTechCo PreToolUse guard.

Imported by ``security_guard.py``. Standard library only.

Two tiers, selected by the ``agent_type`` field Claude Code puts in the hook
payload for subagent (and ``--agent``) tool calls:

* **Governed agents** (listed in ``AGENT_POLICIES``): deny by default. Only the
  listed read tools, writes inside one approved directory, and an exact
  allowlist of shell commands get through.
* **Everyone else** (the main conversation and unlisted agents): generated data,
  datasets, operational logs and ``.git`` are protected; risky shell and git
  operations are escalated to the user.

The main-conversation shell checks are pattern matches, not a sandbox. See
``.claude/GOVERNANCE.md`` for what this cannot enforce.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import subprocess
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

    write_dir: str | None = None
    suffixes: tuple[str, ...] = ()
    excluded_dirs: tuple[str, ...] = ()
    # Restricts new file names and protects tracked test code.
    test_rules: bool = False
    pytest: bool = False
    scripts: tuple[str, ...] = ()

    @property
    def has_shell(self) -> bool:
        return self.pytest or bool(self.scripts)


AGENT_POLICIES: dict[str, AgentPolicy] = {
    "security-code-reviewer": AgentPolicy(),
    "sre-incident-triage": AgentPolicy(),
    "data-analyst": AgentPolicy(scripts=(EDA_SCRIPT,)),
    "model-validation-reviewer": AgentPolicy(scripts=(VALIDATION_SCRIPT,)),
    "test-engineer": AgentPolicy(
        write_dir="tests", suffixes=(".py",), test_rules=True, pytest=True
    ),
    "documentation-engineer": AgentPolicy(
        write_dir="docs", 
        suffixes=(".md", ".mmd", ".txt"),
        excluded_dirs=("docs/runbooks",),
    ),
    "reliability-reviewer": AgentPolicy(),
    "reliability-engineer": AgentPolicy(write_dir="docs/runbooks", suffixes=(".md",)),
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


def is_within(path: Path, directory: str) -> bool:
    """True if ``path`` is strictly inside the repository directory ``directory``.

    The directory itself is not resolved through links, so an approved directory
    replaced by a symlink to somewhere else does not widen the scope.
    """
    base = os.path.normcase(os.path.join(os.path.realpath(ROOT), *directory.split("/")))
    return os.path.normcase(str(path)).startswith(base + os.sep)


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


# ---------------------------------------------------------------- governed writes

# Names that disable or hide tests when added to a test module.
DISABLING_NAMES = frozenset({"skip", "skipif", "xfail", "importorskip", "exit"})
DISABLING_TARGETS = frozenset({"pytestmark", "__test__", "collect_ignore", "pytest_plugins"})


def _bound_names(node: ast.stmt) -> set[str]:
    """Names a statement binds in its enclosing scope."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(a.asname or a.name).split(".")[0] for a in node.names}
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = [node.target]
    return {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}


def _check_added(node: ast.stmt, existing: set[str]) -> str | None:
    """Why a newly added statement could weaken existing tests, or ``None``."""
    allowed = (
        ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
        ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign,
    )  # fmt: skip
    if not isinstance(node, allowed):
        return "only imports, definitions and new constants may be added"
    names = _bound_names(node)
    if names & (existing | DISABLING_TARGETS):
        return "added code redefines an existing name or a pytest control variable"
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not all(isinstance(t, ast.Name) for t in targets):
            return "added assignments may only create new module or class constants"
    for child in ast.walk(node):
        name = getattr(child, "attr", None) or getattr(child, "id", None)
        if name in DISABLING_NAMES:
            return "added code uses skip, xfail or exit"
        if isinstance(child, ast.alias) and child.name in DISABLING_NAMES:
            return "added code imports skip, xfail or exit"
        if isinstance(child, ast.keyword) and child.arg == "autouse":
            return "added code declares an autouse fixture in an existing test file"
    return None


def _additions_only(before: list[ast.stmt], after: list[ast.stmt]) -> str | None:
    """Require every original statement to survive, unchanged and in order."""
    existing = {name for node in before for name in _bound_names(node)}
    position = 0
    for node in after:
        original = before[position] if position < len(before) else None
        if original is not None and ast.dump(node) == ast.dump(original):
            position += 1
        elif (
            isinstance(node, ast.ClassDef)
            and isinstance(original, ast.ClassDef)
            and node.name == original.name
            and [ast.dump(n) for n in (*node.bases, *node.decorator_list, *node.keywords)]
            == [
                ast.dump(n)
                for n in (*original.bases, *original.decorator_list, *original.keywords)
            ]
        ):
            reason = _additions_only(original.body, node.body)
            if reason:
                return reason
            position += 1
        else:
            reason = _check_added(node, existing)
            if reason:
                return reason
    if position != len(before):
        return "an existing statement was changed, removed or reordered"
    return None


def is_tracked(relative: str) -> bool:
    """True if git tracks the file. Fails closed: unknown counts as tracked."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", relative],
            cwd=ROOT,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    # 1 is git's "not tracked"; anything else (including errors) is strict.
    return result.returncode != 1


def check_test_edit(path: Path, relative: str, tool_input: dict) -> str | None:
    """Edits to tracked test files may add code but not alter what is there."""
    if not is_tracked(relative):
        return None
    old = tool_input.get("old_string")
    new = tool_input.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str) or not old:
        return "the edit cannot be verified"
    before = path.read_text(encoding="utf-8-sig")
    old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    if old not in before:
        return "the edit cannot be verified: old_string is not in the file"
    count = -1 if tool_input.get("replace_all") is True else 1
    after = before.replace(old, new, count)
    try:
        reason = _additions_only(ast.parse(before).body, ast.parse(after).body)
    except (SyntaxError, ValueError):
        return "the edit would leave a test file that cannot be parsed"
    if reason:
        return f"existing tests may only be extended, not weakened ({reason})"
    return None


def check_governed_write(agent: str, tool: str, tool_input: dict) -> str | None:
    policy = AGENT_POLICIES[agent]
    if policy.write_dir is None:
        return f"{agent} is read-only"
    if tool not in ("Write", "Edit"):
        return f"{agent} may only use Write and Edit to change files"
    raw = tool_input.get("file_path")
    path = resolve_target(raw) if isinstance(raw, str) else None
    if path is None:
        return "the write target could not be verified"
    scope = f"{policy.write_dir}/**"
    if not is_within(path, policy.write_dir):
        return f"{agent} may write only inside {scope}"
    for excluded_dir in policy.excluded_dirs:
        if is_within(path, excluded_dir):
            return f"{agent} may not write inside {excluded_dir}/**"
    if path.suffix.lower() not in policy.suffixes:
        return f"{agent} may write only {', '.join(policy.suffixes)} files in {scope}"
    if path.exists():
        if not path.is_file() or path.stat().st_nlink > 1:
            return "the write target is not a plain, singly linked file"
        if tool == "Write":
            return "overwriting an existing file is not permitted; use Edit"
    if policy.test_rules:
        if not (path.name.startswith("test_") and path.suffix == ".py"):
            return "test files must be named test_*.py (conftest.py is not permitted)"
        if tool == "Edit":
            relative = relative_to_root(path)
            if relative is None:
                return "the write target could not be verified"
            return check_test_edit(path, relative, tool_input)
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
PYTEST_FLAGS = frozenset({"-q", "-v", "-vv", "-x", "-ra", "-rA", "--collect-only"})
PYTEST_VALUE_FLAG = re.compile(r"--tb=(auto|short|long|line|no)|--maxfail=\d+")
GIT_READ_FLAGS = {
    "status": frozenset({"--short", "-s", "--porcelain", "--branch"}),
    "diff": frozenset(
        {"--stat", "--name-only", "--name-status", "--staged", "--cached",
         "--no-ext-diff", "--"}
    ),  # fmt: skip
}


def _is_pytest_target(argument: str) -> bool:
    file_part, _, node = argument.partition("::")
    if node and not re.fullmatch(r"[A-Za-z0-9_.:-]+", node):
        return False
    path = resolve_target(file_part)
    return path is not None and (
        is_within(path, "tests") or relative_to_root(path) == "tests"
    )


def _pytest_arguments_ok(arguments: list[str]) -> bool:
    remaining = iter(arguments)
    for argument in remaining:
        if argument in PYTEST_FLAGS or PYTEST_VALUE_FLAG.fullmatch(argument):
            continue
        if argument == "-k":
            value = next(remaining, "-")
            if value.startswith("-"):
                return False
        elif argument == "-p":
            if next(remaining, "") != "no:cacheprovider":
                return False
        elif argument.startswith("-") or not _is_pytest_target(argument):
            return False
    return True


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

    allowed = ["git status", "git diff"]
    if policy.pytest:
        allowed.insert(0, "python -m pytest tests/...")
    allowed = [f"python -B {s}" for s in policy.scripts] + allowed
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
    if head == "pytest":
        return None if policy.pytest and _pytest_arguments_ok(rest) else refusal
    if head not in PYTHON_EXECUTABLES:
        return refusal
    if rest[:1] == ["-B"]:
        rest = rest[1:]
    if rest[:2] == ["-m", "pytest"]:
        return None if policy.pytest and _pytest_arguments_ok(rest[2:]) else refusal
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
            return check_governed_write(agent, tool, tool_input)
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
