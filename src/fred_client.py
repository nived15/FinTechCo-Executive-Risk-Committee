"""Load FRED macro series from the local cache or the live FRED API.

The API key travels in the request query string, so no error or log message in
this module includes the key, the request URL, or the text of an exception
raised by ``requests``. The key is read from the process environment only; this
module never reads ``.env``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import pandas as pd
import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "aws_data_sources.yaml"

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
API_KEY_ENV_VAR = "FRED_API_KEY"
REQUEST_TIMEOUT_SECONDS = 30
SERIES_ID_PATTERN = re.compile(r"[A-Za-z0-9_]+")

logger = logging.getLogger(__name__)


class FredClientError(RuntimeError):
    """A FRED series could not be loaded. Messages are safe to log."""


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """Return the parsed AWS-to-local data source mapping."""
    path = config_path or CONFIG_PATH
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def resolve_local_path(source_name: str) -> Path:
    """Return the absolute local path mapped to a configured data source."""
    return ROOT / load_config()["data_sources"][source_name]["local_path"]


def _read_cache(series_id: str) -> list[dict[str, Any]]:
    path = resolve_local_path("fred_raw") / f"{series_id}.json"
    if not path.is_file():
        raise FredClientError(f"No cached data for {series_id}: {path.name} not found.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FredClientError(
            f"Cached data for {series_id} is unreadable: {type(exc).__name__}."
        ) from exc
    observations = payload.get("observations") if isinstance(payload, dict) else None
    if not observations:
        raise FredClientError(f"Cached data for {series_id} has no observations.")
    return observations


def _fetch_live(series_id: str, start_date: str) -> list[dict[str, Any]]:
    api_key = os.environ.get(API_KEY_ENV_VAR, "").strip()
    if not api_key:
        raise FredClientError(f"{API_KEY_ENV_VAR} is not set.")

    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": start_date,
    }
    # Errors are raised outside the except blocks so that the original
    # exception, which can carry the URL, is not attached as context.
    failure: str | None = None
    response: requests.Response | None = None
    payload: Any = None
    try:
        response = requests.get(FRED_URL, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        failure = type(exc).__name__

    if response is not None:
        if response.status_code != 200:
            failure = f"HTTP {response.status_code}"
        else:
            try:
                payload = response.json()
            except ValueError:
                failure = "response was not valid JSON"

    if failure is None:
        observations = payload.get("observations") if isinstance(payload, dict) else None
        if not observations:
            failure = "response contained no observations"
        elif len(observations) != payload.get("count", len(observations)):
            failure = "response was truncated"

    if failure is not None:
        raise FredClientError(f"Live FRED request for {series_id} failed: {failure}.")
    return observations


def _to_frame(
    series_id: str, observations: list[dict[str, Any]], start_date: str
) -> pd.DataFrame:
    raw = pd.DataFrame(observations)
    if not {"date", "value"} <= set(raw.columns):
        raise FredClientError(f"Observations for {series_id} lack 'date' or 'value'.")
    frame = pd.DataFrame(
        # FRED marks missing values with ".", which coerces to NaN.
        {"value": pd.to_numeric(raw["value"], errors="coerce").to_numpy(dtype=float)},
        index=pd.DatetimeIndex(pd.to_datetime(raw["date"]), name="date"),
    ).sort_index()
    return frame.loc[frame.index >= pd.Timestamp(start_date)]


def load_series(
    series_id: str, start_date: str = "2015-01-01", use_cache: bool = True
) -> tuple[pd.DataFrame, dict]:
    """Load one FRED series.

    Args:
        series_id: FRED series identifier, e.g. ``"UNRATE"``.
        start_date: Earliest observation date to keep (``YYYY-MM-DD``).
        use_cache: Read the local cache (deterministic). When ``False``, fetch
            live and fall back to the cache if the fetch cannot be completed.

    Returns:
        A frame indexed by ``date`` with a float ``value`` column, and a
        metadata dict with ``series_id``, ``source`` (``cache`` or ``api``),
        ``raw_count``, ``missing_count``, ``date_range`` and
        ``fallback_reason`` (set only when a live fetch fell back to cache).

    Raises:
        FredClientError: If the series cannot be loaded from either source.
    """
    if not SERIES_ID_PATTERN.fullmatch(series_id):
        raise FredClientError("Invalid series ID: use letters, digits and underscores.")

    observations: list[dict[str, Any]] | None = None
    source = "cache"
    fallback_reason: str | None = None

    if not use_cache:
        try:
            observations = _fetch_live(series_id, start_date)
            source = "api"
        except FredClientError as exc:
            fallback_reason = str(exc)
            logger.warning("%s Falling back to cache.", fallback_reason)

    if observations is None:
        observations = _read_cache(series_id)

    frame = _to_frame(series_id, observations, start_date)
    if frame.empty:
        raise FredClientError(f"No observations for {series_id} on or after {start_date}.")

    metadata = {
        "series_id": series_id,
        "source": source,
        "raw_count": int(len(frame)),
        "missing_count": int(frame["value"].isna().sum()),
        "date_range": {
            "start": frame.index.min().strftime("%Y-%m-%d"),
            "end": frame.index.max().strftime("%Y-%m-%d"),
        },
        "fallback_reason": fallback_reason,
    }
    return frame, metadata


def resample_daily_to_monthly(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate a daily series to month-start frequency.

    Args:
        df: Frame with a ``DatetimeIndex`` and a ``value`` column, as returned
            by :func:`load_series`. Missing days are ignored.

    Returns:
        A month-start (``MS``) frame with ``vix_mean`` and ``vix_peak`` (the
        monthly maximum). Months with no observed values are ``NaN``.
    """
    monthly = df["value"].resample("MS")
    return pd.DataFrame({"vix_mean": monthly.mean(), "vix_peak": monthly.max()})
