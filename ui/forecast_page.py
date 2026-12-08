"""Dashboard page: next-month NDWI forecast for the 13 trained peatland sites.

Uses the bundled training data in data/forecast/ (real accepted NDWI and
monthly Open-Meteo weather) and the model in models/ndwi_forecast_monthly.json.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from peat_ndwi.forecast import (
    ForecastError, Forecast, build_inputs, forecast_next_month, load_model, monthly_ndwi, shift_month,
)  # fmt: skip

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "forecast"
DEFAULT_SITE = "wurzacher_ried"
WEATHER_COLUMNS = ["rain_mm", "et0_mm", "temp_mean_c"]
INPUT_LABELS = {
    "ndwi_this_month": "NDWI this month (median)",
    "ndwi_next_month_last_year": "NDWI of the target month, last year",
    "month_of_year": "Month",
    "rain_mm": "Rain this month (mm)",
    "et0_mm": "Evapotranspiration this month (mm)",
    "temp_mean_c": "Mean temperature this month (°C)",
    "rain_3m": "Rain, last 3 months (mm)",
    "et0_3m": "Evapotranspiration, last 3 months (mm)",
}


def month_label(month: str, fmt: str = "%b %Y") -> str:
    """month_label("2024-06") -> "Jun 2024"."""
    return datetime.strptime(month, "%Y-%m").strftime(fmt)


def month_start(month: str) -> datetime:
    return datetime.strptime(month, "%Y-%m")


@st.cache_data
def load_forecast_data() -> tuple[dict, dict, dict]:
    """Observations, monthly weather and names per site."""
    ndwi = pd.read_csv(DATA_DIR / "ndwi_all_sites.csv")
    ndwi = ndwi[ndwi["status"] == "accepted"]
    obs = {
        site: [(date.fromisoformat(d), float(v)) for d, v in zip(g["date"], g["ndwi_median"])]
        for site, g in ndwi.groupby("site_id")
    }
    w = pd.read_csv(DATA_DIR / "weather_monthly_all_sites.csv")
    weather = {
        site: {r.month: {c: float(getattr(r, c)) for c in WEATHER_COLUMNS} for r in g.itertuples()}
        for site, g in w.groupby("site_id")
    }
    names = pd.read_csv(DATA_DIR / "sites.csv").set_index("site_id")["name"].to_dict()
    return obs, weather, names


def trained_site_at(lat: float, lon: float, max_m: float = 500) -> str | None:
    """The trained site within max_m metres of a point, or None."""
    sites = pd.read_csv(DATA_DIR / "sites.csv")
    best, best_m = None, max_m
    for s in sites.itertuples():
        # short distances: 1° latitude ≈ 111 km, longitude shrinks with cos(latitude)
        dy = (s.lat - lat) * 111_320
        dx = (s.lon - lon) * 111_320 * math.cos(math.radians(lat))
        d = math.hypot(dx, dy)
        if d <= best_m:
            best, best_m = s.site_id, d
    return best


def possible_months(model: dict, site: str, ndwi_by_month: dict, weather: dict) -> list[str]:
    """Months (April-September) for which all inputs exist, newest first."""
    months = []
    for month in sorted(ndwi_by_month, reverse=True):
        try:
            build_inputs(model, site, month, ndwi_by_month, weather)
            months.append(month)
        except ForecastError:
            pass
    return months


def forecast_chart(ndwi_by_month: dict, f: Forecast, real: float | None) -> go.Figure:
    first_year = int(f.target_month[:4]) - 3
    history = sorted((m, v) for m, v in ndwi_by_month.items() if int(m[:4]) >= first_year and m <= f.from_month)
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=[month_start(m) for m, _ in history], y=[v for _, v in history],
        mode="markers", name="real monthly NDWI", marker={"size": 7, "color": "#2563EB"},
        hovertemplate="%{x|%b %Y}<br>NDWI %{y:.3f}<extra></extra>",
    ))  # fmt: skip
    target_x = [month_start(f.target_month)]
    fig.add_trace(go.Scatter(
        x=target_x, y=[f.ndwi], mode="markers", name=f"forecast ± {f.typical_error}",
        marker={"size": 12, "color": "#DC2626", "symbol": "diamond"},
        error_y={"type": "constant", "value": f.typical_error, "color": "#DC2626", "thickness": 1.5},
        hovertemplate="%{x|%b %Y}<br>forecast %{y:.3f}<extra></extra>",
    ))  # fmt: skip
    if real is not None:
        fig.add_trace(go.Scatter(
            x=target_x, y=[real], mode="markers", name="real value (known)",
            marker={"size": 11, "color": "#16A34A", "symbol": "circle-open", "line": {"width": 2}},
            hovertemplate="%{x|%b %Y}<br>real %{y:.3f}<extra></extra>",
        ))  # fmt: skip
    fig.update_layout(
        height=360, margin={"l": 10, "r": 10, "t": 10, "b": 10}, yaxis_title="Monthly median NDWI",
        legend={"orientation": "h", "y": -0.15}, plot_bgcolor="white",
    )  # fmt: skip
    fig.update_yaxes(gridcolor="#E5E7EB")
    return fig


def forecast_page() -> None:
    model = load_model()
    obs, weather, names = load_forecast_data()

    st.markdown("## Next-month NDWI forecast")
    st.caption(
        f"{model['model']} · trained on {model['trained_on_years']} for {len(model['sites'])} German peatlands · "
        f"typical error (test 2025–2026): ±{model['metrics']['test_MAE']} NDWI · "
        "available only for the trained sites, May to October."
    )

    with st.sidebar:
        # The dashboard sets forecast_site to the site of the selected run (see app.py).
        if st.session_state.get("forecast_site") not in model["sites"]:
            st.session_state.forecast_site = DEFAULT_SITE if DEFAULT_SITE in model["sites"] else model["sites"][0]
        site = st.selectbox("Site", model["sites"], key="forecast_site", format_func=lambda s: names.get(s, s))
        ndwi_by_month = monthly_ndwi(obs.get(site, []))
        months = possible_months(model, site, ndwi_by_month, weather.get(site, {}))
        if not months:
            st.warning("Not enough data for a forecast at this site.")
            st.stop()
        month = st.selectbox(
            "Forecast from month", months,
            format_func=lambda m: f"{month_label(m)} → {month_label(shift_month(m, 1))}",
        )  # fmt: skip

    f = forecast_next_month(model, site, month, obs[site], weather[site])
    real = ndwi_by_month.get(f.target_month)
    target_label = month_label(f.target_month, "%B %Y")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"Forecast for {target_label}", f"{f.ndwi:.3f}", help="Predicted median NDWI of the month")
    k2.metric("Likely range", f"{f.ndwi - f.typical_error:.3f} to {f.ndwi + f.typical_error:.3f}",
              help="Forecast ± the model's typical error (test MAE)")
    k3.metric(f"NDWI {month_label(month)}", f"{f.inputs['ndwi_this_month']:.3f}",
              f"{f.ndwi - f.inputs['ndwi_this_month']:+.3f} forecast change", delta_color="off")
    if real is None:
        k4.metric("Real value", "not known yet")
    else:
        k4.metric("Real value", f"{real:.3f}", f"error {f.ndwi - real:+.3f}", delta_color="off")

    chart_col, input_col = st.columns([7, 5], gap="medium")
    with chart_col:
        st.plotly_chart(forecast_chart(ndwi_by_month, f, real), use_container_width=True)
        st.caption("Blue: real monthly NDWI (median of clear images, April–October). Red: forecast with its typical error. "
                   "Green circle: the real value of the forecast month, when it is already known.")
    with input_col:
        st.markdown("**Inputs used**")
        rows = [{"input": label, "value": f"{f.inputs[key]:.3f}" if key.startswith("ndwi") else f"{f.inputs[key]:g}"}
                for key, label in INPUT_LABELS.items()]
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        st.caption("Less negative NDWI = wetter. Every input is from the forecast month or earlier; "
                   "only real satellite values are used, no interpolated ones.")


def run_site(manifest: dict) -> str | None:
    """The trained site of a point run (one box), or None for any other run."""
    boxes = manifest.get("config", {}).get("boxes") or []
    if len(boxes) == 1 and "center_lat" in boxes[0]:
        return trained_site_at(boxes[0]["center_lat"], boxes[0]["center_lon"])
    return None


def run_forecast_box(site: str, observations: list[tuple[date, float]]) -> None:
    """Small next-month forecast for a run of a trained site, from the run's own satellite values."""
    model = load_model()
    _, weather, _ = load_forecast_data()
    ndwi_by_month = monthly_ndwi(observations)
    months = possible_months(model, site, ndwi_by_month, weather.get(site, {}))

    st.markdown("**Next-month forecast** <span style='font-size:11px;color:#64748B'>(linear regression)</span>",
                unsafe_allow_html=True)
    if not months:
        st.info("Not enough data in this run for a forecast: it needs a clear image in an April–September month "
                "and in the month after it one year earlier.")
        return
    month = months[0]  # the newest month with all inputs
    f = forecast_next_month(model, site, month, observations, weather[site])
    real = ndwi_by_month.get(f.target_month)

    c1, c2 = st.columns(2)
    c1.metric(f"Forecast for {month_label(f.target_month, '%B %Y')}", f"{f.ndwi:.3f}",
              f"± {f.typical_error} typical error", delta_color="off")
    if real is None:
        c2.metric("Real value", "not known yet")
    else:
        c2.metric("Real value", f"{real:.3f}", f"error {f.ndwi - real:+.3f}", delta_color="off")
    st.caption(f"From {month_label(month, '%B %Y')}: this run's satellite images (monthly median "
               f"{f.inputs['ndwi_this_month']:.3f}) and Open-Meteo weather. Other months: 📈 Forecast in the sidebar.")
