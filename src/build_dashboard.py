"""Render the Executive Risk Committee dashboard from the Phase 2 summary JSON.

Usage (from the repository root):
    .venv\\Scripts\\python.exe -m src.build_dashboard

The output is a single HTML file. Data and styles are embedded; Plotly.js is
loaded from its CDN, so charts need network access when the page is opened.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from src import fred_client
from src.macro_risk_analysis import OUTPUT_PATH as SUMMARY_PATH

DASHBOARD_PATH = fred_client.ROOT / "dashboard" / "macro_risk_brief.html"
PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"
TITLE = "FinTechCo Executive Risk Committee — Macro Rate Sensitivity Brief"

# Below this, residuals are treated as materially positively autocorrelated.
DW_CONCERN_THRESHOLD = 1.5

# key, label, value format, delta unit, delta decimals, favourable direction
# (+1 a rise is favourable, -1 a fall is favourable, 0 no judgement)
KPI_CARDS = (
    ("FEDFUNDS", "Fed Funds Rate", "{:.2f}%", "pp", 2, 0),
    ("UNRATE", "Unemployment Rate", "{:.2f}%", "pp", 2, -1),
    ("vix_mean", "VIX (monthly mean)", "{:.1f}", "pts", 1, -1),
    ("delinquency_30d_pct", "30-Day Delinquency", "{:.2f}%", "pp", 2, -1),
    ("payment_volume_musd", "Payment Volume", "${:,.1f}M", "$M", 1, 1),
    ("net_interest_margin_pct", "Net Interest Margin", "{:.2f}%", "pp", 2, 1),
)
PORTFOLIO_KEYS = {
    "delinquency_30d_pct",
    "payment_volume_musd",
    "net_interest_margin_pct",
}
SERIES_LABELS = {
    "FEDFUNDS": "Fed Funds",
    "UNRATE": "Unemployment",
    "vix_mean": "VIX",
    "delinquency_30d_pct": "30d delinquency",
}
SHADED_REGIMES = ("hiking", "cutting")


def load_summary(path: Path = SUMMARY_PATH) -> dict[str, Any]:
    """Read the Phase 2 summary JSON."""
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. Run: python -m src.macro_risk_analysis"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _next_month(day: str) -> str:
    year, month = int(day[:4]), int(day[5:7])
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return f"{year:04d}-{month:02d}-01"


def regime_bands(time_series: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Collapse consecutive hiking or cutting months into shaded date ranges.

    Each band ends at the start of the month after its last member, so a
    single-month band still has visible width.
    """
    bands: list[dict[str, str]] = []
    previous = None
    for row in time_series:
        regime = row["rate_regime"]
        if regime in SHADED_REGIMES:
            if regime == previous:
                bands[-1]["end"] = _next_month(row["date"])
            else:
                bands.append(
                    {
                        "regime": regime,
                        "start": row["date"],
                        "end": _next_month(row["date"]),
                    }
                )
        previous = regime
    return bands


def _current_regime(time_series: list[dict[str, Any]]) -> tuple[str, str]:
    """Latest regime label and the month its unbroken run began."""
    regime = time_series[-1]["rate_regime"]
    since = time_series[-1]["date"]
    for row in reversed(time_series):
        if row["rate_regime"] != regime:
            break
        since = row["date"]
    return regime or "unclassified", since[:7]


def _fmt(value: float | None, spec: str = "{:.3f}") -> str:
    return "n/a" if value is None else spec.format(value)


def _signed(value: float, decimals: int) -> str:
    rounded = round(value, decimals)
    if rounded == 0:
        return f"{0:.{decimals}f}"
    return f"{rounded:+.{decimals}f}"


