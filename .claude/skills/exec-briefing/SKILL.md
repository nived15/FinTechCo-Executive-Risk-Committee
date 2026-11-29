---
name: exec-briefing
description: Format FinTechCo Executive Risk Committee summaries with KPI deltas, model-risk caveats, and data lineage. Use when the request is to summarise or brief macro risk findings for executives or the risk committee. Runs in the main conversation, with no subagent.
---

# FinTechCo Executive Risk Committee briefing

Apply this in the main conversation; do not delegate to a subagent. A briefing is
read-only: return it in the response, and do not write files or run the pipeline.
If the figures are stale, say so and suggest `/refresh-brief`.

## Source of truth

Take every number from `data/processed/macro_risk_summary.json`. Do not use
figures from memory, earlier runs or the HTML dashboard. If the file is missing
or a field is absent, say so; never estimate. If the analysis failed in this
session, say that the file is stale and give its `lineage.generated_at_utc`.

## Required structure

Use these four sections, in this order, with these headings.

### 1. TL;DR

Exactly three bullets, one sentence each:

1. The most material portfolio movement over 12 months.
2. The macro context (policy rate, unemployment, volatility).
3. The main model-risk limit on how far to rely on the findings.

### 2. KPI delta table

From `kpi_snapshot`, one row per metric, all seven:

| KPI | Latest (as of) | Prior (as of) | 12-month change |
|---|---|---|---|

| Field | Label | Level unit | Change unit |
|---|---|---|---|
| `delinquency_30d_pct` | 30-day delinquency (synthetic) | % | pp |
| `payment_volume_musd` | Payment volume (synthetic) | USD millions | USD millions |
| `net_interest_margin_pct` | Net interest margin (synthetic) | % | pp |
| `FEDFUNDS` | Effective federal funds rate | % | pp |
| `UNRATE` | Unemployment rate | % | pp |
| `vix_mean` | VIX, monthly mean | index points | index points |
| `vix_peak` | VIX, monthly peak | index points | index points |

Use two decimals (three for delinquency and net interest margin) and a sign on
every change. Take changes from `delta_12m`. If a value in the table was
interpolated (see `lineage.interpolated_dates`), mark it with an asterisk and
explain it under the table.

### 3. Model Risk & Governance

State each of these that applies, with values read from the file:

- **Synthetic data**: whenever `lineage.portfolio.data_classification` says
  synthetic, state that portfolio metrics are synthetic demo data, not real
  FinTechCo results. Include that the data was generated with a FEDFUNDS effect
  centred on a 6-month lag, so recovering that lag validates the method only.
- **Residual autocorrelation**: report Durbin-Watson for the best multivariate
  lag (`lag_analysis.best_lag.multivariate_by_r_squared`, then the matching row
  in `lag_analysis.multivariate_ols.results`) with its R². A value well below 2
  indicates positive residual autocorrelation, so classical OLS p-values are
  optimistic. Do not cite p-values or significance without this warning.
- **Trending series**: level correlations can be inflated.
- **Lag selection**: only the listed lags were tested. If the univariate and
  multivariate best lags differ, report both.
- **Causality**: relationships are associations, not causal effects.
- **Data gaps**: missing and interpolated counts per series from
  `lineage.missing_value_cleaning`, with interpolated dates.
- Any further item in `lag_analysis.caveats`.

### 4. Data lineage

Mandatory, even in a short briefing. From `lineage`:

- **Generated**: `generated_at_utc`.
- **Window**: start, end, frequency, number of months.
- **FRED**: one line per series (`FEDFUNDS`, `UNRATE`, `VIXCLS`) with its
  `source` (cache or live API), date range and any `fallback_reason`.
- **Portfolio**: local path, row count, classification.
- **AWS production mapping**: region and each source's S3 URI, upstream system,
  consumers and serving layer, as listed in
  `lineage.aws_production_mapping`. State that this is the production mapping
  only and that this run read local files, unless the metadata shows otherwise.

## Style

- Written for executives: plain language, no code, about one page.
- Say "associated with", never "drives" or "causes".
- Never include PII or secrets.
- Do not make recommendations that the data does not support.
