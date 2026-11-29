"""Read-only exploratory profile of the macro-risk data. Writes nothing.

Usage (repository root):
    .\\.venv\\Scripts\\python.exe -B .claude/skills/exploratory-data-analysis/scripts/eda_profile.py [--json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
PORTFOLIO = ROOT / "data" / "internal" / "credit_portfolio_monthly.csv"
SUMMARY = ROOT / "data" / "processed" / "macro_risk_summary.json"
CACHE = ROOT / "data" / "cache"
METRICS = (
    "FEDFUNDS", "UNRATE", "vix_mean", "vix_peak",
    "delinquency_30d_pct", "payment_volume_musd", "net_interest_margin_pct",
)  # fmt: skip
ANOMALY_THRESHOLD = 3.5


def robust_z(values: pd.Series) -> pd.Series:
    """Median/MAD z-score; zero spread gives all-NaN."""
    deviation = values - values.median()
    mad = deviation.abs().median()
    return 0.6745 * deviation / mad if mad else deviation * np.nan


def cache_quality() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for path in sorted(CACHE.glob("*.json")):
        observations = json.loads(path.read_text(encoding="utf-8"))["observations"]
        missing = [o["date"] for o in observations if o["value"] == "."]
        dates = [o["date"] for o in observations]
        result[path.stem] = {
            "rows": len(observations),
            "first": min(dates),
            "last": max(dates),
            "missing_sentinels": len(missing),
            "missing_examples": missing[:5],
            "duplicate_dates": len(dates) - len(set(dates)),
        }
    return result


def build_profile() -> dict[str, Any]:
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    frame = pd.DataFrame(summary["time_series"])
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.set_index("date")[list(METRICS)].astype(float)
    portfolio = pd.read_csv(PORTFOLIO, parse_dates=["month"])
    differences = frame.diff().dropna()
    years = np.arange(len(frame)) / 12

    metrics: dict[str, Any] = {}
    anomalies: list[dict[str, Any]] = []
    for name in METRICS:
        series = frame[name]
        metrics[name] = {
            "n": int(series.count()),
            "mean": float(series.mean()),
            "std": float(series.std()),
            "min": float(series.min()),
            "min_month": series.idxmin().strftime("%Y-%m"),
            "max": float(series.max()),
            "max_month": series.idxmax().strftime("%Y-%m"),
            "latest": float(series.iloc[-1]),
            "change_12m": float(series.iloc[-1] - series.iloc[-13]),
            "linear_slope_per_year": float(np.polyfit(years, series, 1)[0]),
            "lag1_autocorrelation": float(series.autocorr(1)),
        }
        scores = robust_z(differences[name])
        for date in scores.index[scores.abs() > ANOMALY_THRESHOLD]:
            anomalies.append(
                {
                    "metric": name,
                    "month": date.strftime("%Y-%m"),
                    "monthly_change": float(differences.at[date, name]),
                    "robust_z": float(scores[date]),
                }
            )
    anomalies.sort(key=lambda a: -abs(a["robust_z"]))

    target = "delinquency_30d_pct"
    correlations = {
        name: {
            "levels": float(frame[name].corr(frame[target])),
            "monthly_changes": float(differences[name].corr(differences[target])),
        }
        for name in METRICS
        if name != target
    }
    return {
        "classification": summary["lineage"]["portfolio"]["data_classification"],
        "summary_generated_at_utc": summary["lineage"]["generated_at_utc"],
        "window": summary["lineage"]["analysis_window"],
        "interpolated_dates": summary["lineage"]["interpolated_dates"],
        "portfolio_file": {
            "rows": int(len(portfolio)),
            "missing_cells": int(portfolio.isna().sum().sum()),
            "duplicate_months": int(portfolio["month"].duplicated().sum()),
        },
        "fred_cache": cache_quality(),
        "metrics": metrics,
        "correlation_with_delinquency": correlations,
        "anomaly_rule": f"|robust z| of monthly change > {ANOMALY_THRESHOLD}",
        "anomalies": anomalies,
    }


def render(profile: dict[str, Any]) -> str:
    lines = [
        f"PORTFOLIO CLASSIFICATION: {profile['classification']} (not real results)",
        f"Summary generated: {profile['summary_generated_at_utc']}",
        f"Window: {profile['window']}",
        f"Interpolated: {profile['interpolated_dates']}",
        f"Portfolio file: {profile['portfolio_file']}",
        "",
        "FRED cache quality:",
        *(f"  {name}: {info}" for name, info in profile["fred_cache"].items()),
        "",
        "metric | n | latest | 12m change | slope/yr | min (month) | max (month) | lag1 AC",
    ]
    for name, m in profile["metrics"].items():
        lines.append(
            f"{name} | {m['n']} | {m['latest']:.3f} | {m['change_12m']:+.3f} | "
            f"{m['linear_slope_per_year']:+.3f} | {m['min']:.3f} ({m['min_month']}) | "
            f"{m['max']:.3f} ({m['max_month']}) | {m['lag1_autocorrelation']:.3f}"
        )
    lines += ["", "Correlation with delinquency (same month): levels | monthly changes"]
    for name, c in profile["correlation_with_delinquency"].items():
        lines.append(f"  {name}: {c['levels']:+.3f} | {c['monthly_changes']:+.3f}")
    lines += ["", f"Anomalies ({profile['anomaly_rule']}): {len(profile['anomalies'])}"]
    for a in profile["anomalies"][:20]:
        lines.append(
            f"  {a['month']} {a['metric']}: change {a['monthly_change']:+.3f}, "
            f"z {a['robust_z']:+.1f}"
        )
    lines += ["", "Associations only; none of these figures shows causation."]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    profile = build_profile()
    print(json.dumps(profile, indent=2) if "--json" in argv else render(profile))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
