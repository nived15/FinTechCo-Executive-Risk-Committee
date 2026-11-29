---
name: exploratory-data-analysis
description: Read-only workflow to explore the FinTechCo macroeconomic and credit portfolio data for trends, correlations, anomalies and data-quality issues. Use when the request is to analyse or explore data or identify trends.
---

# Exploratory data analysis

Runs in the `data-analyst` subagent. In the main conversation, delegate to that
agent with the Agent tool instead of doing this yourself.

## When to activate

"Analyse the macro data", "what trends are there", "find anomalies", "check data
quality". Not for model critique (`model-validation`) or a committee summary
(`exec-briefing`).

## Relevant files

- `data/internal/credit_portfolio_monthly.csv` (**synthetic**).
- `data/cache/{FEDFUNDS,UNRATE,VIXCLS}.json`.
- `data/processed/macro_risk_summary.json`; `config/aws_data_sources.yaml`.
- Script: `scripts/eda_profile.py` in this skill (read-only, prints to stdout).
- `.claude/rules/data-science.md`.

## Steps

1. From the repository root run:
   `.\.venv\Scripts\python.exe -B .claude/skills/exploratory-data-analysis/scripts/eda_profile.py`
2. Check quality first: row counts, date coverage, `"."` sentinels, duplicates,
   interpolated months, and the summary's generation time.
3. Describe trends with level, 12-month change and slope. Note that a linear slope
   over a window containing the 2020 shock and a hiking cycle hides regimes; read
   `time_series` in the summary for turning points and `rate_regime`.
4. Compare level correlations with monthly-change correlations. Where they differ
   in size or sign, say that shared trends likely inflate the level figure.
5. Review anomalies. The robust z-score flags many rate moves because most months
   barely change; group them into episodes rather than listing each.
6. If the script fails or is blocked, report it. Do not estimate statistics.

## Expected output

The `data-analyst` exploration format, with the window, n and synthetic flag at
the top, and no more than about a page.

## Quality checks

- Every figure traces to script output or a file.
- Sample sizes and limitations stated (trending, autocorrelated, 142 months).
- "Associated with", never "drives" or "causes".
- Synthetic portfolio data is identified wherever it is discussed.

## File constraints

Read-only. Do not modify datasets or outputs, run the pipeline, or save charts
or files. Results are returned in the response.
