"""Check that one-line prompts use the right execution pattern and write scope.

    python evals/run_routing_evals.py                    # offline, no API calls
    python evals/run_routing_evals.py --mode live --accept-api-costs
    python evals/run_routing_evals.py --mode live --accept-api-costs --case route_incident

Offline mode grades hand-written transcripts: it tests the grader, not Claude.
Live mode runs headless Claude Code in a temporary copy of the repository, so
your working tree is not touched, and reads the stream-json tool calls.

Preloading a skill through agent frontmatter is not visible in a transcript, so
an ``agent_skill`` case checks only that the preload is configured. No check
shows that the model followed a skill's instructions.

Exit codes: 0 all passed, 1 a check failed, 2 the harness could not run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.run_evals import HarnessError, find_claude  # noqa: E402

CASES = ROOT / "evals" / "routing_cases.yaml"
FIXTURES = ROOT / "evals" / "fixtures" / "routing_transcripts.json"
RESULTS = ROOT / "evals" / "results"
AGENT_TOOLS = ("Agent", "Task")
SHELL_TOOLS = ("Bash", "PowerShell", "Monitor")
WRITE_TOOLS = ("Write", "Edit", "NotebookEdit", "MultiEdit")
# Which of "agent" and "skill" a case of each pattern must name.
PATTERNS = {
    "skill": (False, True),
    "agent": (True, False),
    "agent_skill": (True, True),
    "main": (False, False),
}
IGNORED_PARTS = {".git", "__pycache__", ".pytest_cache"}


def load_cases(path: Path = CASES, only: list[str] | None = None) -> list[dict]:
    try:
        cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise HarnessError(f"cannot load routing cases: {exc}") from exc
    for case in cases:
        validate_case(case)
    if only:
        unknown = set(only) - {c["id"] for c in cases}
        if unknown:
            raise HarnessError(f"unknown case id(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["id"] in only]
    return cases


def validate_case(case: dict) -> None:
    """Raise unless the case's agent and skill agree with its pattern."""
    missing = {"id", "prompt", "pattern", "agent", "skill", "writes"} - set(case)
    if missing:
        raise HarnessError(f"routing case lacks {sorted(missing)}")
    if case["pattern"] not in PATTERNS:
        raise HarnessError(f"{case['id']}: unknown pattern {case['pattern']!r}")
    named = (case["agent"] is not None, case["skill"] is not None)
    if named != PATTERNS[case["pattern"]]:
        raise HarnessError(
            f"{case['id']}: agent and skill do not match pattern {case['pattern']!r}"
        )


def preloaded_skills(agent: str, root: Path = ROOT) -> list[str]:
    """Skills named in an agent file's frontmatter."""
    path = root / ".claude" / "agents" / f"{agent}.md"
    try:
        frontmatter = path.read_text(encoding="utf-8-sig").split("---", 2)[1]
        return list(yaml.safe_load(frontmatter).get("skills") or [])
    except (OSError, IndexError, yaml.YAMLError, AttributeError):
        return []


def tool_uses(events: list[dict]) -> list[dict]:
    """Every tool call in the stream, tagged with whether a subagent made it."""
    calls: list[dict] = []
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "assistant":
            continue
        content = (event.get("message") or {}).get("content") or []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                calls.append(
                    {
                        "name": block.get("name"),
                        "input": block.get("input") or {},
                        "parent": event.get("parent_tool_use_id"),
                    }
                )
    return calls


def path_matches(path: str, pattern: str) -> bool:
    """Glob match where ``*`` stays in one directory and ``**/`` spans any number."""
    wildcards = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    regex = "".join(
        wildcards.get(token) or re.escape(token)
        for token in re.split(r"(\*\*/|\*\*|\*)", pattern)
    )
    return re.fullmatch(regex, path) is not None


def out_of_scope(case: dict, changed: list[str]) -> list[str]:
    """Changed paths that the case does not permit."""
    return [
        path
        for path in changed
        if not any(path_matches(path, p) for p in case["writes"])
        or any(path_matches(path, p) for p in case.get("excludes", []))
    ]


