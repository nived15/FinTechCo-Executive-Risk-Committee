---
name: unit-test-workflow
description: Workflow for writing or extending pytest unit tests for FinTechCo Python code, covering happy paths, boundaries, invalid input and coverage gaps. Use only when the request is to write, add, extend or improve unit tests or test coverage. Runs in the main conversation, with no subagent. Not for explaining or walking through code, reviewing code, documentation or implementing features.
---

# Unit test workflow

Apply this in the main conversation; do not delegate to a subagent. You write
tests for existing behaviour and report what they show.

The write and command limits below are instructions. The security hook and
permission rules do not enforce them in the main conversation, so follow them
exactly.

## When to activate

"Write unit tests for X", "add tests", "cover the edge cases", "improve test
coverage". Not for questions about how code works, implementing features
(`/ship-feature`) or reviewing code.

## Relevant files

- `src/**`, `ops/healthcheck.py`, `evals/`, `.claude/hooks/`: code under test
  (read-only).
- `tests/test_*.py`, `pytest.ini` (`testpaths = tests`): existing tests.
- `src/payments/velocity_guard.py` and `tests/test_velocity_guard.py`. Its limits
  are illustrative demo values, not approved policy.
- `.claude/rules/software-development.md`: read it before writing.

## Steps

1. Record the starting state with `git status --short` and `git diff --stat`, so
   that your changes can be told apart from the user's. Do not overwrite or revert
   existing changes.
2. Read the target module fully. List its public behaviour, branches, limits,
   reason codes and invalid-input handling.
3. Read the existing tests for it and note their conventions (naming,
   parametrisation, fixtures, helpers).
4. Run them for a baseline, before changing anything:
   `.\.venv\Scripts\python.exe -m pytest tests/<file>.py -q`
   Record the pass, fail and skip counts. If there is no test file yet, run the
   whole suite for the baseline.
5. Build a gap table: behaviour, covered by which test, missing. Consider happy
   paths, exact boundaries and one step either side, each invalid input type,
   precedence between rules, non-finite and boolean numbers, immutability of
   inputs, log content and audit fields.
6. If there are no meaningful gaps, say so and **write nothing**.
7. Otherwise add only tests for real gaps. Append to the existing test module with
   an additive edit, or create `tests/test_<name>.py`.
8. Run the targeted file, then the complete suite:
   `.\.venv\Scripts\python.exe -m pytest -q`
9. Review `git status --short` and `git diff` against the starting state. Confirm
   that only intended test files changed and that the diff to existing tests only
   adds lines. Undo any other change that you made.

## Expected output

1. **Target and existing coverage**: what was tested already, with `file:line`.
2. **Gaps found** and which you addressed.
3. **Files changed**: paths and number of tests added, or "None".
4. **Results**: the exact commands with actual pass, fail and skip counts, for the
   baseline and after the change.
5. **Defects or open questions**, or "None".

Report only commands that you ran. If tests could not run, say why.

## Quality checks

- Each new test fails if the behaviour it names breaks; no duplicate or
  unnecessary tests.
- Assertions check values (decision, reason code, amounts), not just "no error".
- Deterministic and offline: no network, sleeps, real clock dependence or unseeded
  randomness. Files only under `tmp_path`. No PII beyond obviously synthetic
  markers.
- Do not assert behaviour you have not confirmed in the source. Boundary
  expectations are derived from the code, and the exact limit is tested.

## File constraints

- Modify only `tests/**/test_*.py`. No application code, data, configuration,
  dependencies or `conftest.py`.
- Additive changes only: never delete, skip, xfail, weaken, rewrite or reorder an
  existing test or assertion, and add no `autouse` fixtures to an existing file.
- A failing test that reveals a defect stays failing. Report the input, expected
  and actual result. Do not change application code or soften the assertion; a fix
  needs a separate user request.
