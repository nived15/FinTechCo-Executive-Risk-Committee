"""Tests for src.macro_risk_analysis, run against the committed local data."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from src import macro_risk_analysis as mra

MONTHS = 142


@pytest.fixture(scope="module")
def summary() -> dict:
    return mra.build_summary(use_cache=True)


def monthly(values: list[float]) -> pd.Series:
    return pd.Series(
        values, index=pd.date_range("2025-01-01", periods=len(values), freq="MS")
    )


def test_single_month_gap_is_interpolated_and_recorded() -> None:
    filled, dates = mra.interpolate_single_month_gaps(monthly([4.0, np.nan, 5.0]))
    assert filled.tolist() == [4.0, 4.5, 5.0]
    assert dates == ["2025-02-01"]


def test_longer_and_edge_gaps_are_left_missing() -> None:
    series = monthly([np.nan, 4.0, np.nan, np.nan, 5.0, np.nan])
    filled, dates = mra.interpolate_single_month_gaps(series)
    assert dates == []
    pd.testing.assert_series_equal(filled, series)


def test_remaining_gaps_fail_loudly() -> None:
    with pytest.raises(ValueError, match="2025-02"):
        mra.require_complete(monthly([1.0, np.nan]).to_frame("UNRATE"))


def test_unrate_gap_is_audited_in_summary(summary: dict) -> None:
    assert summary["lineage"]["interpolated_dates"] == {"UNRATE": ["2025-10-01"]}
    records = {r["date"]: r for r in summary["time_series"]}
    expected = (records["2025-09-01"]["UNRATE"] + records["2025-11-01"]["UNRATE"]) / 2
    assert records["2025-10-01"]["UNRATE"] == pytest.approx(expected)
    flagged = [r["date"] for r in summary["time_series"] if r["interpolated_fields"]]
    assert flagged == ["2025-10-01"]


def test_dates_align_with_portfolio_csv(summary: dict) -> None:
    portfolio = mra.load_portfolio()
    records = summary["time_series"]
    dates = [r["date"] for r in records]
    expected = pd.date_range("2015-01-01", "2026-10-01", freq="MS")

    assert len(dates) == MONTHS
    assert dates == expected.strftime("%Y-%m-%d").tolist()
    assert portfolio.index.equals(pd.DatetimeIndex(expected))
    for record in records:
        for metric in mra.PORTFOLIO_METRICS:
            assert record[metric] == pytest.approx(
                portfolio.at[pd.Timestamp(record["date"]), metric]
            )


def test_missing_portfolio_month_is_rejected() -> None:
    portfolio = mra.load_portfolio().drop(pd.Timestamp("2020-04-01"))
    empty = pd.DataFrame({"value": []}, index=pd.DatetimeIndex([]))
    with pytest.raises(ValueError, match="2020-04"):
        mra.align_monthly(empty, empty, empty, portfolio)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("2015-01-15,1,2,3\n", "month-start"),
        ("2015-01-01,1,2,3\n2015-01-01,1,2,3\n", "duplicate"),
    ],
)
def test_invalid_portfolio_is_rejected(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "portfolio.csv"
    path.write_text(
        "month," + ",".join(mra.PORTFOLIO_METRICS) + "\n" + body, encoding="utf-8"
    )
    with pytest.raises(ValueError, match=message):
        mra.load_portfolio(path)


def test_rate_regime_labels() -> None:
    rates = monthly([1.0, 1.0, 1.0, 1.5, 1.1, 1.0, 1.0])
    labels = mra.classify_rate_regime(rates).tolist()
    # The 1.1 vs 1.0 move sits exactly on the threshold, so it is "holding".
    assert labels == [None, None, None, "hiking", "holding", "holding", "cutting"]


def test_rolling_correlation_handles_constant_windows() -> None:
    constant = monthly([5.33] * 13)
    varying = monthly(list(range(13)))
    assert mra.rolling_correlation(constant, varying).isna().all()


def test_correlations_are_bounded(summary: dict) -> None:
    values = [
        row[target]
        for row in summary["lag_analysis"]["univariate_correlations"]
        for target in mra.LAG_TARGETS
    ]
    values += [
        record[name]
        for record in summary["time_series"]
        for name in mra.ROLLING_PAIRS
        if record[name] is not None
    ]
    assert values
    assert all(-1.0 <= value <= 1.0 for value in values)


def test_rolling_correlations_need_a_full_window(summary: dict) -> None:
    first_eleven = summary["time_series"][:11]
    assert all(r[name] is None for r in first_eleven for name in mra.ROLLING_PAIRS)


def test_lag_analysis_shape_and_common_sample(summary: dict) -> None:
    lag = summary["lag_analysis"]
    results = lag["multivariate_ols"]["results"]
    assert [r["lag_months"] for r in lag["univariate_correlations"]] == [0, 3, 6, 9, 12]
    assert [r["lag_months"] for r in results] == [0, 3, 6, 9, 12]
    assert {r["n_obs"] for r in results} == {MONTHS - 12}
    terms = {"intercept", "lagged_FEDFUNDS", "UNRATE", "vix_mean"}
    for result in results:
        assert set(result["coefficients"]) == set(result["p_values"]) == terms
        assert 0.0 <= result["r_squared"] <= 1.0
        assert all(0.0 <= p <= 1.0 for p in result["p_values"].values())


def test_multivariate_ols_identifies_six_month_lag(summary: dict) -> None:
    lag = summary["lag_analysis"]
    r_squared = {
        r["lag_months"]: r["r_squared"] for r in lag["multivariate_ols"]["results"]
    }
    assert max(r_squared, key=r_squared.get) == 6
    assert lag["best_lag"]["multivariate_by_r_squared"] == 6


def test_raw_correlation_alone_picks_a_different_lag(summary: dict) -> None:
    best = summary["lag_analysis"]["best_lag"]["univariate_by_abs_correlation"]
    assert best["delinquency_30d_pct"] != 6


def test_ols_matches_scipy_for_one_predictor() -> None:
    rng = np.random.default_rng(0)
    x = pd.Series(rng.normal(size=50))
    y = 2.0 + 0.5 * x + pd.Series(rng.normal(size=50))
    ours = mra.fit_ols(y, x.to_frame("x"))
    reference = stats.linregress(x, y)
    assert ours["coefficients"]["x"] == pytest.approx(reference.slope)
    assert ours["coefficients"]["intercept"] == pytest.approx(reference.intercept)
    assert ours["std_errors"]["x"] == pytest.approx(reference.stderr)
    assert ours["p_values"]["x"] == pytest.approx(reference.pvalue)
    assert ours["r_squared"] == pytest.approx(reference.rvalue**2)


def test_ols_rejects_collinear_predictors() -> None:
    x = pd.Series(np.arange(10.0))
    with pytest.raises(ValueError, match="collinear"):
        mra.fit_ols(x, pd.DataFrame({"a": x, "b": 2 * x}))


def test_kpi_snapshot_matches_time_series(summary: dict) -> None:
    records = {r["date"]: r for r in summary["time_series"]}
    assert set(summary["kpi_snapshot"]) == set(mra.METRICS)
    for metric, kpi in summary["kpi_snapshot"].items():
        assert (kpi["as_of"], kpi["prior_as_of"]) == ("2026-10-01", "2025-10-01")
        assert kpi["latest"] == records["2026-10-01"][metric]
        assert kpi["delta_12m"] == pytest.approx(
            records["2026-10-01"][metric] - records["2025-10-01"][metric], abs=1e-5
        )


def test_json_schema_and_lineage_are_complete(summary: dict) -> None:
    assert set(summary) == {"kpi_snapshot", "time_series", "lag_analysis", "lineage"}
    record_keys = {
        "date",
        *mra.METRICS,
        "rate_regime",
        *mra.ROLLING_PAIRS,
        "interpolated_fields",
    }
    assert all(set(r) == record_keys for r in summary["time_series"])
    assert {r["rate_regime"] for r in summary["time_series"][3:]} <= {
        "hiking",
        "cutting",
        "holding",
    }

    lineage = summary["lineage"]
    assert lineage["fred_series_ids"] == ["FEDFUNDS", "UNRATE", "VIXCLS"]
    mapping = lineage["aws_production_mapping"]
    assert mapping["region"] == "us-east-1"
    assert set(mapping["data_sources"]) == {
        "fred_raw",
        "credit_portfolio",
        "exec_dashboards",
    }
    assert all(
        s["s3_uri"].startswith("s3://") for s in mapping["data_sources"].values()
    )
    cleaning = lineage["missing_value_cleaning"]
    assert cleaning["UNRATE"]["missing_count"] == 1
    assert cleaning["UNRATE"]["interpolated_count"] == 1
    assert cleaning["VIXCLS"]["missing_count"] > 0
    assert all(m["source"] == "cache" for m in lineage["fred_series"].values())
    generated = datetime.fromisoformat(lineage["generated_at_utc"])
    assert generated.utcoffset() == timedelta(0)


def test_pipeline_is_deterministic(summary: dict) -> None:
    again = mra.build_summary(use_cache=True)
    for key in ("kpi_snapshot", "time_series", "lag_analysis"):
        assert again[key] == summary[key]


def test_written_file_is_strict_json(summary: dict, tmp_path: Path) -> None:
    path = mra.write_summary(summary, tmp_path / "out" / "summary.json")
    text = path.read_text(encoding="utf-8")
    assert "NaN" not in text and "Infinity" not in text
    assert json.loads(text) == summary
