---
name: documentation-workflow
description: Workflow for creating or updating accurate technical documentation files under docs/ for FinTechCo modules, APIs, architecture and business logic. Use only when the request is to create, update or write documentation. Runs in the main conversation, with no subagent. Not for conversational explanations, code walkthroughs or simple questions; not for runbooks or executive briefings.
---

# Documentation workflow

Apply this in the main conversation; do not delegate to a subagent. You describe
what the code actually does.

The write and execution limits below are instructions. The security hook and
permission rules do not enforce them in the main conversation, so follow them
exactly.

## When to activate

"Document how X works", "write technical docs", "update the API documentation".
A request to explain, walk through or answer a question is not a documentation
request: answer it in the conversation and write nothing. Runbooks use
`runbook-generation`; executive findings use `exec-briefing`.

## Relevant files

- Subject code in `src/` or `ops/`, its tests in `tests/` (evidence of
  behaviour) and its callers.
- `config/aws_data_sources.yaml` for lineage; `CLAUDE.md` for standards.
- `.claude/rules/software-development.md`: read it before writing.
- Output: `docs/<subject>.md` in lower-case-hyphen form.

## Steps

1. Read the subject code and its tests completely. Find callers with Grep.
2. Check `docs/` with Glob. Update an existing document with Edit instead of
   creating a duplicate or overwriting it. If `docs/` does not exist, the first
   write creates it; say so.
3. Draft only the sections that apply:
   Purpose; Where it lives; Interface (signature, parameters, types, returns);
   Rules and business logic (tables for limits and reason codes, evaluation
   order); Worked examples; Error and edge-case behaviour; Data and lineage;
   Limitations and caller responsibilities; Tests.
4. Derive every example from the code's rules and, where possible, match a test.
   Do not run code to produce documentation; mark examples as not executed.
5. Verify each number and name against the source once more, then write.

## Expected output

A documentation file with `file:line` references, then a short report:

1. **Files created or updated** (note if `docs/` was newly created).
2. **Coverage**: topics documented and the source files read.
3. **Not verified / limitations**.
4. **Discrepancies** between code, tests and existing prose, or "None".

## Quality checks

- No behaviour, parameter, endpoint, limit or integration that is not in the code.
  Every behavioural claim traces to a line you read; mark anything unconfirmed as
  "not verified".
- Unverified examples, limitations and caller responsibilities are stated.
- Synthetic data is identified as synthetic. Demo limits are disclaimed as demo
  values, not approved policy.
- Examples agree with boundary semantics in the code.
- No secrets or PII, even as examples.

## File constraints

- Write only under `docs/` (`.md`, `.mmd`, `.txt`), **excluding
  `docs/runbooks/`**.
- Never edit source, docstrings, source comments, tests, configuration or
  unrelated documents.
- Do not run code or shell commands unless the task cannot be done without them.
