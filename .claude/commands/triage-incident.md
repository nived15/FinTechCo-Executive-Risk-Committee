---
description: Triage the payment-gateway incident with the sre-incident-triage subagent and produce an executive incident brief.
---

Delegate to the `sre-incident-triage` subagent. Ask it to inspect
`ops/payment_gateway_incident.log` and `ops/healthcheck.py`, pinpoint the root
cause with exact line numbers in both files, propose a minimal patch without
applying it, and draft the executive incident summary.

Additional context from the user (may be empty): $ARGUMENTS

When the subagent returns, check the cited code and log lines yourself. Then
reply with:

1. **Root cause**, with `file:line` evidence.
2. **Proposed patch** as a diff, labelled PROPOSED, NOT APPLIED, with risks and
   tests.
3. **Executive incident brief**: Impact, Root Cause, Immediate Mitigation,
   Follow-up. Note that the incident data is a simulated fixture.

Do not edit files, apply the patch or run `ops/healthcheck.py`. Apply the patch
only if the user then asks for it.
