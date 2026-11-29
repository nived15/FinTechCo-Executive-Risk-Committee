---
name: runbook-generation
description: Workflow to create or update an operational runbook or on-call procedure under docs/runbooks/ for diagnosing and mitigating a failure, with approval gates on every state-changing step. Use only when the request is to create, write or update a runbook or operational procedure. Runs in the main conversation, with no subagent. Not for reliability reviews, incident investigation, general documentation or explanations.
---

# Runbook generation

Apply this in the main conversation; do not delegate to a subagent. Recommend;
never remediate.

The write and execution limits below are instructions. The security hook and
permission rules do not enforce them in the main conversation, so follow them
exactly.

## When to activate

"Create a runbook for X", "write an on-call procedure", "update the runbook". Not
for reliability reviews (`reliability-reviewer`), incident diagnosis
(`sre-incident-triage`) or general documentation (`documentation-workflow`).

## Relevant files

- `ops/healthcheck.py`: simulated payment gateway health check with retry loop.
- `ops/payment_gateway_incident.log`: **simulated** incident log.
- `src/` for related behaviour. No payment gateway client, connection pool or
  circuit breaker implementation is in this repository; verify before saying
  otherwise.
- `.claude/rules/sre-operations.md`: read it before writing.
- Output: `docs/runbooks/<failure>.md`, e.g.
  `docs/runbooks/payment-gateway-failures.md`.

## Steps

1. Glob `docs/runbooks/**`. Update an existing runbook with Edit instead of
   overwriting it. If the directory does not exist, the first write creates it;
   say so.
2. Read the evidence and code. Collect only symptoms, thresholds and settings
   that actually appear. Separate **observed**, **inferred** and **unknown**.
3. Write these sections: Purpose and scope; Status (draft, unreviewed, based on
   simulated data); Triggers and severity; First five minutes; Diagnosis
   (decision steps with expected observations); Mitigation options, each with
   **[APPROVAL REQUIRED]**, owner, risk and rollback; Recovery verification;
   Escalation; Communications; Follow-up; Evidence and unknowns.
4. Use `<TBD: ...>` for owners, contacts, dashboards, hosts, commands and tools
   that the repository does not define.
5. Mark every command as read-only or state-changing. Mention that
   `ops/healthcheck.py` itself retries and adds upstream load during an incident.

## Expected output

The runbook file, then a short report: the file path, whether `docs/runbooks/`
was newly created, the evidence used, placeholders a human must fill and every
approval gate.

## Quality checks

- A responder can tell which steps observe and which change the system.
- Any action that restarts, deletes, scales, reconfigures or deploys is marked
  **[APPROVAL REQUIRED]** and is run by a human.
- No invented infrastructure, owners or SLAs; thresholds cite evidence.
- Simulated incident evidence is identified as simulated.
- Retrying payment writes without idempotency is warned against.
- No secrets or sensitive operational values.

## File constraints

- Write only Markdown (`.md`) files under `docs/runbooks/`.
- Execute nothing: no remediation, service probes, health check or operational
  commands.
- Never change application code, operational logs or configuration.
