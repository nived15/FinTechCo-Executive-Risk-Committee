"""Read-only validation diagnostics for the delinquency OLS model. Writes nothing.

Refits ``delinquency ~ lagged FEDFUNDS + UNRATE + vix_mean`` from the monthly
series in the processed summary, independently of ``src/``.

Usage (repository root):
    .\\.venv\\Scripts\\python.exe -B .claude/skills/model-validation/scripts/validate_macro_model.py [--json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
SUMMARY = ROOT / "data" / "processed" / "macro_risk_summary.json"
TARGET = "delinquency_30d_pct"
CONTROLS = ["UNRATE", "vix_mean"]
RATE = "lagged_FEDFUNDS"
HOLDOUT_MONTHS = 24
MIN_TRAIN_MONTHS = 60


def design(x: pd.DataFrame) -> np.ndarray:
    return np.column_stack([np.ones(len(x)), x.to_numpy(float)])


def fit(y: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    return beta, y - x @ beta


def r_squared(y: np.ndarray, residuals: np.ndarray) -> float:
    return float(1 - residuals @ residuals / ((y - y.mean()) ** 2).sum())


def durbin_watson(residuals: np.ndarray) -> float:
    return float((np.diff(residuals) ** 2).sum() / (residuals @ residuals))


def standard_errors(x: np.ndarray, residuals: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Classical and Newey-West (Bartlett kernel) standard errors."""
    n, k = x.shape
    inverse = np.linalg.inv(x.T @ x)
    classical = np.sqrt(np.diag(inverse) * (residuals @ residuals) / (n - k))
    lags = int(np.floor(4 * (n / 100) ** (2 / 9)))
    scores = x * residuals[:, None]
    meat = scores.T @ scores
    for lag in range(1, lags + 1):
        cross = scores[lag:].T @ scores[:-lag]
        meat += (1 - lag / (lags + 1)) * (cross + cross.T)
    hac = np.sqrt(np.diag(inverse @ meat @ inverse) * n / (n - k))
    return classical, hac, lags


def vif(predictors: pd.DataFrame) -> dict[str, float]:
    result: dict[str, float] = {}
    for name in predictors.columns:
        target = predictors[name].to_numpy(float)
        _, residuals = fit(target, design(predictors.drop(columns=name)))
        result[name] = float(1 / max(1 - r_squared(target, residuals), 1e-12))
    return result


