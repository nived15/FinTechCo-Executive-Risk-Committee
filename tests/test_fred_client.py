"""Tests for src.fred_client. No test touches the network."""

from __future__ import annotations

import json
import traceback
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import requests

from src import fred_client

FAKE_KEY = "abcdef0123456789abcdef0123456789"

CACHED = [
    {"date": "2014-12-31", "value": "9.0"},
    {"date": "2015-01-01", "value": "."},
    {"date": "2015-01-02", "value": "10.0"},
    {"date": "2015-01-05", "value": "20.0"},
    {"date": "2015-02-02", "value": "30.0"},
    {"date": "2015-02-03", "value": "."},
]
LIVE = [{"date": "2015-01-01", "value": "1.5"}, {"date": "2015-02-01", "value": "."}]


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Use a temporary cache, no API key, and fail on any unexpected request."""
    (tmp_path / "TEST.json").write_text(
        json.dumps({"observations": CACHED}), encoding="utf-8"
    )
    monkeypatch.setattr(fred_client, "resolve_local_path", lambda name: tmp_path)
    monkeypatch.delenv("FRED_API_KEY", raising=False)

    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("unexpected network request")

    monkeypatch.setattr(fred_client.requests, "get", forbidden)
    return tmp_path


def test_sentinel_is_coerced_to_nan() -> None:
    frame, _ = fred_client.load_series("TEST")
    assert frame["value"].dtype == float
    assert np.isnan(frame.loc["2015-01-01", "value"])
    assert frame.loc["2015-01-02", "value"] == 10.0


def test_metadata_tracks_counts_after_start_date_filter() -> None:
    _, metadata = fred_client.load_series("TEST")
    assert metadata == {
        "series_id": "TEST",
        "source": "cache",
        "raw_count": 5,
        "missing_count": 2,
        "date_range": {"start": "2015-01-01", "end": "2015-02-03"},
        "fallback_reason": None,
    }


def test_resample_daily_to_monthly_mean_and_peak() -> None:
    frame, _ = fred_client.load_series("TEST")
    monthly = fred_client.resample_daily_to_monthly(frame)
    assert list(monthly.columns) == ["vix_mean", "vix_peak"]
    assert list(monthly.index) == list(pd.to_datetime(["2015-01-01", "2015-02-01"]))
    assert monthly["vix_mean"].tolist() == [15.0, 30.0]
    assert monthly["vix_peak"].tolist() == [20.0, 30.0]


def test_resample_all_missing_month_is_nan() -> None:
    frame = pd.DataFrame(
        {"value": [np.nan, 5.0]}, index=pd.to_datetime(["2015-01-02", "2015-02-02"])
    )
    monthly = fred_client.resample_daily_to_monthly(frame)
    assert monthly.iloc[0].isna().all()


def test_default_uses_cache_even_when_key_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FRED_API_KEY", FAKE_KEY)
    _, metadata = fred_client.load_series("TEST")
    assert metadata["source"] == "cache"


def test_unset_key_falls_back_to_cache() -> None:
    _, metadata = fred_client.load_series("TEST", use_cache=False)
    assert metadata["source"] == "cache"
    assert "FRED_API_KEY is not set" in metadata["fallback_reason"]


def test_live_fetch_uses_environment_key(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_get(url: str, params: dict, timeout: int) -> FakeResponse:
        seen.update(params)
        return FakeResponse(payload={"count": 2, "observations": LIVE})

    monkeypatch.setenv("FRED_API_KEY", FAKE_KEY)
    monkeypatch.setattr(fred_client.requests, "get", fake_get)
    frame, metadata = fred_client.load_series("TEST", use_cache=False)

    assert seen["api_key"] == FAKE_KEY
    assert metadata["source"] == "api"
    assert metadata["missing_count"] == 1
    assert len(frame) == 2


def _raise_with_url(url: str, params: dict, timeout: int) -> FakeResponse:
    raise requests.ConnectionError(f"failed for {url}?api_key={params['api_key']}")


LEAKY_FAILURES = {
    "connection_error": _raise_with_url,
    "http_error": lambda *a, **k: FakeResponse(status_code=400),
    "bad_json": lambda *a, **k: FakeResponse(payload=ValueError(FAKE_KEY)),
    "empty": lambda *a, **k: FakeResponse(payload={"observations": []}),
    "truncated": lambda *a, **k: FakeResponse(
        payload={"count": 99, "observations": LIVE}
    ),
}


@pytest.mark.parametrize("failure", LEAKY_FAILURES)
def test_live_failure_falls_back_without_leaking_key(
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("FRED_API_KEY", FAKE_KEY)
    monkeypatch.setattr(fred_client.requests, "get", LEAKY_FAILURES[failure])
    _, metadata = fred_client.load_series("TEST", use_cache=False)

    assert metadata["source"] == "cache"
    for text in (metadata["fallback_reason"], caplog.text):
        assert FAKE_KEY not in text
        assert "api_key=" not in text
        assert "https://" not in text


def test_raised_error_never_carries_key_or_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRED_API_KEY", FAKE_KEY)
    monkeypatch.setattr(fred_client.requests, "get", _raise_with_url)

    with pytest.raises(fred_client.FredClientError) as caught:
        fred_client._fetch_live("TEST", "2015-01-01")

    error = caught.value
    assert error.__context__ is None and error.__cause__ is None
    rendered = "".join(traceback.format_exception(error))
    assert FAKE_KEY not in rendered
    assert "https://" not in str(error)


def test_failure_without_cache_raises_safely(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRED_API_KEY", FAKE_KEY)
    monkeypatch.setattr(fred_client.requests, "get", _raise_with_url)

    with pytest.raises(fred_client.FredClientError) as caught:
        fred_client.load_series("UNCACHED", use_cache=False)

    assert FAKE_KEY not in "".join(traceback.format_exception(caught.value))


def test_invalid_series_id_is_rejected() -> None:
    with pytest.raises(fred_client.FredClientError):
        fred_client.load_series("../secrets")


def test_corrupt_cache_raises(isolated_environment: Path) -> None:
    (isolated_environment / "BAD.json").write_text("not json", encoding="utf-8")
    with pytest.raises(fred_client.FredClientError, match="unreadable"):
        fred_client.load_series("BAD")


def test_config_maps_local_paths() -> None:
    sources = fred_client.load_config()["data_sources"]
    assert sources["fred_raw"]["local_path"] == "data/cache/"
    assert sources["credit_portfolio"]["local_path"].endswith(
        "credit_portfolio_monthly.csv"
    )
