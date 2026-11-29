---
description: Rebuild the macro-risk analysis and dashboard, run tests, and brief the Executive Risk Committee.
---

From the repository root, run these in PowerShell, one at a time, in this order:

1. `.\.venv\Scripts\python.exe -m src.macro_risk_analysis`
2. `.\.venv\Scripts\python.exe -m src.build_dashboard`
3. `.\.venv\Scripts\python.exe -m pytest -q`

Steps 1 and 2 overwrite generated outputs, so each asks for the user's approval.

If a step fails or is declined, stop, report the command and its error, and do not
present a briefing as current. Do not edit code or run `scripts/setup_demo_data.py` to get
a step to pass.

When all three pass, use the `exec-briefing` skill to summarise the latest KPIs
and model-risk caveats from `data/processed/macro_risk_summary.json`. After the
briefing, add one line giving the test result and the two files that were
regenerated.

Do not commit anything.
