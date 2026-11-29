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

Route requests by intent, not exact wording. Delegate matching tasks using the Agent tool. Each specialist's skill is preloaded through its frontmatter.

| Intent | Agent | Skill |
|---|---|---|
| Write unit tests | `test-engineer` | `unit-test-workflow` |
| Review code | `security-code-reviewer` | `code-review-workflow` |
| Document code or architecture | `documentation-engineer` | `documentation-workflow` |
| Explore data and trends | `data-analyst` | `exploratory-data-analysis` |
| Validate statistical models | `model-validation-reviewer` | `model-validation` |
| Investigate incidents | `sre-incident-triage` | `incident-triage` |
| Review reliability | `reliability-reviewer` | `reliability-review` |
| Create or update runbooks | `reliability-engineer` | `runbook-generation` |
| Executive or risk committee briefing | Main conversation | `exec-briefing` |

### Orchestration Rules

- Announce the selected agent and skill before delegation.
- Pass the user's request, relevant files and constraints.
- Verify cited evidence before presenting findings.
- Use only necessary specialists, in dependency order.
- Never claim an agent or skill ran if it did not.
- Executive briefings invoke `exec-briefing` directly using the Skill tool; do not delegate or write files.
- Slash commands take precedence. Explicit feature implementation runs in the main conversation with applicable approvals.
- Simple questions and lookups require no delegation.

## Security and Governance

Permissions and hooks enforce tool-level policies. See `.claude/GOVERNANCE.md` for boundaries and limitations.

- Never access or disclose secrets, `.env` files or `secrets/`. Use `.env.example` for placeholders.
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
