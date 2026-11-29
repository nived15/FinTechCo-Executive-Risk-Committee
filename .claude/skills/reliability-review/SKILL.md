---
name: reliability-review
description: Read-only workflow to review an integration or service for reliability risks such as timeouts, retries, backoff, circuit breakers, connection pools, idempotency and observability. Use when the request is to review reliability, resilience or failure handling.
---

# Reliability review

Runs in the `reliability-engineer` subagent. In the main conversation, delegate to
that agent with the Agent tool instead of doing this yourself.

## When to activate

"Review the gateway integration for reliability risks", "how resilient is this",
"what happens when the upstream fails". Not for diagnosing a past incident
(`incident-triage`) or writing a runbook.

## Relevant files

- `ops/healthcheck.py`: the only gateway-calling code here.
- `ops/payment_gateway_incident.log`: simulated evidence of one failure.
- `src/payments/velocity_guard.py`, `src/fred_client.py`.
- `.claude/rules/sre-operations.md`.

## Steps

1. Define the scope and say what is **not** in the repository (gateway client,
   pool, circuit breaker, deployment and alert configuration), verified by Grep.
2. Trace each outbound call: timeout against SLA, attempts, retryable statuses,
   backoff, jitter, overall deadline, what errors are collapsed into what status.
3. Compute worst-case latency per request and upstream amplification. Assess
   connection exhaustion: arrival rate times hold time against pool size, using
   only figures that appear in the log or code.
4. Assess idempotency, circuit breaking, bulkheads, load shedding, health check
   coupling to the shared pool, and caller concurrency requirements.
5. Assess observability: metrics, correlation IDs, pool and retry signals,
   alert thresholds visible in evidence.
6. Rank risks by likelihood and impact and recommend changes with a test for each.

## Expected output

1. Scope and evidence reviewed, and what is absent.
2. Table: risk, severity, observed or inferred, evidence `file:line`,
   recommendation.
3. Worked arithmetic.
4. Observability gaps and prioritised next steps.

## Quality checks

- Facts and hypotheses are labelled; absent code is "not found", not "missing in
  production".
- Retry advice addresses duplicate payment risk.

## File constraints

**Write nothing** for a review, even though the agent can write runbooks. Do not
run commands or remediate. Offer a runbook as a follow-up.
