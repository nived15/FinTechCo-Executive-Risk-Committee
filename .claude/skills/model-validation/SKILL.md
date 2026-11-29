---
name: model-validation
description: Read-only workflow to independently validate the FinTechCo macro risk regression, covering assumptions, leakage, residual autocorrelation, multicollinearity, overfitting and out-of-sample benchmarks. Use when the request is to validate or challenge a statistical model or its results.
---

# Model validation

Runs in the `model-validation-reviewer` subagent. In the main conversation,
delegate to that agent with the Agent tool instead of doing this yourself.

## When to activate

"Validate the model", "find statistical weaknesses", "can we trust this R²",
"check for leakage or overfitting". Not for trend exploration.

## Relevant files

- `src/macro_risk_analysis.py`; `tests/test_macro_risk_analysis.py`.
- `data/processed/macro_risk_summary.json`.
- Script: `scripts/validate_macro_model.py` in this skill (read-only).
- `.claude/rules/data-science.md`.

## Steps

1. Read the model code: target, predictors, lags, sample, cleaning, selection.
2. From the repository root run:
   `.\.venv\Scripts\python.exe -B .claude/skills/model-validation/scripts/validate_macro_model.py`
3. **Reproduction**: confirm `matches_reported_r_squared` for every lag.
4. **Data generating process**: the portfolio is synthetic with a built-in
   6-month effect, so fit and lag recovery test the method only.
5. **Suspicious fit**: compare level R² with target lag-1 autocorrelation and the
   first-difference model.
6. **Residuals**: Durbin-Watson and lag-1 residual correlation; compare classical
   with Newey-West standard errors. Do not quote p-values without this.
7. **Selection**: the lag is chosen by in-sample R² on the same data, with only
   five candidates and no correction.
8. **Leakage**: same-month UNRATE and VIX are unavailable for forecasting;
   single-month interpolation uses the following month's value.
9. **Multicollinearity and stability**: VIF, coefficients by third. Three blocks
   are descriptive, not a formal break test.
10. **Out of sample**: compare holdout and expanding-window errors with the
    last-value benchmark. Report both, including when they disagree.
11. Recommend: pre-registered lag, time-series cross-validation with purge gap,
    real data, forecast-time features, differences or cointegration testing,
    formal stability tests.

## Expected output

The agent's format: verdict, ranked findings, benchmark comparison, not tested.

## Quality checks

- Numbers come from the script or files, with sample sizes.
- Not tested items (stationarity and cointegration tests, normality,
  heteroskedasticity, structural breaks) are listed as such.
- No claim of predictive validity beyond the evidence; no causal language.

## File constraints

Read-only. Do not change the model, data or outputs. Recommendations only.
