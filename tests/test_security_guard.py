"""Tests for the PreToolUse security hook, run as Claude Code runs it.

Fake secrets are assembled from fragments so this file holds no literal that the
hook (or a secret scanner) would flag.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "security_guard.py"

FAKE_ANTHROPIC_KEY = "sk-" + "ant-api03-FAKE0000testkey0000"
FAKE_SSN = "123-45" + "-6789"
FAKE_FRED = "FRED_API_" + "KEY=" + "0123456789abcdef" * 2
FAKE_AWS = "AWS_SECRET_ACCESS_" + 'KEY = "' + "abcd1234/EFGH+5678" * 2 + '"'


def run_hook(stdin: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin.encode("utf-8"),
        capture_output=True,
        timeout=30,
    )


def call(tool: str, **tool_input: object) -> subprocess.CompletedProcess:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }
    return run_hook(json.dumps(payload, ensure_ascii=False))


def assert_allowed(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout == b""
    assert result.stderr == b""


def assert_blocked(result: subprocess.CompletedProcess, *expected: str) -> None:
    message = result.stderr.decode()
    assert result.returncode == 2, message
    assert "BLOCKED by FinTechCo security policy" in message
    for fragment in expected:
        assert fragment in message


@pytest.mark.parametrize(
    "path",
    [
        "src/fred_client.py",
        ".env.example",
        "C:\\repo\\.env.example",
        "src/secrets_manager.py",
    ],
)
def test_benign_read_allowed(path):
    assert_allowed(call("Read", file_path=path))


@pytest.mark.parametrize(
    "content",
    [
        "print('hello — R² café')",
        "FRED_API_KEY=your_32_character_fred_api_key",
        "FRED_API_KEY=<your-key>",
        "FRED_API_KEY=${FRED_API_KEY}",
        'FRED_API_KEY = os.environ.get("FRED_API_KEY", "")',
        'key = os.environ["AWS_SECRET_ACCESS_KEY"]',
        "AWS_SECRET_ACCESS_KEY = settings.aws_secret_access_key_v2",
        "Never hardcode AWS_SECRET_ACCESS_KEY or sk-ant-... keys; never commit .env",
        "date = '2026-10-01'",
    ],
)
def test_benign_write_allowed(content):
    assert_allowed(call("Write", file_path="notes.md", content=content))


def test_removing_a_secret_with_edit_allowed():
    assert_allowed(
        call("Edit", file_path="a.py", old_string=FAKE_SSN, new_string="REDACTED")
    )


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "pytest -v",
        "git status --short",
        "git push origin main",
        "git log --format=%H -f",
        "cat .env.example",
        "node -e 'console.log(process.env.HOME)'",
        "rm build/output.txt",
        "rm -f stale.lock",
        "Remove-Item -Recurse build",
        "docker run --rm -f Dockerfile image",
        'python -c "import secrets; print(secrets.token_hex())"',
    ],
)
def test_benign_command_allowed(tool, command):
    assert_allowed(call(tool, command=command))


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "python -m src.macro_risk_analysis",
        r".\.venv\Scripts\python.exe -m src.build_dashboard",
    ],
)
def test_pipeline_command_is_not_blocked_but_needs_approval(tool, command):
    result = call(tool, command=command)
    assert result.returncode == 0, result.stderr.decode()
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["permissionDecision"] == "ask"


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "./.env",
        "C:\\repo\\.ENV",
        ".env.local",
        ".env.example.bak",
        "secrets/api.txt",
        "C:\\repo\\secrets\\db.json",
    ],
)
@pytest.mark.parametrize("tool", ["Read", "Write", "Edit"])
def test_protected_path_blocked(tool, path):
    assert_blocked(call(tool, file_path=path), "policy")


@pytest.mark.parametrize(
    "tool_input",
    [
        {"pattern": "KEY", "path": ".env"},
        {"pattern": "KEY", "glob": ".env*"},
        {"pattern": "KEY", "path": "secrets"},
    ],
)
def test_grep_of_protected_path_blocked(tool_input):
    assert_blocked(call("Grep", **tool_input))


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "cat .env",
        'cat .e""nv',
        "Get-Content .\\.env",
        "source .env && env",
        "cp .env.example .env",
        "cat secrets/token",
        "ls secrets",
    ],
)
def test_protected_reference_in_command_blocked(tool, command):
    assert_blocked(call(tool, command=command))


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    "command",
    [
        "rm -rf build",
        "rm -fr build",
        "rm -r -f build",
        "rm --recursive --force build",
        "cd /tmp && sudo /bin/rm -Rf x",
        "rm \\\n -rf build",
        "Remove-Item -Recurse -Force build",
        "Remove-Item build -Force -Recurse",
        "remove-item -r -fo build",
        "ri -Recurse:$true -Force build",
        "git push --force",
        "git push origin main --force",
        "git push -f origin main",
        "git push --force-with-lease",
        "git -C repo push origin +main",
        'psql -c "DROP TABLE accounts;"',
        "sqlite3 db.sqlite 'drop   table t'",
    ],
)
def test_destructive_command_blocked(tool, command):
    assert_blocked(call(tool, command=command), "destructive command")


@pytest.mark.parametrize(
    "content, label",
    [
        (f'client = Anthropic(api_key="{FAKE_ANTHROPIC_KEY}")', "Anthropic API key"),
        (f"customer_ssn = '{FAKE_SSN}'", "Social Security number"),
        (FAKE_FRED, "FRED API key"),
        (f'$env:{FAKE_FRED}', "FRED API key"),
        (FAKE_AWS, "AWS secret access key"),
    ],
)
@pytest.mark.parametrize("tool, key", [("Write", "content"), ("Edit", "new_string")])
def test_hardcoded_secret_blocked_without_echo(tool, key, content, label):
    result = call(tool, **{"file_path": "a.py", key: content})
    assert_blocked(result, label)
    for secret in (FAKE_ANTHROPIC_KEY, FAKE_SSN, "0123456789abcdef", "abcd1234"):
        assert secret not in result.stderr.decode()


@pytest.mark.parametrize(
    "stdin",
    ["", "not json", "[]", "{}", '{"tool_name": "Bash", "tool_input": "rm"}'],
)
def test_uninspectable_payload_fails_closed(stdin):
    assert_blocked(run_hook(stdin), "could not be inspected")


def test_settings_register_the_hook():
    settings = json.loads(
        (ROOT / ".claude" / "settings.json").read_text(encoding="utf-8")
    )
    (entry,) = settings["hooks"]["PreToolUse"]
    matched = set(entry["matcher"].split("|"))
    assert {"Bash", "PowerShell", "Read", "Edit", "Write", "Grep"} <= matched
    assert entry["hooks"][0]["command"].endswith('security_guard.py"')
