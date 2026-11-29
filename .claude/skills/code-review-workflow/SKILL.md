---
name: code-review-workflow
description: Read-only workflow for reviewing FinTechCo code for security, correctness and compliance with severity-ranked file and line findings. Use when the request is to review, audit or check source code.
---

# Code review workflow

Runs in the `security-code-reviewer` subagent. In the main conversation, delegate
to that agent with the Agent tool instead of doing this yourself.

## When to activate

"Review this module", "check for security and correctness", "audit the code".
Not for reliability reviews of an integration, or model validation.

## Relevant files

- Requested paths (default `src/`, `config/`).
- Matching tests in `tests/` as evidence of intended behaviour.
- `CLAUDE.md` Security & Compliance Rules; `.claude/rules/software-development.md`.

## Steps

1. Confirm the scope. If the named path does not exist, say so.
2. Read every file in scope in full, with line numbers.
3. Read its tests and callers to learn intended behaviour.
4. Apply the agent's security checks, then correctness: boundaries, rounding and
   money types, input validation order, fail-closed behaviour, statelessness and
   concurrency assumptions, mismatch between docstring, code and tests.
5. Re-read the cited lines and look for a guard elsewhere before reporting.
6. Label anything that needs execution to confirm as "unverified".

## Expected output

The `security-code-reviewer` report format: files reviewed, counts, findings by
severity with `file:line`, impact and fix, PASS items, limitations. Zero findings
is a valid result.

## Quality checks

- Every finding has a location, a concrete failure scenario and a fix.
- Severity reflects realistic impact; style preferences are omitted.
- No secret or PII value is quoted.

## File constraints

Strictly read-only. Do not edit, create or run anything, even to fix a finding.
Suggested fixes are text only. A user who wants them applied must ask separately.
