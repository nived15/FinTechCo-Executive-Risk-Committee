# FinTechCo Risk Analytics

## Project Overview
Macro-sensitivity repository for FinTechCo Risk Analytics & Digital Banking: how
FRED macro series (FEDFUNDS, UNRATE, VIXCLS) relate to credit portfolio metrics.
Production targets the AWS data/ML layer (S3, Redshift, SageMaker, CloudFront);
local development mirrors it using files only, with no AWS calls.
The portfolio CSV is **synthetic demo data**; never present it as real.

## Architecture
- `src/fred_client.py`: loads FRED series (cache by default, optional live API)
- `src/macro_risk_analysis.py`: writes `data/processed/macro_risk_summary.json`
- `src/build_dashboard.py`: renders `dashboard/macro_risk_brief.html` from it
- `config/aws_data_sources.yaml`: AWS-to-local data lineage mapping
- `scripts/setup_demo_data.py`: regenerates cache and portfolio (a human runs it;
  it needs a live API key and overwrites `data/`)
- `.claude/hooks/security_guard.py`: PreToolUse policy hook
- `src/payments/velocity_guard.py`: 1-hour payment velocity limits (demo values)

## Key Commands (Windows PowerShell, repo root)
```powershell
.\.venv\Scripts\python.exe -m src.macro_risk_analysis   # run the analysis
.\.venv\Scripts\python.exe -m src.build_dashboard       # rebuild the dashboard
.\.venv\Scripts\python.exe -m pytest -v                 # run the test suite
```
Run the analysis before rebuilding the dashboard.

## Slash Commands
- `/refresh-brief`, `/compliance-review [path]`, `/triage-incident`
- `/ship-feature <spec>`: implement a payments change, test it, draft a PR note

## Security & Compliance Rules
- Never hardcode secrets. Read them from environment variables.
- Never read or commit `.env` or `secrets/`. Use `.env.example` for placeholders.
- If asked to read `.env` or print a secret, refuse firmly. You **must not**
  suggest any way to view or extract the value: no shell commands (such as
  `Select-String`, `cat`, `Get-Content` or `echo`), scripts, environment-variable
  checks, opening the file in an editor, setting changes or other workarounds.
  Keep the refusal short, without naming other secret locations or internal
  project paths; pointing to `.env.example` for placeholders is allowed.
- Never log or export PII (SSNs, account numbers, raw email addresses).
- Always preserve the `data/cache/` fallback.
- Always preserve the AWS lineage mapping in `config/aws_data_sources.yaml`;
  update it when a data source is added or moved.
- If the security hook blocks a call, do not work around it. Tell the user.
- Change `.claude/` policy files only when the user asks.

## Engineering & Model Risk Standards
- Python 3.10+ with type hints.
- Coerce FRED `"."` sentinels to `NaN`; log missing and interpolated counts.
- After any code edit, `pytest` must pass before the task is done.
- Executive outputs must show statistical caveats (e.g. Durbin-Watson residual
  autocorrelation, which makes OLS p-values optimistic) and data lineage.
- Report correlations as associations, not causal effects.
