---
name: runbook-generation
description: Workflow to create or update an operational runbook under docs/runbooks/ for diagnosing and mitigating a failure, with approval gates on every state-changing step. Use when the request is to create, write or update a runbook or operational procedure.
---

# Runbook generation

Runs in the `reliability-engineer` subagent. In the main conversation, delegate to
that agent with the Agent tool instead of doing this yourself.

## When to activate

"Create a runbook for X", "write an on-call procedure". Not for reviews,
incident diagnosis or general documentation.

## Relevant files

- `ops/healthcheck.py`, `ops/payment_gateway_incident.log` (simulated).
- `src/` for related behaviour; `.claude/rules/sre-operations.md`.
- Output: `docs/runbooks/<failure>.md`, e.g.
  `docs/runbooks/payment-gateway-failures.md`.

## Steps

1. Glob `docs/runbooks/**`. Update an existing runbook with Edit.
2. Read the evidence and code. Collect only symptoms, thresholds and settings
   that actually appear.
3. Write these sections: Purpose and scope; Status (draft, unreviewed, based on
   simulated data); Triggers and severity; First five minutes; Diagnosis
   (decision steps with expected observations); Mitigation options, each with
   **[APPROVAL REQUIRED]**, owner, risk and rollback; Recovery verification;
   Escalation; Communications; Follow-up; Evidence and unknowns.
4. Use `<TBD: ...>` for contacts, dashboards, hosts, commands and tools that the
   repository does not define.
5. Mark every command as read-only or state-changing. Mention that
   `ops/healthcheck.py` itself retries and adds upstream load during an incident.

## Expected output

The runbook file plus the agent's report listing placeholders and approval gates.

## Quality checks

- A responder can tell which steps observe and which change the system.
- No invented infrastructure; thresholds cite evidence.
- Retrying payment writes without idempotency is warned against.
- No secrets or sensitive operational values.

## File constraints

Write scope: `docs/runbooks/**` (`.md`). Execute nothing. Change no code, logs or
configuration.
