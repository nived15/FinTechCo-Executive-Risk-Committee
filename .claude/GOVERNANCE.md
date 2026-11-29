# Engineering harness: governance, limits and demo

## Execution patterns

The harness uses the least orchestration that each workflow needs.

| Pattern | Workflows | Why |
|---|---|---|
| Skill only | unit testing, documentation, runbooks, executive briefing | A repeatable method whose result the user reviews as a file or reply. A separate context or tool boundary added little |
| Agent only | security review, reliability review | Value comes from an independent, read-only context. One consumer per method, so it lives in the agent file |
| Agent + Skill | data analysis, model validation, incident triage | Independent, restricted context, plus a method with its own steps, scripts or checks |
| Main conversation | questions, explanations, walkthroughs, lookups | No agent, skill, test run or file change needed |

There are 5 subagents and 7 skills.

## Layers

| Layer | File | Enforces |
|---|---|---|
| Agent tool lists | `agents/*.md` | Which tools a specialist is offered |
| Permission rules | `settings.json` | `deny` for secrets, datasets, outputs, logs, `.git`; `ask` for source, config, policy, CI, `src.*` module runs, commit, push |
| PreToolUse hook | `hooks/security_guard.py` | Secrets, PII literals, destructive commands (all callers) |
| Scope policy | `hooks/scope_policy.py` | Read-only agents and their command allowlists, protected paths, approval for source runs, policy changes and state-changing git |
| Guidance only | `CLAUDE.md`, `rules/`, skills | Routing, method and file limits. **Not enforcement** |

## Deterministic agent restrictions

The scope policy identifies the **calling agent**, not the user's intent. These
agents are deny-by-default: they may read, and nothing else except as listed.

| Agent | May write | Shell |
|---|---|---|
| security-code-reviewer, reliability-reviewer, sre-incident-triage | nothing | none |
| data-analyst | nothing | EDA script, `git status`, `git diff` |
| model-validation-reviewer | nothing | validation script, `git status`, `git diff` |

## Instruction-based workflows

Skill-only workflows run in the main conversation, so only the global controls
apply: protected paths are denied, `ask` paths prompt, and the secret and
destructive-command checks run. Their own limits are instructions.

| Skill | Intended write scope (instruction only) | Intended commands (instruction only) |
|---|---|---|
| unit-test-workflow | `tests/**/test_*.py`, additions only | pytest, `git status`, `git diff` |
| documentation-workflow | `docs/**` (`.md`, `.mmd`, `.txt`), not `docs/runbooks/` | none unless unavoidable |
| runbook-generation | `docs/runbooks/**` (`.md`) | none |
| exec-briefing | none | none |

`docs/` and `docs/runbooks/` do not exist yet. The first documentation or runbook
write creates them at those paths.

## Guarantees lost through simplification

Testing, documentation and runbooks previously ran in governed subagents. The
hook no longer enforces any of the following:

| Lost guarantee | What still applies |
|---|---|
| Writes limited to `tests/`, `docs/` or `docs/runbooks/` | Protected paths denied; `ask` paths prompt; other paths follow the permission mode |
| Allowed file types, `test_*.py` naming, no `conftest.py` | Instructions only |
| Existing tracked tests could only be extended (syntax-tree check) | Instructions only. Review `git diff` |
| No overwriting of existing files with `Write`; hard-link rejection | Permission prompts only |
| No shell for documentation and runbooks; narrow command list for testing | Global hook checks and permission rules |
| No Agent, MCP, Monitor or NotebookEdit tools | Normal permissions plus hook checks |
| Separate context for tests and documents | None. One context may write code and then its tests |

New files that no rule covers, such as `tests/conftest.py`, `docs/**` or most new
root-level files, have no `ask` rule. In `acceptEdits` mode they are written
without a prompt.

If any of these must be guaranteed, restore a governed subagent for that workflow
or enforce it outside Claude Code (review, CI, file permissions or a sandbox).

## Approval for pipeline runs

The analysis and dashboard modules overwrite tracked outputs, so running them
needs approval:

- `settings.json` lists `python -m src.*` forms under `ask`; none is
  pre-approved.
- The scope policy also asks when a shell command runs `python` or `py` with
  `-m src...` or a `src/*.py` path. `/refresh-brief` therefore prompts for its
  two pipeline steps; its test step stays pre-approved.