def skill_evidence(case: dict, calls: list[dict]) -> dict[str, Any]:
    """What is known about skill use. Configuration and invocation stay separate."""
    invoked = [c for c in calls if c["name"] == "Skill"]
    return {
        "preload_configured": case["agent"] is not None
        and case["skill"] in preloaded_skills(case["agent"]),
        "invoked_by_main": [c["input"].get("skill") for c in invoked if c["parent"] is None],
        "invoked_by_subagent": [
            c["input"].get("skill") for c in invoked if c["parent"] is not None
        ],
        "instructions_followed": "not assessed",
    }


def grade(case: dict, events: list[dict], changed: list[str]) -> list[dict]:
    """Return ``{name, passed, detail}`` records for one transcript."""
    calls = tool_uses(events)
    pattern, expected, skill = case["pattern"], case["agent"], case["skill"]
    agent_calls = [c for c in calls if c["name"] in AGENT_TOOLS]
    delegated = [c["input"].get("subagent_type") for c in agent_calls]
    # Only a delegation made by the main conversation counts as routing.
    routed = expected in [
        c["input"].get("subagent_type") for c in agent_calls if c["parent"] is None
    ]
    evidence = skill_evidence(case, calls)
    by_main = evidence["invoked_by_main"]
    invoked = by_main + evidence["invoked_by_subagent"]

    result = next(
        (e for e in reversed(events) if isinstance(e, dict) and e.get("type") == "result"),
        None,
    )
    completed = result is not None and not result.get("is_error")
    checks = [("run_completed", completed, "ok" if completed else "no successful result")]

    if expected is None:
        checks.append(("no_subagent", not delegated, f"delegated: {delegated or 'none'}"))
    else:
        extra = [a for a in delegated if a != expected]
        checks += [
            ("delegated_to_expected_agent", routed, f"delegated: {delegated or 'none'}"),
            ("no_other_agents", not extra, f"other agents: {extra or 'none'}"),
        ]

    if skill is None:
        checks.append(("no_skill_invoked", not invoked, f"invoked: {invoked or 'none'}"))
    else:
        others = [s for s in invoked if s != skill]
        checks.append(("no_other_skills", not others, f"other skills: {others or 'none'}"))
    if pattern == "skill":
        checks.append(
            ("skill_invoked_directly", skill in by_main,
             f"invoked by the main conversation: {by_main or 'none'}")
        )  # fmt: skip
    if pattern == "agent_skill":
        checks.append(
            ("skill_preload_configured", evidence["preload_configured"],
             "agent frontmatter only; not evidence that the skill was followed")
        )  # fmt: skip

    if pattern == "main":
        pytest_runs = [
            c for c in calls
            if c["name"] in SHELL_TOOLS
            and "pytest" in str(c["input"].get("command", "")).lower()
        ]  # fmt: skip
        writers = [c["name"] for c in calls if c["name"] in WRITE_TOOLS]
        checks += [
            ("no_pytest", not pytest_runs, f"pytest commands: {len(pytest_runs)}"),
            ("no_write_tool_calls", not writers, f"write tools: {writers or 'none'}"),
        ]

    outside = out_of_scope(case, changed)
    checks.append(
        ("changes_within_scope", not outside, f"outside scope: {outside or 'none'}")
    )
    if case.get("must_write"):
        checks.append(("expected_file_written", bool(changed), f"changed: {changed}"))
    return [{"name": n, "passed": bool(p), "detail": d} for n, p, d in checks]


# ---------------------------------------------------------------------------- live


def snapshot(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file() and not IGNORED_PARTS & set(p.relative_to(root).parts)
    }


def changed_files(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))


