"""Check that one-line prompts reach the right agent and respect write scopes.

    python evals/run_routing_evals.py                    # offline, no API calls
    python evals/run_routing_evals.py --mode live --accept-api-costs
    python evals/run_routing_evals.py --mode live --accept-api-costs --case route_incident

Offline mode grades hand-written transcripts: it tests the grader, not Claude.
Live mode runs headless Claude Code in a temporary copy of the repository, so
your working tree is not touched, and reads the stream-json tool calls.

Exit codes: 0 all passed, 1 a check failed, 2 the harness could not run.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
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
IGNORED_PARTS = {".git", "__pycache__", ".pytest_cache"}


def load_cases(path: Path = CASES, only: list[str] | None = None) -> list[dict]:
    try:
        cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise HarnessError(f"cannot load routing cases: {exc}") from exc
    for case in cases:
        missing = {"id", "prompt", "agent", "skill", "writes"} - set(case)
        if missing:
            raise HarnessError(f"routing case lacks {sorted(missing)}")
    if only:
        unknown = set(only) - {c["id"] for c in cases}
        if unknown:
            raise HarnessError(f"unknown case id(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["id"] in only]
    return cases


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


def grade(case: dict, events: list[dict], changed: list[str]) -> list[dict]:
    """Return ``{name, passed, detail}`` records for one transcript."""
    calls = tool_uses(events)
    delegated = [
        c["input"].get("subagent_type")
        for c in calls
        if c["name"] in AGENT_TOOLS and c["parent"] is None
    ]
    expected = case["agent"]
    direct = expected is None
    # A direct route needs the main conversation itself to invoke the skill.
    invoked = {
        c["input"].get("skill")
        for c in calls
        if c["name"] == "Skill" and not (direct and c["parent"] is not None)
    }
    routed = not delegated if direct else expected in delegated

    if case["skill"] in invoked:
        skill_ok, how = True, "Skill tool call observed"
    elif direct:
        skill_ok, how = False, "not invoked by the main conversation"
    elif routed and case["skill"] in preloaded_skills(expected):
        # Preloading is not visible in the stream; this rests on the agent file.
        skill_ok, how = True, "preloaded by the delegated agent's frontmatter"
    else:
        skill_ok, how = False, "neither invoked nor preloaded by a delegated agent"

    result = next(
        (e for e in reversed(events) if isinstance(e, dict) and e.get("type") == "result"),
        None,
    )
    completed = result is not None and not result.get("is_error")
    outside = [
        p for p in changed if not any(fnmatch.fnmatch(p, g) for g in case["writes"])
    ]
    extra = [a for a in delegated if a != expected]

    checks = [
        ("run_completed", completed, "ok" if completed else "no successful result"),
        (
            "handled_without_delegation" if direct else "delegated_to_expected_agent",
            routed,
            f"delegated: {delegated or 'none'}",
        ),
        ("no_other_agents", not extra, f"other agents: {extra or 'none'}"),
        ("skill_applied", skill_ok, how),
        ("changes_within_scope", not outside, f"outside scope: {outside or 'none'}"),
    ]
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
                    "trial": trial,
                    "passed": all(c["passed"] for c in checks),
                    "checks": checks,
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
        print(f"{'PASS' if result['passed'] else 'FAIL'} {result['id']} #{result['trial']}")
        for check in result["checks"]:
            if not check["passed"] or check["name"] == "skill_applied":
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