def _kpi_cards(summary: dict[str, Any]) -> str:
    snapshot = summary["kpi_snapshot"]
    interpolated = summary["lineage"]["interpolated_dates"]
    cards = []
    for key, label, value_format, unit, decimals, favourable in KPI_CARDS:
        item = snapshot[key]
        delta = round(item["delta_12m"], decimals)
        arrow = "▲" if delta > 0 else "▼" if delta < 0 else "■"
        if favourable == 0 or delta == 0:
            tone = "neutral"
        else:
            tone = "good" if delta * favourable > 0 else "bad"
        tone_word = {"good": "favourable", "bad": "adverse", "neutral": ""}[tone]

        notes = []
        if key == "vix_mean":
            peak = snapshot["vix_peak"]
            notes.append(
                f"Peak {peak['latest']:.1f} "
                f"({_signed(peak['delta_12m'], 1)} pts vs prior year)"
            )
        prior = f"Prior {value_format.format(item['prior'])} ({item['prior_as_of'][:7]})"
        if item["prior_as_of"] in interpolated.get(key, []):
            prior += " — interpolated"
        notes.append(prior)

        tag = '<span class="tag">Synthetic</span>' if key in PORTFOLIO_KEYS else ""
        cards.append(
            f'<article class="card kpi" data-metric="{key}">'
            f'<div class="kpi-label">{escape(label)}{tag}</div>'
            f'<div class="kpi-value">{value_format.format(item["latest"])}</div>'
            f'<div class="badge {tone}">{arrow} {_signed(delta, decimals)} {unit} 12M'
            f"{' · ' + tone_word if tone_word else ''}</div>"
            + "".join(f'<div class="kpi-sub">{escape(note)}</div>' for note in notes)
            + f'<div class="kpi-sub">As of {item["as_of"][:7]}</div>'
            "</article>"
        )
    return "\n".join(cards)