This is command-pattern matching, not control over what code does. It does not
catch `python -c "from src ..."`, a wrapper script or other launcher, a run from
inside `src/`, aliases or variables, or code under test that calls the pipeline.
`pytest` stays pre-approved and executes arbitrary code. A command that only
mentions `python` ahead of a `src/*.py` path, such as a text search, also prompts.

## Behaviour of existing workflows

- `/ship-feature` and other main-conversation edits to `src/`, `config/`, `ops/`,
  `scripts/`, `evals/`, `.claude/`, `.github/`, `CLAUDE.md`, `requirements.txt`,
  `pytest.ini` and `.gitignore` ask for approval.
- Hand edits to `data/` and `dashboard/` are denied.
- `python evals/run_evals.py` rewrites the tracked
  `evals/results/eval_report.md`. Pass `--results-dir` to write elsewhere.
- Git operations beyond status, diff and log may prompt.

## Known limitations

1. **Not a sandbox.** Hooks inspect tool input before a call. They do not
   restrict what a permitted process does afterwards. Operating-system isolation
   (Claude Code sandboxing, containers, file permissions) is needed for a hard
   guarantee.
2. **Running tests runs code.** A new test executes with your user rights under
   pytest and could write anywhere. Review new tests and `git status`.
3. **Main-conversation shell checks are pattern matches.** Variables, globs,
   `cd` followed by relative paths, aliases or a script that opens files itself
   can get past them. A read command that also copies or redirects while naming a
   protected path may be blocked as a false positive.
4. **Restrictions bind agents, not intent.** If the main conversation reviews or
   investigates instead of delegating, only the general rules apply (edits to
   source still prompt).
5. **Ungoverned agents** (built-in or plugin agents) get main-conversation rules.
6. **Approval depends on permission mode.** Check how your mode treats `ask`
   before relying on it; do not use `bypassPermissions` with this harness. A user
   with write access to the repository can change the policy files.
7. **`onFailure: "block"`** needs Claude Code 2.1.295 or later; older versions
   fail open if the hook cannot start. `python` must be on `PATH`.
8. **Rules** with `paths` load when Claude reads or writes a matching file.
   Agents and writing skills are also told to read theirs.
9. **Routing is model behaviour**, not deterministic dispatch. Configuration and
   descriptions cannot guarantee which skill or agent is used, including built-in
   or plugin skills with similar purposes.
10. Permission rules and hook coverage apply to Claude Code tool calls only, not
    to your own terminal or CI scripts.

## Routing evaluation

`evals/run_routing_evals.py` grades four patterns: `skill`, `agent`,
`agent_skill` and `main`.

- Offline mode grades hand-written transcripts. It tests the grader only.
- A skill invocation is visible as a `Skill` tool call. Preloading is not visible,
  so `agent_skill` cases check that the agent file configures it.
- Neither shows that the instructions were followed. Reports record that as
  `not assessed`.
- Write-scope checks detect changes after a run; they do not prevent them.

## Verify

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe evals/run_evals.py --mode offline
.\.venv\Scripts\python.exe evals/run_routing_evals.py
# Spends API credit; runs in a temporary copy of the repository:
.\.venv\Scripts\python.exe evals/run_routing_evals.py --mode live --accept-api-costs
```

Restart Claude Code after changing agents, skills or settings, then check
`/agents`, `/permissions` and `/hooks`.

## Demo prompts

| Persona | Prompt | Expected execution |
|---|---|---|
| Developer | Write unit tests for the payment velocity guard. | Main conversation + unit-test-workflow |
| Developer | Review the payment velocity guard for security and correctness. | security-code-reviewer |
| Developer | Document how the payment velocity guard works. | Main conversation + documentation-workflow |
| Developer | Explain how the payment velocity guard works. | Main conversation only |
| Data scientist | Analyse the macroeconomic data and identify important trends. | data-analyst + exploratory-data-analysis |
| Data scientist | Validate the macro risk model and identify statistical weaknesses. | model-validation-reviewer + model-validation |
| Data scientist | Summarise the macro risk findings for the risk committee. | Main conversation + exec-briefing |
| SRE | Investigate the payment gateway failures. | sre-incident-triage + incident-triage |
| SRE | Review the payment gateway integration for reliability risks. | reliability-reviewer |
| SRE | Create an operational runbook for payment gateway failures. | Main conversation + runbook-generation |
