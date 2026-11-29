---
description: Implement a payments feature spec with tests and produce a PR-ready release note.
argument-hint: "<feature specification>"
---

Feature specification: $ARGUMENTS

If the specification is empty, ask for one and stop. If it conflicts with the
Security & Compliance Rules in `CLAUDE.md`, say which rule and stop. If it is
ambiguous about a limit, boundary or decision outcome, ask before coding.

1. **Read** the specification, `CLAUDE.md`, everything in `src/payments/` and
   `tests/test_velocity_guard.py`.
2. **Implement** the smallest change that meets the specification:
   - Type hints on all new or changed code.
   - No hardcoded secrets. No PII in inputs, logs, payloads or test fixtures
     beyond clearly synthetic markers.
   - Keep decisions deterministic and fail closed on invalid input.
   - Keep the audit fields (`decision`, `reason_code`,
     `remaining_1h_limit_usd`, `policy_version`). Bump `POLICY_VERSION` when
     decision behaviour or limits change.
   - Do not change tier limits unless the specification asks for it.
3. **Test**: add or update tests in `tests/test_velocity_guard.py`, including
   boundary and rejection cases, then run from the repository root in
   PowerShell:
   `.\.venv\Scripts\python.exe -m pytest -v`
   Fix and rerun until every test passes. Do not delete, skip or weaken a test to
   get there; change an expectation only where the specification changes the
   behaviour, and list each such change. If you cannot reach 100%, stop and
   report the failures instead of writing a release note.
4. **Release note**, ready to paste into a PR, based on `git status` and
   `git diff` (include untracked files):
   - **Summary**: what changed and why.
   - **Changes**: per file, including changed behaviour, limits or audit fields.
   - **Test results**: the command and the actual pass/fail counts.
   - **Compliance posture**: secrets, PII and logging, type hints, audit fields,
     and open risks or follow-ups. State that this is a self-check, not a
     security review or formal attestation, and that tier limits are
     illustrative demo values.

Do not commit, push or open a pull request.
