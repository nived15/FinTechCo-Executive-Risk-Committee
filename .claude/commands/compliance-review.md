---
description: Audit src/ and config/ (or a given path) with the security-code-reviewer subagent and give a CTO readiness verdict.
argument-hint: "[path]"
---

Requested path (may be empty): $ARGUMENTS

Delegate the audit to the `security-code-reviewer` subagent. Ask it to audit the
requested path, or `src/` and `config/` if none was given. Do not pass along a
path that points at `.env` or `secrets/`; refuse and say why. If the path does
not exist, say so instead of auditing something else.

When the subagent returns, check each CRITICAL and HIGH finding against the cited
lines before relaying it, and mark any you cannot confirm as unverified. Then
reply with:

1. **Compliance readiness verdict** for the CTO, one of:
   - **NOT READY**: at least one CRITICAL finding.
   - **CONDITIONAL**: no CRITICAL, at least one HIGH.
   - **READY**: no CRITICAL or HIGH. List any MEDIUM items as follow-ups.

   If files in scope were skipped, the verdict cannot be READY.
2. Counts by severity.
3. The findings, most severe first, each with its `file:line` and fix.
4. Scope reviewed, and the limitation that this is a static review, not a
   penetration test, dependency scan or formal compliance attestation.

Do not change any files.
