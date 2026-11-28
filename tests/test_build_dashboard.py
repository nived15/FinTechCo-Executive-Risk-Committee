"""Tests for the executive dashboard generator."""

from __future__ import annotations

import copy
import json
import re
from html import escape
from html.parser import HTMLParser

import pytest

from src import build_dashboard as bd


@pytest.fixture(scope="module")
def summary():
    return bd.load_summary()


@pytest.fixture(scope="module")
def html(tmp_path_factory):
    output = tmp_path_factory.mktemp("dashboard") / "nested" / "brief.html"
    assert bd.build_dashboard(output_path=output) == output
    return output.read_text(encoding="utf-8")


class _TagBalance(HTMLParser):
    VOID = {"meta", "br", "hr", "img", "input", "link"}

    def __init__(self):
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.errors.append(tag)


def _embedded_chart_data(page: str) -> dict:
    match = re.search(
        r'<script type="application/json" id="chart-data">(.*?)</script>', page, re.S
    )
    return json.loads(match.group(1))


def test_output_is_well_formed_html(html):
    assert html.startswith("<!DOCTYPE html>")
    parser = _TagBalance()
    parser.feed(html)
    parser.close()
    assert parser.errors == []
    assert parser.stack == []


def test_no_unrendered_placeholders(html):
    assert not re.search(r"\$\{?[A-Za-z_]", html.replace("$M", ""))
    assert "{{" not in html
    # Braces left behind by an f-string or str.format that was never applied.
    assert not re.search(r"(?<!%)\{[A-Za-z_]+(\[[^\]]*\])*(:[^{}]*)?\}", html)
    for token in (">None<", ">nan<", "NaN", "undefined<"):
        assert token not in html


def test_header_and_plotly_cdn(html, summary):
    assert escape(bd.TITLE) in html
    assert "Coverage: 2015-01 to 2026-10" in html
    assert f'<script src="{bd.PLOTLY_CDN}"' in html
    assert bd.PLOTLY_CDN.startswith("https://cdn.plot.ly/")
    target = summary["lineage"]["aws_production_mapping"]["data_sources"]
    assert target["exec_dashboards"]["s3_uri"] in html


def test_kpi_values_come_from_summary(html, summary):
    snapshot = summary["kpi_snapshot"]
    for key, _, value_format, *_ in bd.KPI_CARDS:
        card = re.search(rf'data-metric="{key}">(.*?)</article>', html, re.S).group(1)
        assert value_format.format(snapshot[key]["latest"]) in card
        assert "12M" in card
    assert f"Peak {snapshot['vix_peak']['latest']:.1f}" in html


def test_interpolated_prior_value_is_flagged(html):
    card = re.search(r'data-metric="UNRATE">(.*?)</article>', html, re.S).group(1)
    assert "(2025-10) — interpolated" in card


def test_values_are_dynamic_not_hardcoded(summary):
    changed = copy.deepcopy(summary)
    changed["kpi_snapshot"]["FEDFUNDS"].update(latest=9.87, delta_12m=1.23)
    changed["lineage"]["generated_at_utc"] = "2030-01-02T03:04:05+00:00"
    changed["lineage"]["analysis_window"]["end"] = "2029-12-01"
    changed["lag_analysis"]["best_lag"]["multivariate_by_r_squared"] = 3
    changed["lag_analysis"]["caveats"].append("Extra <caveat> & check")

    page = bd.render_dashboard(changed)

    assert "9.87%" in page
    assert "+1.23 pp" in page
    assert "2030-01-02T03:04:05+00:00" in page
    assert "2015-01 to 2029-12" in page
    assert "transmission lag: 3 months" in page
    assert "Extra &lt;caveat&gt; &amp; check" in page


def test_adverse_and_favourable_tones(summary):
    changed = copy.deepcopy(summary)
    changed["kpi_snapshot"]["delinquency_30d_pct"]["delta_12m"] = 0.5
    changed["kpi_snapshot"]["payment_volume_musd"]["delta_12m"] = 5.0
    page = bd.render_dashboard(changed)

    def card(key):
        return re.search(rf'data-metric="{key}">(.*?)</article>', page, re.S).group(1)

    assert 'class="badge bad"' in card("delinquency_30d_pct")
    assert 'class="badge good"' in card("payment_volume_musd")
    assert 'class="badge neutral"' in card("FEDFUNDS")


def test_model_risk_caveats_and_recommendation(html, summary):
    assert "Model Risk &amp; Governance Notes" in html
    for caveat in summary["lag_analysis"]["caveats"]:
        assert escape(caveat) in html
    assert "synthetic demo data" in html
    assert "Durbin-Watson" in html
    assert "Newey-West" in html


def test_takeaways_report_both_lags(summary):
    text = " ".join(" ".join(pair) for pair in bd.build_takeaways(summary))
    assert "transmission lag: 6 months" in text
    assert "peaks at 9 months" in text


def test_lineage_footer(html, summary):
    footer = html[html.index("<footer>") : html.index("</footer>")]
    lineage = summary["lineage"]
    for series_id in ("FEDFUNDS", "UNRATE", "VIXCLS"):
        assert series_id in footer
    assert "UNRATE 2025-10-01" in footer
    assert lineage["generated_at_utc"] in footer
    for source in lineage["aws_production_mapping"]["data_sources"].values():
        assert source["s3_uri"] in footer
    for counts in lineage["missing_value_cleaning"].values():
        assert f"<td>{counts['raw_count']:,}</td>" in footer
        assert f"<td>{counts['missing_count']:,}</td>" in footer


def test_embedded_chart_data_matches_summary(html, summary):
    data = _embedded_chart_data(html)
    series = summary["time_series"]
    assert data["dates"] == [row["date"] for row in series]
    for key in ("FEDFUNDS", "UNRATE", "vix_mean", "delinquency_30d_pct"):
        assert data["series"][key] == [row[key] for row in series]
    assert data["lags"] == [0, 3, 6, 9, 12]
    assert data["best"] == summary["lag_analysis"]["best_lag"]


def test_range_selector_and_chart_containers(html):
    for label in ("'3Y'", "'5Y'", "'All'"):
        assert f"label: {label}" in html
    for chart_id in ("timeseries", "lag", "rolling"):
        assert f'id="{chart_id}"' in html


def test_chart_data_cannot_close_script_element(summary):
    changed = copy.deepcopy(summary)
    changed["time_series"][0]["date"] = "</script>"
    assert "\\u003c/script>" in bd.render_dashboard(changed)


def test_regime_bands_group_consecutive_months():
    rows = [
        {"date": date, "rate_regime": regime}
        for date, regime in [
            ("2020-09-01", None),
            ("2020-10-01", "hiking"),
            ("2020-11-01", "hiking"),
            ("2020-12-01", "cutting"),
            ("2021-01-01", "holding"),
            ("2021-02-01", "cutting"),
        ]
    ]
    assert bd.regime_bands(rows) == [
        {"regime": "hiking", "start": "2020-10-01", "end": "2020-12-01"},
        {"regime": "cutting", "start": "2020-12-01", "end": "2021-01-01"},
        {"regime": "cutting", "start": "2021-02-01", "end": "2021-03-01"},
    ]


def test_missing_summary_raises_actionable_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="macro_risk_analysis"):
        bd.build_dashboard(tmp_path / "absent.json", tmp_path / "out.html")
    assert not (tmp_path / "out.html").exists()
