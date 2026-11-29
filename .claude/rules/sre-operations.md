---
paths:
  - "ops/**"
  - "docs/runbooks/**"
---

# SRE operations rules

- Incident investigations are read-only.
- Never restart services, delete resources, modify infrastructure or execute
  remediation without explicit approval.
- Keep observed facts, inferences and hypotheses clearly separate.
- Include timestamps and `file:line` evidence where available.
- Assess the effect of retries, timeouts and connection exhaustion, with the
  arithmetic.
- Operational logs are evidence: never edit, truncate or move them.
- Never expose secrets or sensitive operational information.
- State when incident data is simulated.
