---
name: documentation-workflow
description: Workflow for generating accurate Markdown technical documentation under docs/ for FinTechCo modules, APIs, architecture and business logic. Use when the request is to document or write up how code works.
---

# Documentation workflow

Runs in the `documentation-engineer` subagent. In the main conversation, delegate
to that agent with the Agent tool instead of doing this yourself.

## When to activate

"Document how X works", "write technical docs", "describe the architecture/API".
Not for runbooks (`runbook-generation`) or executive findings (`exec-briefing`).

## Relevant files

- Subject code in `src/` or `ops/`, its tests in `tests/`.
- `config/aws_data_sources.yaml` for lineage; `CLAUDE.md` for standards.
- Output: `docs/<subject>.md` in lower-case-hyphen form.

## Steps

1. Read the subject code and its tests completely. Find callers with Grep.
2. Check `docs/` with Glob. Update an existing document with Edit instead of
   creating a duplicate.
3. Draft only the sections that apply:
   Purpose; Where it lives; Interface (signature, parameters, types, returns);
   Rules and business logic (tables for limits and reason codes, evaluation
   order); Worked examples; Error and edge-case behaviour; Data and lineage;
   Limitations and caller responsibilities; Tests.
4. Derive every example from the code's rules and, where possible, match a test.
   Mark an example as not executed (this agent cannot run code).
5. Verify each number and name against the source once more, then write.

## Expected output

One Markdown file with `file:line` references, plus the agent's report.

## Quality checks

- No behaviour, parameter or integration that is not in the code.
- Limits flagged as demo values; synthetic data flagged as synthetic.
- Examples agree with boundary semantics in the code.
- No secrets or PII.

## File constraints

Write scope: `docs/**` (`.md`, `.mmd`, `.txt`). Never edit source, docstrings,
tests, config or existing unrelated documents.
