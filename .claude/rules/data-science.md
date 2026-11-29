---
paths:
  - "data/**"
  - "dashboard/**"
  - "src/macro_risk_analysis.py"
  - "src/fred_client.py"
  - "src/build_dashboard.py"
  - "config/aws_data_sources.yaml"
  - "tests/test_macro_risk_analysis.py"
---

# Data science rules

- Preserve raw (`data/cache/`, `data/internal/`) and processed
  (`data/processed/`) datasets. Never edit them by hand.
- Never fabricate observations or figures.
- Identify synthetic data explicitly: the credit portfolio is synthetic demo data.
- Document assumptions, cleaning, interpolation and methodology.
- Report associations; do not present correlation as causation.
- Give sample sizes and limitations (trending series, residual autocorrelation,
  in-sample lag selection).
- Distinguish exploratory results from validated predictive models.
- Do not silently overwrite analytical outputs. Regenerate them only when the user
  asks (`/refresh-brief` or the pipeline), and say which files changed.
