"""Cache live FRED macro series and build a synthetic internal credit portfolio.

The portfolio CSV is SYNTHETIC demo data. It is not real FinTechCo data.

Usage (from the repository root):
    .venv\\Scripts\\python.exe scripts\\setup_demo_data.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "data" / "cache"
PORTFOLIO_PATH = ROOT / "data" / "internal" / "credit_portfolio_monthly.csv"

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
SERIES_IDS = ("FEDFUNDS", "UNRATE", "VIXCLS")
START_DATE = "2015-01-01"

RANDOM_SEED = 42
# Weights on FEDFUNDS at each monthly lag; centred on 6 months.
RATE_LAG_WEIGHTS = {5: 0.25, 6: 0.50, 7: 0.25}


def load_api_key() -> str:
    load_dotenv(ROOT / ".env")
    key = os.getenv("FRED_API_KEY", "").strip()
    if len(key) != 32 or not key.isalnum():
        sys.exit("FRED_API_KEY is missing or malformed. Set it in .env (see .env.example).")
    return key


def fetch_series(series_id: str, api_key: str) -> bytes:
    """Return the raw JSON response body for one FRED series.

    The API key travels in the query string, so exceptions from requests (which
    include the URL) are never allowed to propagate or be printed.
    """
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": START_DATE,
    }
    try:
        response = requests.get(FRED_URL, params=params, timeout=30)
    except requests.RequestException as exc:
        sys.exit(f"Request for {series_id} failed: {type(exc).__name__}")

    if response.status_code != 200:
        sys.exit(f"Request for {series_id} failed: HTTP {response.status_code}")

    try:
        payload = response.json()
    except ValueError:
        sys.exit(f"Response for {series_id} was not valid JSON.")

    observations = payload.get("observations")
    if not observations:
        sys.exit(f"Response for {series_id} contained no observations.")
    if len(observations) != payload.get("count"):
        sys.exit(f"Response for {series_id} was truncated.")

    return response.content


def monthly_series(series_id: str) -> pd.Series:
    """Load a cached series as monthly means (FRED marks missing values '.')."""
    payload = json.loads((CACHE_DIR / f"{series_id}.json").read_text(encoding="utf-8"))
    frame = pd.DataFrame(payload["observations"])
    values = pd.to_numeric(frame["value"], errors="coerce")
    values.index = pd.to_datetime(frame["date"])
    return values.resample("MS").mean().rename(series_id)


def build_macro_frame() -> pd.DataFrame:
    macro = pd.concat([monthly_series(s) for s in SERIES_IDS], axis=1)
    # End at the last month for which every series has published data.
    last_complete = min(macro[s].last_valid_index() for s in SERIES_IDS)
    macro = macro.loc[:last_complete]

    gaps = macro.isna()
    for series_id in SERIES_IDS:
        months = [d.strftime("%Y-%m") for d in macro.index[gaps[series_id]]]
        if months:
            print(f"Note: {series_id} has no value for {', '.join(months)}; interpolated.")
    return macro.interpolate(method="time", limit_area="inside")


def build_portfolio(macro: pd.DataFrame) -> pd.DataFrame:
    rng = np.random.default_rng(RANDOM_SEED)
    n = len(macro)
    t = np.arange(n)

    fed = macro["FEDFUNDS"]
    unrate = macro["UNRATE"]
    vix = macro["VIXCLS"]

    # Months before the sample starts take the first observed rate.
    lagged_rate = sum(
        weight * fed.shift(lag).fillna(fed.iloc[0])
        for lag, weight in RATE_LAG_WEIGHTS.items()
    )

    # Autocorrelated noise, as portfolio metrics drift rather than jump.
    noise = np.zeros(n)
    shocks = rng.normal(0.0, 0.04, n)
    for i in range(n):
        noise[i] = (0.5 * noise[i - 1] if i else 0.0) + shocks[i]

    delinquency = (
        1.20
        + 0.22 * lagged_rate
        + 0.09 * unrate
        + 0.010 * vix
        + noise
    )

    seasonal = 1.0 + 0.035 * np.cos(2 * np.pi * (macro.index.month - 12) / 12)
    payment_volume = (
        420.0
        * (1.0045**t)
        * seasonal
        * (1.0 - 0.012 * (unrate - 4.5))
        * (1.0 + rng.normal(0.0, 0.012, n))
    )

    net_interest_margin = (
        2.85
        + 0.14 * fed.shift(3).fillna(fed.iloc[0])
        - 0.06 * delinquency
        + rng.normal(0.0, 0.04, n)
    )

    return pd.DataFrame(
        {
            "month": macro.index.strftime("%Y-%m-%d"),
            "delinquency_30d_pct": np.round(delinquency.to_numpy(), 3),
            "payment_volume_musd": np.round(payment_volume.to_numpy(), 2),
            "net_interest_margin_pct": np.round(net_interest_margin.to_numpy(), 3),
        }
    )


def main() -> None:
    api_key = load_api_key()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    PORTFOLIO_PATH.parent.mkdir(parents=True, exist_ok=True)

    for series_id in SERIES_IDS:
        body = fetch_series(series_id, api_key)
        (CACHE_DIR / f"{series_id}.json").write_bytes(body)
        observations = json.loads(body)["observations"]
        missing = sum(o["value"] == "." for o in observations)
        print(
            f"{series_id}: {len(observations)} observations cached "
            f"({missing} missing) {observations[0]['date']} to {observations[-1]['date']}"
        )

    portfolio = build_portfolio(build_macro_frame())
    portfolio.to_csv(PORTFOLIO_PATH, index=False)
    print(
        f"{PORTFOLIO_PATH.relative_to(ROOT).as_posix()}: {len(portfolio)} rows, "
        f"{portfolio['month'].iloc[0]} to {portfolio['month'].iloc[-1]}"
    )


if __name__ == "__main__":
    main()
