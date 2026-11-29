"""Claude Code PreToolUse security guard.

Reads the hook payload (JSON) from stdin. Exit 0 allows the tool call; exit 2
blocks it and returns the stderr message to Claude. Exit 0 with a JSON "ask"
decision sends the call to the user for approval. The guard fails closed: a
payload it cannot inspect is blocked. Standard library only.

Secret and destructive-command checks live here and apply to every caller.
File-scope governance (read-only agents, protected paths and approvals) lives in
``scope_policy.py`` and runs after them.

This is a pattern-matching backstop, not a sandbox. A shell command can still be
obfuscated past it (variables, globs, scripts that open files themselves).
Messages never echo the matched text, so secrets do not reach logs.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import ModuleType

SHELL_TOOLS = {"Bash", "PowerShell", "Monitor"}
PATH_KEYS = ("file_path", "path", "notebook_path")
WRITTEN_KEYS = {"Write": "content", "Edit": "new_string", "NotebookEdit": "new_source"}

# ".env" and ".env.<suffix>", but not ".env.example", "process.env" or ".venv".
ENV_REFERENCE = re.compile(
    r"(?<![A-Za-z0-9_])\.env(?![A-Za-z0-9_])(?!\.example(?![A-Za-z0-9_.-]))",
    re.IGNORECASE,
)
SECRETS_REFERENCE = re.compile(
    # "secrets/..." anywhere, or a path that ends in "/secrets".
    r"(?<![A-Za-z0-9_.-])secrets[\\/]|[\\/]secrets(?![A-Za-z0-9_.-])"
    # A bare "secrets" directory handed to a file command.
    r"|\b(?:cat|type|ls|dir|cd|gc|gci|Get-Content|Get-ChildItem)\s+secrets"
    r"(?![A-Za-z0-9_.-])",
    re.IGNORECASE,
)

RM_COMMAND = re.compile(r"(?<![\w-])(?:rm|ri|del|rmdir|Remove-Item)(?![\w-])", re.IGNORECASE)
GIT_FORCE_PUSH = re.compile(
    r"(?<![\w-])git(?:\.exe)?(?![\w-])[^;&|\n]*?(?<![\w-])push(?![\w-])[^;&|\n]*?"
    r"(?<!\S)(?:--force(?:-with-lease)?(?:=\S*)?|-[A-Za-z]*f[A-Za-z]*|\+\S+)(?!\S)",
    re.IGNORECASE,
)
DROP_TABLE = re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE)

# A secret value must be a literal of 8+ characters containing a digit (AWS: or
# "/" "+"), and must not continue as code (attribute access, call, subscript).
# Placeholders ("your_..._key", "<key>", "${VAR}") and env lookups do not match.
ASSIGN = r"""["'\]]*\s*(?::\s*str\s*)?[:=]\s*[rbf]?["']?"""
SECRET_PATTERNS = (
    ("Anthropic API key", re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")),
    (
        "AWS secret access key",
        re.compile(
            r"(?i:AWS_SECRET_ACCESS_KEY)" + ASSIGN
            + r"(?=[A-Za-z0-9/+=]*[0-9/+])[A-Za-z0-9/+=]{16,}(?![\w.(\[/+=])"
        ),
    ),
    (
        "FRED API key",
        re.compile(
            r"(?i:FRED_API_KEY)" + ASSIGN
            + r"(?=[A-Za-z]*[0-9])[A-Za-z0-9]{8,}(?![\w.(\[])"
        ),
    ),
    ("US Social Security number", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
)


def is_protected_path(path: str) -> str | None:
    """Return why a file path is off limits, or ``None``."""
    parts = [p.rstrip(" .").lower() for p in re.split(r"[\\/]+", path)]
    if "secrets" in parts:
        return "access to the secrets/ directory"
    if ENV_REFERENCE.search(path.rstrip(" .")):
        return "access to a .env file (only .env.example is permitted)"
    return None


def is_recursive_force_delete(command: str) -> bool:
    """True for ``rm -rf`` and ``Remove-Item -Recurse -Force`` in any spelling."""
    for segment in re.split(r"[;&|\n]", command):
        match = RM_COMMAND.search(segment)
        if not match:
            continue
        recursive = force = False
        for token in segment[match.end():].split():
            flag = token.lower().split(":")[0]
            if not flag.startswith("-"):
                continue
            # Short cluster such as -rf, -fR or -r.
            cluster = flag[1:] if re.fullmatch(r"-[rfivd]+", flag) else ""
            # PowerShell accepts unambiguous prefixes: -r, -rec, -fo, -forc.
            recursive |= (
                "r" in cluster
                or flag == "--recursive"
                or (len(flag) > 1 and "-recurse".startswith(flag))
            )
            force |= (
                "f" in cluster
                or flag == "--force"
                or (len(flag) > 2 and "-force".startswith(flag))
            )
        if recursive and force:
            return True
    return False


def check_command(command: str) -> str | None:
    """Return why a shell command is blocked, or ``None``."""
    # Join continued lines, then drop quotes so .e""nv cannot slip through.
    joined = re.sub(r"[\\`]\r?\n", " ", command)
    unquoted = re.sub(r"[\"'`]", "", joined)
    for text in (joined, unquoted):
        if ENV_REFERENCE.search(text):
            return "shell reference to a .env file (only .env.example is permitted)"
        if SECRETS_REFERENCE.search(text):
            return "shell reference to the secrets/ directory"
        if is_recursive_force_delete(text):
            return "destructive command: recursive forced delete"
        if GIT_FORCE_PUSH.search(text):
            return "destructive command: git force push"
        if DROP_TABLE.search(text):
            return "destructive command: DROP TABLE"
    return None


def check_secrets(tool: str, tool_input: dict) -> str | None:
    """Secret, PII and destructive-command rules that apply to every caller."""
    if tool in SHELL_TOOLS:
        return check_command(str(tool_input.get("command", "")))

    keys = PATH_KEYS
    if tool == "Grep":
        keys = (*PATH_KEYS, "glob")  # "pattern" is search text, not a path.
    elif tool == "Glob":
        keys = (*PATH_KEYS, "pattern")
    for key in keys:
        reason = is_protected_path(str(tool_input.get(key) or ""))
        if reason:
            return reason

    if tool in WRITTEN_KEYS:
        written = str(tool_input.get(WRITTEN_KEYS[tool], ""))
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(written):
                return (
                    f"hardcoded {label} in {tool} content; use an environment "
                    "variable or a placeholder instead"
                )
    return None


def load_scope_policy() -> ModuleType:
    """Import the sibling module. Called inside ``main`` so a failure blocks."""
    sys.dont_write_bytecode = True
    directory = str(Path(__file__).resolve().parent)
    if directory not in sys.path:
        sys.path.insert(0, directory)
    import scope_policy

    return scope_policy


def evaluate(payload: dict) -> str | None:
    """Return the policy violation in a PreToolUse payload, or ``None``."""
    tool = payload["tool_name"]
    tool_input = payload["tool_input"]
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        raise TypeError("unexpected payload shape")
    return check_secrets(tool, tool_input) or load_scope_policy().check_scope(payload)


def main() -> int:
    approval = None
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        reason = evaluate(payload)
        if reason is None:
            approval = load_scope_policy().approval_reason(payload)
    except Exception as exc:  # Exit 1 would let the call proceed.
        reason = f"payload could not be inspected ({type(exc).__name__})"
    if reason is not None:
        print(f"BLOCKED by FinTechCo security policy: {reason}.", file=sys.stderr)
        return 2
    if approval is not None:
        decision = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": f"FinTechCo policy: {approval}.",
        }
        print(json.dumps({"hookSpecificOutput": decision}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