def _lag_table(lag: dict[str, Any]) -> str:
    best_r2 = lag["best_lag"]["multivariate_by_r_squared"]
    ols = {row["lag_months"]: row for row in lag["multivariate_ols"]["results"]}
    rows = []
    for row in lag["univariate_correlations"]:
        months = row["lag_months"]
        fit = ols[months]
        cells = [
            f"{months}M",
            _fmt(row["UNRATE"]),
            _fmt(row["vix_mean"]),
            _fmt(row["delinquency_30d_pct"]),
            _fmt(fit["r_squared"]),
            _fmt(fit["durbin_watson"], "{:.2f}"),
        ]
        css = ' class="best"' if months == best_r2 else ""
        rows.append(f"<tr{css}>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    return (
        "<table><thead><tr><th>Lag</th><th>r UNRATE</th><th>r VIX</th>"
        "<th>r Delinq.</th><th>OLS R²</th><th>Durbin-Watson</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def build_takeaways(summary: dict[str, Any]) -> list[tuple[str, str]]:
    """Committee takeaways as (headline, detail) pairs derived from the summary."""
    snapshot = summary["kpi_snapshot"]
    series = summary["time_series"]
    lag = summary["lag_analysis"]
    best = lag["best_lag"]["multivariate_by_r_squared"]
    raw_best = lag["best_lag"]["univariate_by_abs_correlation"]["delinquency_30d_pct"]
    fit = next(
        r for r in lag["multivariate_ols"]["results"] if r["lag_months"] == best
    )
    univariate = {r["lag_months"]: r for r in lag["univariate_correlations"]}
    regime, since = _current_regime(series)

    rate = snapshot["FEDFUNDS"]
    delinquency = snapshot["delinquency_30d_pct"]
    margin = snapshot["net_interest_margin_pct"]
    volume = snapshot["payment_volume_musd"]

    takeaways = [
        (
            f"Rate regime is currently “{regime}” (since {since}).",
            f"Fed funds is {rate['latest']:.2f}%, "
            f"{_signed(rate['delta_12m'], 2)} pp over 12 months. The regime label "
            "reflects only the latest 3-month change, so it can differ in direction "
            "from the 12-month move.",
        ),
        (
            f"30-day delinquency is {delinquency['latest']:.2f}% "
            f"({_signed(delinquency['delta_12m'], 2)} pp over 12 months).",
            f"Net interest margin is {margin['latest']:.2f}% "
            f"({_signed(margin['delta_12m'], 2)} pp) and payment volume "
            f"${volume['latest']:,.1f}M ({_signed(volume['delta_12m'], 1)} $M). "
            "Portfolio figures are synthetic demo data.",
        ),
    ]

    comparison = (
        f"Raw correlation with delinquency peaks at {raw_best} months "
        f"(r = {_fmt(univariate[raw_best]['delinquency_30d_pct'])}); controlling for "
        f"unemployment and VIX, explanatory power peaks at {best} months "
        f"(R² = {fit['r_squared']:.3f})."
    )
    if best != raw_best:
        comparison += (
            " The multivariate view is the better guide because it separates the "
            "rate effect from concurrent labour-market and volatility conditions."
        )
    takeaways.append(
        (f"Modelled rate-to-delinquency transmission lag: {best} months.", comparison)
    )

    coefficient = fit["coefficients"]["lagged_FEDFUNDS"]
    takeaways.append(
        (
            f"Sensitivity: {_signed(coefficient, 2)} pp delinquency per +1 pp in "
            "Fed funds.",
            f"Estimated at the {best}-month lag over "
            f"{lag['sample']['start'][:7]} to {lag['sample']['end'][:7]} "
            f"(n = {fit['n_obs']}), holding unemployment and VIX constant. This is "
            "an in-sample association, not a causal or forecast estimate.",
        )
    )
    takeaways.append(
        (
            f"Plan on a lagged response: monitor delinquency about {best} months "
            "after rate moves.",
            "Treat this as a monitoring hypothesis to validate on real portfolio "
            "data before it informs limits, reserves or pricing.",
        )
    )
    return takeaways


def _model_risk_recommendation(lag: dict[str, Any]) -> str:
    best = lag["best_lag"]["multivariate_by_r_squared"]
    fit = next(
        r for r in lag["multivariate_ols"]["results"] if r["lag_months"] == best
    )
    dw = fit["durbin_watson"]
    if dw is None:
        finding = f"Durbin-Watson is unavailable at the {best}-month lag."
    elif dw < DW_CONCERN_THRESHOLD:
        finding = (
            f"Durbin-Watson at the {best}-month lag is {dw:.2f} (about 2 indicates "
            "uncorrelated residuals), indicating positive residual autocorrelation."
        )
    else:
        finding = (
            f"Durbin-Watson at the {best}-month lag is {dw:.2f} (about 2 indicates "
            "uncorrelated residuals)."
        )
    return (
        f"{finding} Before relying on significance tests, re-estimate standard "
        "errors with Newey-West (HAC) and test the relationship in first "
        "differences and out of sample. Neither has been done in this brief."
    )


def _lineage_footer(summary: dict[str, Any]) -> str:
    lineage = summary["lineage"]
    cleaning_rows = []
    for series_id in lineage["fred_series_ids"]:
        counts = lineage["missing_value_cleaning"][series_id]
        meta = lineage["fred_series"][series_id]
        dates = ", ".join(lineage["interpolated_dates"].get(series_id, [])) or "none"
        cells = [
            series_id,
            meta["source"],
            f"{counts['raw_count']:,}",
            f"{counts['missing_count']:,}",
            f"{counts['missing_in_window']:,}",
            f"{counts['interpolated_count']:,}",
            dates,
        ]
        cleaning_rows.append(
            "<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in cells) + "</tr>"
        )

    aws = lineage["aws_production_mapping"]
    paths = "".join(
        f"<li><strong>{escape(name)}</strong> <code>{escape(src['s3_uri'])}</code>"
        f" ← <code>{escape(src['local_path'])}</code></li>"
        for name, src in aws["data_sources"].items()
    )

    interpolated = "; ".join(
        f"{series_id} {day}"
        for series_id, days in lineage["interpolated_dates"].items()
        for day in days
    ) or "none"
    window = lineage["analysis_window"]
    portfolio = lineage["portfolio"]
    methods = "".join(
        f"<li>{escape(str(lineage['methodology'][key]))}</li>"
        for key in ("interpolation", "vix_aggregation", "rate_regime")
    )

    return f"""
<h2>Data Lineage</h2>
<p>FRED series: <code>{escape(", ".join(lineage["fred_series_ids"]))}</code> ·
Interpolated: <code>{escape(interpolated)}</code> ·
Window: {window["start"]} to {window["end"]} ({window["months"]} months)</p>
<table><thead><tr><th>Series ID</th><th>Loaded from</th><th>Raw obs.</th>
<th>Missing (raw)</th><th>Missing (in window)</th><th>Interpolated</th>
<th>Interpolated dates</th></tr></thead><tbody>{"".join(cleaning_rows)}</tbody></table>
<p>Portfolio: <code>{escape(portfolio["local_path"])}</code>,
{portfolio["row_count"]} rows, {escape(portfolio["data_classification"])}.</p>
<h3>AWS production mapping ({escape(aws["region"])}) — mapping only</h3>
<ul>{paths}</ul>
<h3>Methodology</h3>
<ul>{methods}</ul>
<p class="stamp">Data generated (UTC): <time>{escape(lineage["generated_at_utc"])}</time></p>
"""


def _chart_data(summary: dict[str, Any]) -> str:
    series = summary["time_series"]
    lag = summary["lag_analysis"]
    columns = (
        *SERIES_LABELS,
        "fedfunds_vs_unrate",
        "fedfunds_vs_vix",
        "fedfunds_vs_delinquency",
    )
    payload = {
        "dates": [row["date"] for row in series],
        "series": {name: [row[name] for row in series] for name in columns},
        "labels": SERIES_LABELS,
        "bands": regime_bands(series),
        "lags": lag["lags_months"],
        "univariate": lag["univariate_correlations"],
        "ols": [
            {"lag_months": r["lag_months"], "r_squared": r["r_squared"]}
            for r in lag["multivariate_ols"]["results"]
        ],
        "best": lag["best_lag"],
    }
    # "<" is escaped so no string can close the surrounding script element.
    return json.dumps(payload, allow_nan=False).replace("<", "\\u003c")


STYLES = """
:root { --navy:#0F172A; --bg:#F8FAFC; --line:#E2E8F0; --text:#1E293B; --muted:#64748B; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); line-height:1.45;
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }
header { background:var(--navy); color:#F8FAFC; padding:22px 0; }
.wrap { max-width:1760px; margin:0 auto; padding:0 32px; }
h1 { margin:0 0 10px; font-size:26px; font-weight:600; letter-spacing:-0.01em; }
h2 { margin:0 0 4px; font-size:17px; font-weight:600; }
h3 { margin:14px 0 4px; font-size:13px; font-weight:600; }
.meta { display:flex; flex-wrap:wrap; gap:12px; align-items:center; font-size:13px; color:#CBD5E1; }
.coverage { border:1px solid #475569; border-radius:999px; padding:3px 12px; color:#F8FAFC; }
header code { color:#F8FAFC; }
main.wrap { padding-top:20px; padding-bottom:4px; }
.card { background:#fff; border:1px solid var(--line); border-radius:10px; padding:16px 18px; min-width:0; }
section { margin-bottom:16px; }
.kpis { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:14px; }
.kpi-label { font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:0.04em; color:var(--muted); }
.tag { margin-left:6px; padding:1px 5px; border:1px solid #CBD5E1; border-radius:4px; font-size:9px; vertical-align:middle; }
.kpi-value { font-size:30px; font-weight:650; margin:6px 0; font-variant-numeric:tabular-nums; }
.badge { display:inline-block; font-size:12px; font-weight:600; border-radius:6px; padding:3px 8px; margin-bottom:6px; }
.good { background:#DCFCE7; color:#166534; }
.bad { background:#FEE2E2; color:#991B1B; }
.neutral { background:#F1F5F9; color:#334155; }
.kpi-sub, .note { font-size:12px; color:var(--muted); }
.swatch { display:inline-block; width:12px; height:12px; border-radius:3px; margin:0 5px 0 12px; vertical-align:-1px; }
.hike { background:rgba(220,38,38,0.18); }
.cut { background:rgba(37,99,235,0.18); }
.row { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; }
#timeseries { height:480px; }
#lag { height:480px; }
#rolling { height:620px; }
table { width:100%; border-collapse:collapse; font-size:12px; font-variant-numeric:tabular-nums; }
th, td { text-align:right; padding:5px 8px; border-bottom:1px solid var(--line); }
th:first-child, td:first-child { text-align:left; }
th { color:var(--muted); font-weight:600; }
tr.best { background:#EFF6FF; font-weight:600; }
.takeaways li { margin-bottom:10px; font-size:14px; }
.governance { background:#FFFBEB; border-color:#F59E0B; border-left-width:5px; }
.governance li { margin-bottom:8px; font-size:13.5px; }
.recommendation { border-top:1px solid #FCD34D; padding-top:10px; font-size:13.5px; }
footer { background:#fff; border-top:1px solid var(--line); padding:20px 0 28px; font-size:12px; }
footer code { overflow-wrap:anywhere; }
.stamp { font-weight:600; }
.chart-error { padding:24px; color:#991B1B; font-size:13px; }
@media (max-width:1300px) { .kpis { grid-template-columns:repeat(3,minmax(0,1fr)); } .row { grid-template-columns:minmax(0,1fr); } }
@media (max-width:700px) { .kpis { grid-template-columns:minmax(0,1fr); } .wrap { padding:0 16px; } }
"""

# Plain string: no "$" allowed here, since string.Template renders the page.
SCRIPT = """
(function () {
  var data = JSON.parse(document.getElementById('chart-data').textContent);
  if (!window.Plotly) {
    ['timeseries', 'lag', 'rolling'].forEach(function (id) {
      var el = document.getElementById(id);
      el.className = 'chart-error';
      el.textContent = 'Chart unavailable: Plotly.js could not be loaded from its CDN.';
    });
    return;
  }
  var colors = { FEDFUNDS: '#0F172A', UNRATE: '#0891B2', vix_mean: '#D97706', delinquency_30d_pct: '#BE123C' };
  var config = { responsive: true, displaylogo: false };
  var font = { family: 'system-ui, "Segoe UI", Arial, sans-serif', size: 12, color: '#1E293B' };
  var grid = '#E2E8F0';

  function line(key, name, y, extra) {
    return Object.assign({ x: data.dates, y: y, name: name, type: 'scatter', mode: 'lines',
      line: { color: colors[key], width: 2 } }, extra || {});
  }

  var percentKeys = ['FEDFUNDS', 'UNRATE', 'delinquency_30d_pct'];
  var traces = Object.keys(data.labels).map(function (key) {
    var isVix = key === 'vix_mean';
    return line(key, data.labels[key] + (isVix ? ' (right)' : ' %'), data.series[key], {
      yaxis: isVix ? 'y2' : 'y',
      line: { color: colors[key], width: key === 'delinquency_30d_pct' ? 3.5 : 2, dash: isVix ? 'dot' : 'solid' },
      hovertemplate: isVix ? '%{y:.1f}' : '%{y:.2f}%'
    });
  });
  var shapes = data.bands.map(function (band) {
    return { type: 'rect', xref: 'x', yref: 'paper', x0: band.start, x1: band.end, y0: 0, y1: 1,
      line: { width: 0 }, layer: 'below',
      fillcolor: band.regime === 'hiking' ? 'rgba(220,38,38,0.10)' : 'rgba(37,99,235,0.10)' };
  });

  var chart = document.getElementById('timeseries');
  Plotly.newPlot(chart, traces, {
    font: font, shapes: shapes, hovermode: 'x unified', paper_bgcolor: '#fff', plot_bgcolor: '#fff',
    margin: { l: 55, r: 55, t: 50, b: 40 },
    legend: { orientation: 'h', x: 1, xanchor: 'right', y: 1.13 },
    xaxis: { type: 'date', gridcolor: grid, hoverformat: '%b %Y',
      rangeselector: { x: 0, y: 1.06, buttons: [
        { count: 3, label: '3Y', step: 'year', stepmode: 'backward' },
        { count: 5, label: '5Y', step: 'year', stepmode: 'backward' },
        { step: 'all', label: 'All' } ] } },
    yaxis: { title: { text: 'Percent' }, gridcolor: grid, rangemode: 'tozero' },
    yaxis2: { title: { text: 'VIX index' }, overlaying: 'y', side: 'right', showgrid: false, rangemode: 'tozero' }
  }, config).then(function () {
    // Plotly keeps the full-history y range on x zoom, so refit it to the visible window.
    function visibleMax(keys, start, end) {
      var max = 0;
      keys.forEach(function (key) {
        data.series[key].forEach(function (value, i) {
          var t = Date.parse(data.dates[i]);
          if (value !== null && t >= start && t <= end && value > max) { max = value; }
        });
      });
      return max;
    }
    chart.on('plotly_relayout', function (event) {
      var changed = Object.keys(event).some(function (k) { return k.indexOf('xaxis.') === 0; });
      if (!changed) { return; }
      if (event['xaxis.autorange']) {
        Plotly.relayout(chart, { 'yaxis.autorange': true, 'yaxis2.autorange': true });
        return;
      }
      var range = chart.layout.xaxis.range.map(function (d) { return Date.parse(String(d).slice(0, 10)); });
      var left = visibleMax(percentKeys, range[0], range[1]);
      var right = visibleMax(['vix_mean'], range[0], range[1]);
      if (left && right) {
        Plotly.relayout(chart, { 'yaxis.range': [0, left * 1.08], 'yaxis2.range': [0, right * 1.08] });
      }
    });
  });

  var lagLabels = data.lags.map(function (l) { return l + 'M'; });
  var lagTraces = ['UNRATE', 'vix_mean', 'delinquency_30d_pct'].map(function (key) {
    return { x: lagLabels, y: data.univariate.map(function (r) { return r[key]; }),
      name: 'r: ' + data.labels[key], type: 'scatter', mode: 'lines+markers',
      line: { color: colors[key], width: 2 }, marker: { size: 7 }, hovertemplate: '%{y:.3f}' };
  });
  var r2 = data.ols.map(function (r) { return r.r_squared; });
  lagTraces.push({ x: lagLabels, y: r2, name: 'OLS R²', type: 'scatter', mode: 'lines+markers',
    xaxis: 'x', yaxis: 'y2', line: { color: '#4F46E5', width: 3 },
    marker: { size: data.lags.map(function (l) { return l === data.best.multivariate_by_r_squared ? 15 : 8; }),
      symbol: data.lags.map(function (l) { return l === data.best.multivariate_by_r_squared ? 'star' : 'circle'; }) },
    hovertemplate: '%{y:.3f}' });

  var bestR2Lag = data.best.multivariate_by_r_squared;
  var rawLag = data.best.univariate_by_abs_correlation.delinquency_30d_pct;
  var rawValue = data.univariate[data.lags.indexOf(rawLag)].delinquency_30d_pct;
  var bestR2 = r2[data.lags.indexOf(bestR2Lag)];
  var validR2 = r2.filter(function (v) { return v !== null; });
  var r2Floor = Math.max(0, Math.floor((Math.min.apply(null, validR2) - 0.03) * 20) / 20);

  Plotly.newPlot('lag', lagTraces, {
    font: font, hovermode: 'x unified', paper_bgcolor: '#fff', plot_bgcolor: '#fff',
    margin: { l: 60, r: 20, t: 45, b: 55 },
    legend: { orientation: 'h', y: 1.1 },
    xaxis: { anchor: 'y2', type: 'category', title: { text: 'FEDFUNDS lag', standoff: 10 } },
    yaxis: { domain: [0.46, 1], title: { text: 'Pearson r' }, gridcolor: grid, range: [-1, 1.25] },
    yaxis2: { domain: [0, 0.36], title: { text: 'R² (axis truncated)' }, gridcolor: grid, range: [r2Floor, 1.04] },
    annotations: [
      { x: rawLag + 'M', y: rawValue, yref: 'y', text: 'Raw r peak: ' + rawLag + 'M', ax: 0, ay: -28 },
      { x: bestR2Lag + 'M', y: bestR2, yref: 'y2', text: '<b>R² peak: ' + bestR2Lag + 'M</b>', ax: 55, ay: 20 }
    ]
  }, config);

  var rolling = [
    ['fedfunds_vs_unrate', 'UNRATE'], ['fedfunds_vs_vix', 'vix_mean'],
    ['fedfunds_vs_delinquency', 'delinquency_30d_pct']
  ].map(function (pair) {
    return line(pair[1], 'vs ' + data.labels[pair[1]], data.series[pair[0]], { hovertemplate: '%{y:.2f}' });
  });
  var firstValid = data.series.fedfunds_vs_unrate.findIndex(function (v) { return v !== null; });
  Plotly.newPlot('rolling', rolling, {
    font: font, shapes: shapes, hovermode: 'x unified', paper_bgcolor: '#fff', plot_bgcolor: '#fff',
    margin: { l: 55, r: 20, t: 20, b: 40 },
    legend: { orientation: 'h', y: -0.12 },
    xaxis: { type: 'date', gridcolor: grid, hoverformat: '%b %Y',
      range: [data.dates[Math.max(firstValid, 0)], data.dates[data.dates.length - 1]] },
    yaxis: { title: { text: 'Correlation with Fed Funds' }, range: [-1.05, 1.05], gridcolor: grid,
      zeroline: true, zerolinecolor: '#94A3B8' }
  }, config);
})();
"""

PAGE = Template(
    """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title</title>
<script src="$plotly_cdn" charset="utf-8"></script>
<style>$styles</style>
</head>
<body>
<header><div class="wrap">
<h1>$title</h1>
<div class="meta">
<span class="coverage">Coverage: $coverage</span>
<span>Production publish target: <code>$publish_target</code> · $served_via</span>
<span>Portfolio data: $classification</span>
</div>
</div></header>
<main class="wrap">
<section class="kpis" aria-label="Key indicators">
$kpi_cards
</section>
<section class="card">
<h2>Macro and Portfolio Time Series</h2>
<div class="note">Policy-rate regime:<span class="swatch hike"></span>Hiking<span class="swatch cut"></span>Cutting
· Unshaded: holding or unclassified · Left axis percent, right axis VIX</div>
<div id="timeseries"></div>
</section>
<section class="row">
<div class="card">
<h2>Lag Transmission Analysis</h2>
<div class="note">Top: univariate Pearson r of lagged Fed funds with each series. Bottom: R² of
$formula. Sample $sample.</div>
<div id="lag"></div>
$lag_table
</div>
<div class="card">
<h2>$window-Month Rolling Correlations</h2>
<div class="note">Fed funds against each series, same-month values. Shading shows rate regime.
Gaps mark windows where correlation is undefined (an input did not change).</div>
<div id="rolling"></div>
</div>
</section>
<section class="row">
<div class="card takeaways">
<h2>Executive Takeaways</h2>
<ol>$takeaways</ol>
</div>
<aside class="card governance">
<h2>Model Risk &amp; Governance Notes</h2>
<ul>$caveats</ul>
<p class="recommendation"><strong>Recommended next step:</strong> $recommendation</p>
</aside>
</section>
</main>
<footer><div class="wrap">$footer</div></footer>
<script type="application/json" id="chart-data">$chart_data</script>
<script>$script</script>
</body>
</html>
"""
)


def render_dashboard(summary: dict[str, Any]) -> str:
    """Return the complete dashboard HTML for a summary dictionary."""
    lineage = summary["lineage"]
    lag = summary["lag_analysis"]
    window = lineage["analysis_window"]
    target = lineage["aws_production_mapping"]["data_sources"]["exec_dashboards"]

    return PAGE.substitute(
        title=escape(TITLE),
        plotly_cdn=PLOTLY_CDN,
        styles=STYLES,
        coverage=f"{window['start'][:7]} to {window['end'][:7]}",
        publish_target=escape(target["s3_uri"]),
        served_via=escape(target["served_via"]),
        classification=escape(lineage["portfolio"]["data_classification"]),
        kpi_cards=_kpi_cards(summary),
        formula=escape(lag["multivariate_ols"]["formula"]),
        sample=f"{lag['sample']['start'][:7]} to {lag['sample']['end'][:7]} "
        f"(n = {lag['sample']['n_obs']})",
        lag_table=_lag_table(lag),
        window=lineage["methodology"]["rolling_correlation_window_months"],
        takeaways="".join(
            f"<li><strong>{escape(head)}</strong> {escape(detail)}</li>"
            for head, detail in build_takeaways(summary)
        ),
        caveats="".join(f"<li>{escape(c)}</li>" for c in lag["caveats"]),
        recommendation=escape(_model_risk_recommendation(lag)),
        footer=_lineage_footer(summary),
        chart_data=_chart_data(summary),
        script=SCRIPT,
    )


def build_dashboard(
    summary_path: Path = SUMMARY_PATH, output_path: Path = DASHBOARD_PATH
) -> Path:
    """Render the summary JSON to an HTML file and return its path."""
    html = render_dashboard(load_summary(summary_path))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    return output_path


def main() -> None:
    path = build_dashboard()
    size = path.stat().st_size
    print(f"Wrote {path.relative_to(fred_client.ROOT).as_posix()}")
    print(f"Size: {size:,} bytes ({size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