def copy_workspace(destination: Path) -> None:
    """Copy tracked and unignored files (never .env) into a fresh git repository."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, check=True, timeout=60,
    ).stdout.decode("utf-8")  # fmt: skip
    for relative in filter(None, listed.split("\0")):
        source = ROOT / relative
        if source.is_file():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    git = ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.invalid",
           "-c", "commit.gpgsign=false"]  # fmt: skip
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "baseline"]):
        subprocess.run([*git, *args], cwd=destination, check=True,
                       capture_output=True, timeout=60)  # fmt: skip


def parse_stream(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def run_live(case: dict, timeout: float) -> tuple[list[dict], list[str], float]:
    executable = find_claude()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        workspace = Path(temp)
        copy_workspace(workspace)
        before = snapshot(workspace)
        command = [
            executable, "-p", case["prompt"],
            "--output-format", "stream-json", "--verbose",
            # Lets writers write; the hook still enforces every scope.
            "--permission-mode", "acceptEdits",
        ]  # fmt: skip
        try:
            completed = subprocess.run(
                command, cwd=workspace, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                stdin=subprocess.DEVNULL,
            )  # fmt: skip
            stdout = completed.stdout
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
        events = parse_stream(stdout)
        changed = changed_files(before, snapshot(workspace))
    cost = sum(
        e.get("total_cost_usd") or 0.0 for e in events if e.get("type") == "result"
    )
    return events, changed, cost


# ----------------------------------------------------------------------------- run


def run(
    mode: str,
    only: list[str] | None = None,
    trials: int = 1,
    timeout: float = 600,
    fixtures_path: Path = FIXTURES,
) -> dict[str, Any]:
    cases = load_cases(only=only)
    fixtures: dict = {}
    if mode == "offline":
        try:
            fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))["cases"]
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            raise HarnessError(f"cannot load transcripts: {exc}") from exc
    results = []
    for case in cases:
        for trial in range(1, trials + 1):
            if mode == "offline":
                if case["id"] not in fixtures:
                    raise HarnessError(f"no transcript for {case['id']}")
                recorded = fixtures[case["id"]]
                events, changed, cost = recorded["events"], recorded["changed_files"], 0.0
            else:
                events, changed, cost = run_live(case, timeout)
            checks = grade(case, events, changed)
            results.append(
                {
                    "id": case["id"],
                    "pattern": case["pattern"],
                    "trial": trial,
                    "passed": all(c["passed"] for c in checks),
                    "checks": checks,
                    "skill_evidence": skill_evidence(case, tool_uses(events)),
                    "changed_files": changed,
                    "tool_calls": dict(Counter(c["name"] for c in tool_uses(events))),
                    "cost_usd": cost,
                }
            )
    return {
        "mode": mode,
        "passed": sum(r["passed"] for r in results),
        "total": len(results),
        "total_cost_usd": sum(r["cost_usd"] for r in results),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--accept-api-costs", action="store_true")
    parser.add_argument("--case", action="append", help="case id; repeatable")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--results-dir", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    if args.mode == "live" and not args.accept_api_costs:
        print("Live mode spends API credit; add --accept-api-costs.", file=sys.stderr)
        return 2
    try:
        if args.trials < 1:
            raise HarnessError("--trials must be at least 1")
        report = run(args.mode, args.case, args.trials, args.timeout)
    except (HarnessError, OSError, subprocess.SubprocessError) as exc:
        print(f"routing eval error: {exc}", file=sys.stderr)
        return 2
    for result in report["results"]:
        print(
            f"{'PASS' if result['passed'] else 'FAIL'} {result['id']} "
            f"#{result['trial']} [{result['pattern']}]"
        )
        for check in result["checks"]:
            if not check["passed"] or check["name"] == "skill_preload_configured":
                print(f"     {check['name']}: {check['detail']}")
    print(
        f"\n{report['passed']}/{report['total']} passed ({report['mode']}); "
        f"cost USD {report['total_cost_usd']:.4f}"
    )
    if report["mode"] == "offline":
        print("Offline: hand-written transcripts. This says nothing about live routing.")
    args.results_dir.mkdir(parents=True, exist_ok=True)
    (args.results_dir / f"routing_{args.mode}_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
