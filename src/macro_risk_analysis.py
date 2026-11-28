"""Macro-risk analysis of the credit portfolio against FRED macro series.

Usage (from the repository root):
    .venv\\Scripts\\python.exe -m src.macro_risk_analysis
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from src import fred_client

ANALYSIS_START = "2015-01-01"
ANALYSIS_END = "2026-10-01"
OUTPUT_PATH = fred_client.ROOT / "data" / "processed" / "macro_risk_summary.json"

SERIES_IDS = ("FEDFUNDS", "UNRATE", "VIXCLS")
PORTFOLIO_METRICS = (
    "delinquency_30d_pct",
    "payment_volume_musd",
    "net_interest_margin_pct",
)
METRICS = ("FEDFUNDS", "UNRATE", "vix_mean", "vix_peak", *PORTFOLIO_METRICS)

LAGS = (0, 3, 6, 9, 12)
LAG_TARGETS = ("UNRATE", "vix_mean", "delinquency_30d_pct")
OLS_TARGET = "delinquency_30d_pct"
OLS_CONTROLS = ("UNRATE", "vix_mean")
LAGGED_RATE_TERM = "lagged_FEDFUNDS"

ROLLING_WINDOW = 12
ROLLING_PAIRS = {
    "fedfunds_vs_unrate": "UNRATE",
    "fedfunds_vs_vix": "vix_mean",
    "fedfunds_vs_delinquency": "delinquency_30d_pct",
}

REGIME_WINDOW_MONTHS = 3
# Smaller 3-month moves in the effective rate are treated as noise ("holding").
REGIME_THRESHOLD_PP = 0.10

DECIMALS = 6


def interpolate_single_month_gaps(series: pd.Series) -> tuple[pd.Series, list[str]]:
    """Linearly fill isolated one-month gaps in a monthly series.

    Only a missing month with an observed value on both sides is filled. Longer
    gaps and gaps at either end are left missing.

    Returns:
        The filled copy and the filled dates as ``YYYY-MM-DD`` strings.
    """
    missing = series.isna()
    isolated = (
        missing & series.shift(1).notna() & series.shift(-1).notna()
    )
    filled = series.copy()
    filled[isolated] = (series.shift(1)[isolated] + series.shift(-1)[isolated]) / 2
    return filled, [d.strftime("%Y-%m-%d") for d in series.index[isolated]]


def load_portfolio(path: Path | None = None) -> pd.DataFrame:
    """Load the monthly credit portfolio CSV, indexed by month-start date."""
    path = path or fred_client.resolve_local_path("credit_portfolio")
    frame = pd.read_csv(path)

    absent = {"month", *PORTFOLIO_METRICS} - set(frame.columns)
    if absent:
        raise ValueError(f"Portfolio file is missing columns: {sorted(absent)}")

    frame["month"] = pd.to_datetime(frame["month"], format="%Y-%m-%d")
    if not frame["month"].dt.is_month_start.all():
        raise ValueError("Portfolio dates must all be month-start dates.")
    if frame["month"].duplicated().any():
        raise ValueError("Portfolio file has duplicate months.")
    return frame.set_index("month").sort_index()[list(PORTFOLIO_METRICS)]


def align_monthly(
    fedfunds: pd.DataFrame,
    unrate: pd.DataFrame,
    vix_monthly: pd.DataFrame,
    portfolio: pd.DataFrame,
) -> pd.DataFrame:
    """Align all inputs on every month start in the analysis window.

    Raises:
        ValueError: If the portfolio does not cover every month in the window,
            or any metric is still missing after cleaning.
    """
    index = pd.date_range(ANALYSIS_START, ANALYSIS_END, freq="MS", name="date")

    uncovered = index.difference(portfolio.index)
    if len(uncovered):
        raise ValueError(
            "Portfolio is missing months: "
            + ", ".join(d.strftime("%Y-%m") for d in uncovered)
        )

    return pd.concat(
        [
            fedfunds["value"].reindex(index).rename("FEDFUNDS"),
            unrate["value"].reindex(index).rename("UNRATE"),
            vix_monthly.reindex(index),
            portfolio.reindex(index),
        ],
        axis=1,
    )


def require_complete(frame: pd.DataFrame) -> None:
    """Fail loudly rather than analyse a frame that still has gaps."""
    gaps = {
        column: [d.strftime("%Y-%m") for d in frame.index[frame[column].isna()]]
        for column in frame.columns
        if frame[column].isna().any()
    }
    if gaps:
        raise ValueError(f"Missing values remain after cleaning: {gaps}")


def classify_rate_regime(fedfunds: pd.Series) -> pd.Series:
    """Label each month from the 3-month change in the policy rate.

    Months without a 3-month history are ``None``.
    """
    # Rounding stops float error from pushing a threshold-sized move over it.
    change = fedfunds.diff(REGIME_WINDOW_MONTHS).round(DECIMALS)
    labels = np.select(
        [change > REGIME_THRESHOLD_PP, change < -REGIME_THRESHOLD_PP],
        ["hiking", "cutting"],
        default="holding",
    )
    return pd.Series(labels, index=fedfunds.index, dtype=object).where(
        change.notna(), None
    )


def pearson(x: np.ndarray, y: np.ndarray) -> float | None:
    """Pearson correlation in [-1, 1], or ``None`` if either input is constant."""
    if len(x) < 2 or np.ptp(x) == 0 or np.ptp(y) == 0:
        return None
    return float(np.clip(np.corrcoef(x, y)[0, 1], -1.0, 1.0))


def rolling_correlation(
    x: pd.Series, y: pd.Series, window: int = ROLLING_WINDOW
) -> pd.Series:
    """Trailing-window correlation; undefined windows are ``NaN``."""
    values = np.full(len(x), np.nan)
    x_values, y_values = x.to_numpy(float), y.to_numpy(float)
    for end in range(window, len(x) + 1):
        x_window, y_window = x_values[end - window : end], y_values[end - window : end]
        if np.isfinite(x_window).all() and np.isfinite(y_window).all():
            result = pearson(x_window, y_window)
            if result is not None:
                values[end - 1] = result
    return pd.Series(values, index=x.index)


def fit_ols(y: pd.Series, predictors: pd.DataFrame) -> dict[str, Any]:
    """Ordinary least squares with an intercept and classical standard errors."""
    design = np.column_stack([np.ones(len(y)), predictors.to_numpy(float)])
    target = y.to_numpy(float)
    n_obs, n_params = design.shape
    if n_obs <= n_params:
        raise ValueError("Not enough observations to fit the regression.")
    if np.linalg.matrix_rank(design) < n_params:
        raise ValueError("Regression predictors are collinear.")

    beta = np.linalg.lstsq(design, target, rcond=None)[0]
    residuals = target - design @ beta
    ss_residual = float(residuals @ residuals)
    ss_total = float(((target - target.mean()) ** 2).sum())
    dof = n_obs - n_params
    covariance = ss_residual / dof * np.linalg.inv(design.T @ design)
    std_errors = np.sqrt(np.diag(covariance))
    p_values = 2 * stats.t.sf(np.abs(beta / std_errors), dof)
    r_squared = 1 - ss_residual / ss_total

    names = ["intercept", *predictors.columns]
    return {
        "n_obs": int(n_obs),
        "r_squared": float(r_squared),
        "adj_r_squared": float(1 - (1 - r_squared) * (n_obs - 1) / dof),
        # Near 2 means uncorrelated residuals; well below 2 means p-values are optimistic.
        "durbin_watson": float((np.diff(residuals) ** 2).sum() / ss_residual),
        "coefficients": {name: float(v) for name, v in zip(names, beta)},
        "std_errors": {name: float(v) for name, v in zip(names, std_errors)},
        "p_values": {name: float(v) for name, v in zip(names, p_values)},
    }


def lag_analysis(frame: pd.DataFrame, lags: tuple[int, ...] = LAGS) -> dict[str, Any]:
    """Compare univariate and multivariate fits across FEDFUNDS lags.

    Every lag is evaluated on the same months (those with a full history for the
    longest lag), so correlations and R² values are directly comparable.
    """
    sample = frame.iloc[max(lags) :]

    univariate: list[dict[str, Any]] = []
    multivariate: list[dict[str, Any]] = []
    for lag in lags:
        lagged = frame["FEDFUNDS"].shift(lag).loc[sample.index]
        univariate.append(
            {
                "lag_months": lag,
                **{
                    target: pearson(lagged.to_numpy(float), sample[target].to_numpy(float))
                    for target in LAG_TARGETS
                },
            }
        )
        predictors = pd.concat(
            [lagged.rename(LAGGED_RATE_TERM), sample[list(OLS_CONTROLS)]], axis=1
        )
        multivariate.append(
            {"lag_months": lag, **fit_ols(sample[OLS_TARGET], predictors)}
        )

    best_univariate = {
        target: max(
            (row for row in univariate if row[target] is not None),
            key=lambda row: abs(row[target]),
        )["lag_months"]
        for target in LAG_TARGETS
    }
    return {
        "lags_months": list(lags),
        "sample": {
            "start": sample.index.min().strftime("%Y-%m-%d"),
            "end": sample.index.max().strftime("%Y-%m-%d"),
            "n_obs": int(len(sample)),
        },
        "univariate_correlations": univariate,
        "multivariate_ols": {
            "formula": f"{OLS_TARGET} ~ {LAGGED_RATE_TERM} + "
            + " + ".join(OLS_CONTROLS),
            "results": multivariate,
        },
        "best_lag": {
            "univariate_by_abs_correlation": best_univariate,
            "multivariate_by_r_squared": max(
                multivariate, key=lambda row: row["r_squared"]
            )["lag_months"],
        },
        "caveats": [
            "The credit portfolio is synthetic demo data generated with a "
            "FEDFUNDS effect centred on a 6-month lag; recovering that lag "
            "validates the method and is not evidence about a real portfolio.",
            "Monthly levels are trending and autocorrelated, so correlations can "
            "be inflated and classical OLS p-values optimistic (see durbin_watson).",
            "Only the listed lags were tested.",
        ],
    }


def kpi_snapshot(frame: pd.DataFrame) -> dict[str, Any]:
    """Latest value and change versus 12 months earlier for each headline metric."""
    latest_date = frame.index[-1]
    prior_date = latest_date - pd.DateOffset(months=12)
    snapshot: dict[str, Any] = {}
    for metric in METRICS:
        latest = float(frame.at[latest_date, metric])
        prior = float(frame.at[prior_date, metric])
        snapshot[metric] = {
            "as_of": latest_date.strftime("%Y-%m-%d"),
            "latest": latest,
            "prior_as_of": prior_date.strftime("%Y-%m-%d"),
            "prior": prior,
            "delta_12m": latest - prior,
        }
    return snapshot


def build_time_series(
    frame: pd.DataFrame, interpolated: dict[str, list[str]]
) -> list[dict[str, Any]]:
    """Monthly records with metrics, rate regime and rolling correlations."""
    table = frame[list(METRICS)].copy()
    table["rate_regime"] = classify_rate_regime(frame["FEDFUNDS"])
    for name, column in ROLLING_PAIRS.items():
        table[name] = rolling_correlation(frame["FEDFUNDS"], frame[column])

    records: list[dict[str, Any]] = []
    for date, row in zip(table.index, table.to_dict(orient="records")):
        day = date.strftime("%Y-%m-%d")
        records.append(
            {
                "date": day,
                **row,
                "interpolated_fields": [
                    series for series, dates in interpolated.items() if day in dates
                ],
            }
        )
    return records


def _json_safe(value: Any) -> Any:
    """Round floats and replace non-finite numbers with ``None``.

    p-values keep full precision so very small ones do not become zero.
    """
    if isinstance(value, dict):
        return {
            key: item if key == "p_values" else _json_safe(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float):
        return round(float(value), DECIMALS) if np.isfinite(value) else None
    return value


def build_summary(use_cache: bool = True) -> dict[str, Any]:
    """Run the full pipeline and return the JSON-serialisable summary."""
    frames: dict[str, pd.DataFrame] = {}
    series_metadata: dict[str, dict] = {}
    for series_id in SERIES_IDS:
        frames[series_id], series_metadata[series_id] = fred_client.load_series(
            series_id, start_date=ANALYSIS_START, use_cache=use_cache
        )

    portfolio = load_portfolio()
    aligned = align_monthly(
        frames["FEDFUNDS"],
        frames["UNRATE"],
        fred_client.resample_daily_to_monthly(frames["VIXCLS"]),
        portfolio,
    )
    aligned["UNRATE"], unrate_dates = interpolate_single_month_gaps(aligned["UNRATE"])
    require_complete(aligned)
    interpolated = {"UNRATE": unrate_dates}

    window_end = pd.Timestamp(ANALYSIS_END) + pd.offsets.MonthEnd(0)
    for series_id, metadata in series_metadata.items():
        in_window = frames[series_id].loc[:window_end, "value"]
        metadata["observations_in_window"] = int(len(in_window))
        metadata["missing_in_window"] = int(in_window.isna().sum())

    config = fred_client.load_config()
    summary = {
        "kpi_snapshot": kpi_snapshot(aligned),
        "time_series": build_time_series(aligned, interpolated),
        "lag_analysis": lag_analysis(aligned),
        "lineage": {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "analysis_window": {
                "start": ANALYSIS_START,
                "end": ANALYSIS_END,
                "frequency": "MS",
                "months": int(len(aligned)),
            },
            "fred_series_ids": list(SERIES_IDS),
            "fred_series": series_metadata,
            "portfolio": {
                "local_path": config["data_sources"]["credit_portfolio"]["local_path"],
                "row_count": int(len(portfolio)),
                "data_classification": "synthetic demo data",
            },
            "aws_production_mapping": {
                "region": config["region"],
                "data_sources": config["data_sources"],
            },
            "missing_value_cleaning": {
                series_id: {
                    "raw_count": metadata["raw_count"],
                    "missing_count": metadata["missing_count"],
                    "missing_in_window": metadata["missing_in_window"],
                    "interpolated_count": len(interpolated.get(series_id, [])),
                }
                for series_id, metadata in series_metadata.items()
            },
            "interpolated_dates": interpolated,
            "methodology": {
                "interpolation": "Isolated single-month gaps filled with the mean "
                "of the adjacent months.",
                "vix_aggregation": "Daily VIXCLS to monthly mean and maximum; "
                "missing days ignored.",
                "rate_regime": f"{REGIME_WINDOW_MONTHS}-month FEDFUNDS change above "
                f"+{REGIME_THRESHOLD_PP:.2f} pp is hiking, below "
                f"-{REGIME_THRESHOLD_PP:.2f} pp is cutting, otherwise holding.",
                "rolling_correlation_window_months": ROLLING_WINDOW,
            },
        },
    }
    return _json_safe(summary)


def write_summary(summary: dict[str, Any], path: Path = OUTPUT_PATH) -> Path:
    """Write the summary as strict JSON and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return path


def main() -> None:
    summary = build_summary()
    path = write_summary(summary)
    lag = summary["lag_analysis"]["best_lag"]
    print(f"Wrote {path.relative_to(fred_client.ROOT).as_posix()}")
    print(f"Months analysed: {summary['lineage']['analysis_window']['months']}")
    print(f"Interpolated: {summary['lineage']['interpolated_dates']}")
    print(f"Best univariate lags: {lag['univariate_by_abs_correlation']}")
    print(f"Best multivariate lag (R²): {lag['multivariate_by_r_squared']}")


if __name__ == "__main__":
    main()
