# FinTechCo Risk Analytics

## Project Context

Financial services demo covering macroeconomic risk analytics, digital payments and SRE operations.

- Macroeconomic data: FRED (FEDFUNDS, UNRATE, VIXCLS).
- Portfolio data is synthetic; never present it as real.
- AWS (S3, Redshift, SageMaker, CloudFront) is the target architecture. This demo runs locally without AWS calls.

## Repository Map

| Path | Purpose |
|---|---|
| `src/fred_client.py` | FRED data ingestion and cache fallback |
| `src/macro_risk_analysis.py` | Macroeconomic risk analysis |
| `src/build_dashboard.py` | Risk dashboard generation |
| `src/payments/` | Digital payment controls |
| `data/` | Source datasets and generated outputs |
| `ops/` | Operational evidence and health checks |
| `config/` | Data lineage and architecture mapping |
| `tests/` | Automated tests |
| `evals/` | Harness evaluations |
| `.claude/` | Agents, skills, rules, hooks and permissions |

## Task Routing

Route requests by intent, not exact wording.

| Intent | Pattern | Agent | Skill |
|---|---|---|---|
| Write unit tests | Skill only | None | `unit-test-workflow` |
| Review code | Agent only | `security-code-reviewer` | None |
| Document code or architecture | Skill only | None | `documentation-workflow` |
| Explore data and trends | Agent + Skill | `data-analyst` | `exploratory-data-analysis` |
| Validate statistical models | Agent + Skill | `model-validation-reviewer` | `model-validation` |
| Investigate incidents | Agent + Skill | `sre-incident-triage` | `incident-triage` |
| Review reliability | Agent only | `reliability-reviewer` | None |
| Create or update runbooks | Skill only | None | `runbook-generation` |
| Executive or risk committee briefing | Skill only | None | `exec-briefing` |

### Orchestration Rules

- **Skill only:** invoke the skill with the Skill tool in the main conversation. Do not delegate.
- **Agent only:** delegate with the Agent tool. No skill is needed.
- **Agent + Skill:** delegate with the Agent tool. The agent preloads its skill through frontmatter.
- **No workflow:** answer general questions, explanations, code walkthroughs and simple lookups directly, without agents, skills, test runs or file changes.
- Announce the selected agent or skill before using it.
- Pass agents the user's request, relevant files and constraints.
- Verify cited evidence before presenting findings.
- Use only necessary workflows, in dependency order.
- Never claim an agent or skill ran if it did not.
- Reviews and briefings are read-only: do not modify files unless the user then asks.
- Slash commands take precedence. Explicit feature implementation runs in the main conversation with applicable approvals.

## Security and Governance

Permissions and hooks enforce tool-level policies. Skill file limits are instructions. See `.claude/GOVERNANCE.md` for boundaries and limitations.

- Never access or disclose secrets, `.env` files or `secrets/`. Use `.env.example` for placeholders.
- Never disclose secrets or suggest alternative methods to access them when a security control blocks access.
- Never hardcode credentials or log/export PII.
- Never bypass blocked tools, agent restrictions or approval requirements.
- Never modify unrelated files or overwrite user changes.
- Never commit, push or modify harness policies without explicit user approval.
- Preserve source datasets, operational evidence, cache fallback and data lineage.
- Only a human may run `scripts/setup_demo_data.py`.

## Engineering Standards

Follow the applicable domain rules in `.claude/rules/`.

- Python 3.10+ with type hints.
- Run tests after code changes; report failures or inability to verify.
- Treat correlations as associations, not causation.
- Include data lineage and statistical limitations in executive findings.

## Commands

Run from the repository root using Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m src.macro_risk_analysis
.\.venv\Scripts\python.exe -m src.build_dashboard
```

Run analysis before rebuilding the dashboard. Obtain approval before regenerating outputs.

Available workflows: `/refresh-brief`, `/compliance-review`, `/triage-incident`, `/ship-feature`.
