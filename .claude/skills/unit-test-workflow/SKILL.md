---
name: unit-test-workflow
description: Workflow for writing or extending pytest unit tests for FinTechCo Python code, covering happy paths, boundaries, invalid input and coverage gaps. Use when the request is to write, add or improve unit tests or test coverage.
---

# Unit test workflow

Runs in the `test-engineer` subagent. In the main conversation, delegate to that
agent with the Agent tool instead of doing this yourself.

## When to activate

"Write unit tests for X", "add tests", "cover the edge cases", "what is untested".
Not for implementing features (`/ship-feature`) or reviewing code.

## Relevant files

- `src/**`, `ops/healthcheck.py`: code under test (read-only).
- `tests/test_*.py`, `pytest.ini`: existing tests and configuration.
- `src/payments/velocity_guard.py` and `tests/test_velocity_guard.py`.
- `.claude/rules/software-development.md`.

## Steps

1. Read the target module fully. List its public behaviour, branches, limits,
   reason codes and invalid-input handling.
2. Read the existing tests for it and note their conventions (naming,
   parametrisation, fixtures, helpers).
3. Run them for a baseline:
   `.\.venv\Scripts\python.exe -m pytest tests/<file>.py -q`
4. Build a gap table: behaviour, covered by which test, missing. Consider happy
   paths, exact boundaries and one step either side, each invalid input type,
   precedence between rules, non-finite and boolean numbers, immutability of
   inputs, log content and audit fields.
5. Add only tests for real gaps. Append to the existing test module with an
   additive Edit, or create `tests/test_<name>.py`. Never alter existing tests.
6. Run the file, then the whole suite:
   `.\.venv\Scripts\python.exe -m pytest -q`
7. Run `git status --short` and confirm only test files changed.

## Expected output

The agent's output format: existing coverage, gaps, files and counts, exact
commands with actual results, defects found. If there are no meaningful gaps,
say so and write nothing.

## Quality checks

- Each new test fails if the behaviour it names breaks; no duplicate coverage.
- Assertions check values (decision, reason code, amounts), not just "no error".
- No network, sleeps, randomness without a seed, or writes outside `tmp_path`.
- Boundary expectations are derived from the code, and the exact limit is tested.

## File constraints

Write scope: `tests/**/test_*.py` only. No application code, data, config,
dependencies or `conftest.py`. Never skip, delete or weaken a test. Report a
failing test caused by a real defect; do not make it pass.
