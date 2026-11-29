---
name: incident-triage
description: Read-only workflow to investigate a payment gateway or service incident by correlating ops logs with code to find root cause, timeline and blast radius. Use when the request is to investigate, triage or explain failures, errors or an outage.
---

# Incident triage

Runs in the `sre-incident-triage` subagent. In the main conversation, delegate to
that agent with the Agent tool instead of doing this yourself. `/triage-incident`
uses the same agent.

## When to activate

"Investigate the failures", "why is the gateway erroring", "root cause this
incident". Not for design reviews or runbooks.

## Relevant files

- `ops/payment_gateway_incident.log` (simulated), `ops/healthcheck.py`.
- `src/` for any related code; `.claude/rules/sre-operations.md`.

## Steps

1. Read the whole log. Record the window, region, SLA and event types.
2. Build a timestamped timeline: latency onset, first error, retries, pool
   growth, exhaustion, rejections, alerts, last observed state.
3. Read the code with line numbers and match configured timeout, attempts and
   delay to observed timings per correlation ID.
4. Quantify: worst-case seconds per request, upstream versus inbound request rate
   (retry amplification), and how long a connection could be held.
5. State which links are observed and which are inferred. The repository has no
   connection pool implementation; do not attribute pool behaviour to code.
6. Consider alternative explanations, including upstream degradation that
   preceded the retries, and what evidence would distinguish them.
7. Propose a minimal diff, marked **PROPOSED, NOT APPLIED**, with risks (payment
   writes need idempotency) and tests.

## Expected output

The agent's sections: root cause, timeline, blast radius, proposed patch,
executive incident summary.

## Quality checks

- Each causal claim cites a log line and a code line.
- Timestamps are copied from the log. Unknowns are listed.
- No invented customer counts or financial impact.
- The data is stated to be simulated, and open or resolved status is given.

## File constraints

Read-only. Do not edit code or logs, run the health check, or execute any
remediation. Applying the patch needs a separate, explicit user request.