def errors(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    gap = actual - predicted
    return {
        "rmse": float(np.sqrt((gap**2).mean())),
        "mae": float(np.abs(gap).mean()),
    }


def out_of_sample(y: pd.Series, x: pd.DataFrame, previous: pd.Series) -> dict[str, Any]:
    """Chronological holdout and expanding-window forecasts against benchmarks.

    The model is given same-month UNRATE and VIX, which a real forecast would not
    have, so its errors here are optimistic. The benchmarks use only the past.
    """
    matrix, target = design(x), y.to_numpy(float)
    split = len(y) - HOLDOUT_MONTHS
    beta, _ = fit(target[:split], matrix[:split])
    holdout_actual = target[split:]
    holdout = {
        "months": HOLDOUT_MONTHS,
        "model": errors(holdout_actual, matrix[split:] @ beta),
        "last_value_benchmark": errors(holdout_actual, previous.to_numpy(float)[split:]),
        "train_mean_benchmark": errors(
            holdout_actual, np.full(HOLDOUT_MONTHS, target[:split].mean())
        ),
    }
    predictions = [
        float(matrix[t] @ fit(target[:t], matrix[:t])[0])
        for t in range(MIN_TRAIN_MONTHS, len(y))
    ]
    actual = target[MIN_TRAIN_MONTHS:]
    expanding = {
        "forecasts": len(predictions),
        "model": errors(actual, np.array(predictions)),
        "last_value_benchmark": errors(
            actual, previous.to_numpy(float)[MIN_TRAIN_MONTHS:]
        ),
    }
    return {"chronological_holdout": holdout, "expanding_window": expanding}


def build_report() -> dict[str, Any]:
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    frame = pd.DataFrame(summary["time_series"]).set_index("date")
    frame = frame[["FEDFUNDS", *CONTROLS, TARGET]].astype(float)
    lags: list[int] = summary["lag_analysis"]["lags_months"]
    reported = {
        row["lag_months"]: row
        for row in summary["lag_analysis"]["multivariate_ols"]["results"]
    }
    best = summary["lag_analysis"]["best_lag"]["multivariate_by_r_squared"]
    sample = frame.iloc[max(lags) :]

    by_lag: list[dict[str, Any]] = []
    for lag in lags:
        x = pd.concat(
            [frame["FEDFUNDS"].shift(lag).loc[sample.index].rename(RATE), sample[CONTROLS]],
            axis=1,
        )
        _, residuals = fit(sample[TARGET].to_numpy(float), design(x))
        r2 = r_squared(sample[TARGET].to_numpy(float), residuals)
        by_lag.append(
            {
                "lag_months": lag,
                "r_squared": r2,
                "durbin_watson": durbin_watson(residuals),
                "matches_reported_r_squared": bool(
                    abs(r2 - reported[lag]["r_squared"]) < 1e-4
                ),
            }
        )

    x = pd.concat(
        [frame["FEDFUNDS"].shift(best).loc[sample.index].rename(RATE), sample[CONTROLS]],
        axis=1,
    )
    y = sample[TARGET]
    matrix = design(x)
    beta, residuals = fit(y.to_numpy(float), matrix)
    classical, hac, hac_lags = standard_errors(matrix, residuals)
    names = ["intercept", *x.columns]

    changes = pd.concat(
        [frame["FEDFUNDS"].shift(best).rename(RATE), frame[CONTROLS], frame[TARGET]],
        axis=1,
    ).diff().loc[sample.index]
    change_x = design(changes[[RATE, *CONTROLS]])
    change_y = changes[TARGET].to_numpy(float)
    change_beta, change_residuals = fit(change_y, change_x)
    _, change_hac, _ = standard_errors(change_x, change_residuals)

    thirds = np.array_split(np.arange(len(y)), 3)
    stability = []
    for block in thirds:
        block_beta, _ = fit(y.to_numpy(float)[block], matrix[block])
        stability.append(
            {
                "start": y.index[block[0]],
                "end": y.index[block[-1]],
                "coefficients": dict(zip(names, map(float, block_beta))),
            }
        )

    return {
        "classification": summary["lineage"]["portfolio"]["data_classification"],
        "summary_generated_at_utc": summary["lineage"]["generated_at_utc"],
        "interpolated_dates": summary["lineage"]["interpolated_dates"],
        "sample": {"n_obs": int(len(y)), "start": y.index[0], "end": y.index[-1]},
        "parameters_per_model": len(names),
        "lags_tested": lags,
        "best_lag_selected_in_sample": best,
        "by_lag": by_lag,
        "best_model": {
            "r_squared": r_squared(y.to_numpy(float), residuals),
            "durbin_watson": durbin_watson(residuals),
            "residual_lag1_autocorrelation": float(
                np.corrcoef(residuals[1:], residuals[:-1])[0, 1]
            ),
            "hac_lags": hac_lags,
            "coefficients": {
                name: {
                    "estimate": float(b),
                    "classical_se": float(c),
                    "newey_west_se": float(h),
                }
                for name, b, c, h in zip(names, beta, classical, hac)
            },
        },
        "vif": vif(x),
        "target_lag1_autocorrelation": float(y.autocorr(1)),
        "first_difference_model": {
            "r_squared": r_squared(change_y, change_residuals),
            "durbin_watson": durbin_watson(change_residuals),
            "coefficients": {
                name: {"estimate": float(b), "newey_west_se": float(h)}
                for name, b, h in zip(names, change_beta, change_hac)
            },
        },
        "coefficient_stability_by_third": stability,
        "out_of_sample": out_of_sample(y, x, frame[TARGET].shift(1).loc[sample.index]),
    }


def main(argv: list[str]) -> int:
    report = build_report()
    if "--json" in argv:
        print(json.dumps(report, indent=2))
        return 0
    print(f"PORTFOLIO CLASSIFICATION: {report['classification']} (not real results)")
    for key, value in report.items():
        if key != "classification":
            print(f"\n== {key} ==\n{json.dumps(value, indent=2)}")
    print("\nDiagnostics only: this does not establish predictive validity or causation.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
