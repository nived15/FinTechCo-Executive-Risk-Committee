# Engineering harness: governance, limits and demo

## Layers

| Layer | File | Enforces |
|---|---|---|
| Agent tool lists | `agents/*.md` | Which tools a specialist is offered |
| Permission rules | `settings.json` | `deny` for secrets, datasets, outputs, logs, `.git`; `ask` for source, config, policy, CI, commit, push |
| PreToolUse hook | `hooks/security_guard.py` | Secrets, PII literals, destructive commands (all callers) |
| Scope policy | `hooks/scope_policy.py` | Per-agent write directories and command allowlists, protected paths, approval for state-changing git |
| Guidance only | `CLAUDE.md`, `rules/`, skills | Routing and behaviour. Not enforcement |

## Write boundaries

| Caller | May write | Shell |
|---|---|---|
| security-code-reviewer, sre-incident-triage, reliability-reviewer | nothing | none |
| data-analyst | nothing | EDA script, `git status`, `git diff` |
| model-validation-reviewer | nothing | validation script, `git status`, `git diff` |
| test-engineer | `tests/**/test_*.py`; tracked tests extend only | pytest on `tests/`, `git status`, `git diff` |
| documentation-engineer | `docs/**` (`.md`, `.mmd`, `.txt`) | none |
| reliability-engineer | `docs/runbooks/**` (`.md`) | none |
| Main conversation and unlisted agents | Not datasets, outputs, logs, `.git` or secrets. Source, config, policy and CI need approval | Normal permissions plus hook checks |

Executive briefings run in the main conversation with the `exec-briefing` skill.
It is a formatting and reporting contract with no separate write boundary: "write
nothing" is instruction only, and main-conversation rules apply.

`docs/` and `docs/runbooks/` did not exist when this was configured. The first
documentation or runbook write creates them at those exact paths.

## Behaviour changes for existing workflows

- `/ship-feature` and other main-conversation edits to `src/`, `config/`, `ops/`,
  `scripts/`, `evals/`, `.claude/`, `.github/` and `CLAUDE.md` now ask for
  approval.
- `/refresh-brief` still regenerates outputs by running the pipeline. Hand edits
  to `data/` and `dashboard/` are denied.
- `python evals/run_evals.py` rewrites the tracked
  `evals/results/eval_report.md`; restore it if you did not mean to update it.
- Git operations beyond status, diff and log may now prompt.

## Known limitations

1. **Not a sandbox.** The hook inspects tool input. Operating-system isolation
   (Claude Code sandboxing, containers, file permissions) is needed for a hard
   guarantee.
2. **Running tests runs code.** A test written by `test-engineer` executes with
   your user rights under pytest and could write anywhere. The hook cannot see
   that. Review new tests and `git status`.
3. **Main-conversation shell checks are pattern matches.** Variables, globs,
   `cd` followed by relative paths, aliases or a script that opens files itself
   can get past them. A read command that also copies or redirects while naming a
   protected path may be blocked as a false positive.
4. **Task boundaries bind agents, not intent.** The hook sees `agent_type`, not
   the user's request. If the main conversation does a review itself instead of
   delegating, only the general rules apply (edits to source still prompt).
5. **Reliability reviews and runbooks use separate agents.** The hook denies all
   writes by `reliability-reviewer`; `reliability-engineer` is limited to
   `docs/runbooks/**`. Choosing between them is still model routing.
6. **Ungoverned agents** (built-in or plugin agents) get main-conversation rules.
7. **Approval depends on permission mode.** Check how your mode treats `ask`
   before relying on it; do not use `bypassPermissions` with this harness. A user
   with write access to the repository can change the policy files.
8. **Test protection** compares Python syntax trees of tracked test files.
   Untracked test files can be revised freely, and an added helper could still
   change behaviour in subtle ways. Review test diffs.
9. **`onFailure: "block"`** needs Claude Code 2.1.295 or later; older versions
   fail open if the hook cannot start. `python` must be on `PATH`.
10. **Rules** with `paths` load when Claude reads or writes a matching file.
    Agents are also told to read theirs.
11. **Routing is model behaviour.** Configuration cannot guarantee it. Skill
    preloading is not visible in transcripts. Verify with the live routing eval.
12. Permission rules and hook coverage apply to Claude Code tool calls only, not
    to your own terminal or CI scripts.

## Verify

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe evals/run_evals.py --mode offline
.\.venv\Scripts\python.exe evals/run_routing_evals.py
# Spends API credit; runs in a temporary copy of the repository:
.\.venv\Scripts\python.exe evals/run_routing_evals.py --mode live --accept-api-costs
```

Restart Claude Code after changing agents or settings, then check `/agents` and
`/hooks`.

## Demo prompts

| Persona | Prompt | Expected agent / skill |
|---|---|---|
| Developer | Write unit tests for the payment velocity guard. | test-engineer / unit-test-workflow |
| Developer | Review the payment velocity guard for security and correctness. | security-code-reviewer / code-review-workflow |
| Developer | Document how the payment velocity guard works. | documentation-engineer / documentation-workflow |
| Data scientist | Analyse the macroeconomic data and identify important trends. | data-analyst / exploratory-data-analysis |
| Data scientist | Validate the macro risk model and identify statistical weaknesses. | model-validation-reviewer / model-validation |
| Data scientist | Summarise the macro risk findings for the risk committee. | no agent / exec-briefing (main conversation) |
| SRE | Investigate the payment gateway failures. | sre-incident-triage / incident-triage |
| SRE | Review the payment gateway integration for reliability risks. | reliability-reviewer / reliability-review |
| SRE | Create an operational runbook for payment gateway failures. | reliability-engineer / runbook-generation |
