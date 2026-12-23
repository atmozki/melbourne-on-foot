"""Melbourne on Foot: pedestrian traffic across the Melbourne CBD.

Reads the Parquet marts produced by the dbt project in transform/.
Run from the repo root with: streamlit run app/streamlit_app.py
"""

from datetime import timedelta
from html import escape
from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go
import pydeck as pdk
import streamlit as st
from insights import balanced_forecast, matched_week, score_history, wape

MARTS_DIR = Path(__file__).resolve().parents[1] / "data" / "marts"

TEAL = "#72d4bf"
GOLD = "#edc477"
GOLD_SOFT = "rgba(223, 185, 96, 0.18)"
PANEL = "#161B24"
TEXT = "#E6E8EC"
MUTED = "#a6afbd"
DAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

st.set_page_config(
    page_title="Melbourne on Foot",
    page_icon="\U0001f6b6",
    layout="wide",
)

st.html(Path(__file__).with_name("style.css"))


@st.cache_data(ttl=3600, show_spinner=False)
def load_forecast() -> tuple[pd.DataFrame, pd.DataFrame] | None:
    fc_path = MARTS_DIR / "mart_forecast.parquet"
    metrics_path = MARTS_DIR / "mart_forecast_metrics.parquet"
    if not fc_path.exists() or not metrics_path.exists():
        return None
    fc = pd.read_parquet(fc_path)
    fc["sensing_date"] = pd.to_datetime(fc["sensing_date"])
    fc["ts"] = fc["sensing_date"] + pd.to_timedelta(fc["hour_of_day"], unit="h")
    return fc, pd.read_parquet(metrics_path)


@st.cache_data(ttl=3600, show_spinner=False)
def load_marts() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    with duckdb.connect() as con:
        daily = con.read_parquet(str(MARTS_DIR / "mart_daily_location.parquet")).df()
        sensors = con.read_parquet(str(MARTS_DIR / "dim_sensors.parquet")).df()
        profile = con.read_parquet(str(MARTS_DIR / "mart_hourly_profile.parquet")).df()
    daily["sensing_date"] = pd.to_datetime(daily["sensing_date"])
    return daily, sensors, profile


def base_layout(fig: go.Figure, height: int = 380) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Inter", "color": TEXT, "size": 12},
        hoverlabel={"bgcolor": PANEL, "font_color": TEXT, "bordercolor": GOLD},
        xaxis={"gridcolor": "rgba(255,255,255,0.06)", "zeroline": False},
        yaxis={"gridcolor": "rgba(255,255,255,0.06)", "zeroline": False},
        showlegend=False,
    )
    return fig


def readings(*values):
    blocks = []
    for title, value, context, accent in values:
        tone = "accent" if accent else ""
        blocks.append(
            f'<div class="reading"><span>{escape(title)}</span>'
            f'<strong class="{tone}">{escape(value)}</strong>'
            f"<small>{escape(context)}</small></div>"
        )
    st.html('<div class="readings">' + "".join(blocks) + "</div>")


def note(text):
    st.html(f'<p class="note">{escape(text)}</p>')


def legend(fig):
    fig.update_layout(
        showlegend=True,
        legend={"orientation": "h", "x": 0, "y": 1.03, "yanchor": "bottom", "font": {"size": 12}},
        margin={"t": 55},
    )
    fig.update_yaxes(tickformat="~s", rangemode="tozero")
    fig.update_xaxes(showgrid=False)
    return fig


def plot(fig):
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "scrollZoom": False})


def line(fig, data, field, name, color, dash="solid"):
    fig.add_trace(
        go.Scatter(
            x=data.index,
            y=data[field],
            name=name,
            mode="lines+markers",
            connectgaps=False,
            line={"color": color, "width": 2.5, "dash": dash},
            marker={"size": 6},
            hovertemplate="%{x|%a %d %b}<br>" + name + " · %{y:,.0f}<extra></extra>",
        )
    )


def comparison(model, baseline):
    if pd.isna(model) or pd.isna(baseline) or baseline == 0:
        return "No comparison available"
    change = 1 - model / baseline
    return (
        f"{abs(change):.1%} {'lower' if change >= 0 else 'higher'} error than repeating last week’s counts"
    )


def percentage(value):
    return f"{value:.1%}" if pd.notna(value) else "—"


daily, sensors, profile = load_marts()
coverage = daily.groupby("sensing_date")["hours_reported"].sum().sort_index()
threshold = coverage.tail(28).median() * 0.8
latest_date = coverage[coverage >= threshold].index.max()
daily = daily[daily.sensing_date <= latest_date]
now = pd.Timestamp.now(tz="Australia/Melbourne").tz_localize(None)
today = now.normalize()
forecast, fc_metrics = load_forecast() or (None, None)
if forecast is not None:
    forecast = forecast[forecast.sensing_date > latest_date].copy()
    forecast = forecast.merge(sensors[["location_id", "location_name"]], on="location_id", how="left")
has_fc = forecast is not None and not forecast.empty
current = has_fc and forecast.sensing_date.max() >= today
latest = daily[daily.sensing_date == latest_date]
week = daily[daily.sensing_date > latest_date - timedelta(days=7)]
busiest = week.groupby("location_name").daily_count.sum().sort_values(ascending=False)
paired = matched_week(daily, latest_date)

st.html(f"""
<div class="mast">
  <div><h1>Melbourne <em>on Foot</em></h1>
  <p>Where people walk in Melbourne’s CBD and when the streets are busiest.</p></div>
  <small>Observations through {latest_date:%d %b %Y} <br>
  <b>{"Forecast to " + forecast.sensing_date.max().strftime("%d %b %Y") if current else "Weekly sensor report"}</b></small>
</div>
""")
home, places, trends, accuracy = st.tabs(["This week", "Locations", "Trends", "Accuracy"])

with home:
    prior = paired.prior.sum()
    change = f"{paired.daily_count.sum() / prior - 1:+.1%}" if prior else "—"
    peak = None
    if current:
        remaining = forecast[forecast.ts >= now]
        if len(remaining):
            peak = remaining.loc[remaining.p50.idxmax()]
    readings(
        ("Daily count", f"{latest.daily_count.sum():,.0f}", latest_date.strftime("%A, %d %B"), False),
        ("Weekly change", change, f"Across {paired.sensing_date.nunique()} matched days", True),
        ("Reporting sensors", str(latest.location_id.nunique()), f"On {latest_date:%d %B}", False),
        ("Peak forecast", f"{peak.ts:%H:%M}", f"{peak.ts:%a %d %b} · {peak.location_name}", True)
        if peak is not None
        else ("Days reported", f"{week.sensing_date.nunique()} of 7", "Latest week", False),
    )
    main, side = st.columns([1.8, 1], gap="large")
    with main:
        st.subheader("Citywide foot traffic")
        note("Daily sensor counts and the latest model estimates. Gaps mark missing days.")
        fig = go.Figure()
        dates = pd.date_range(end=latest_date, periods=14)
        actual = daily.groupby("sensing_date")[["daily_count"]].sum().reindex(dates)
        line(fig, actual, "daily_count", "Observed", GOLD)
        # Split the fill at missing dates to avoid suggesting traffic fell to zero.
        for _, seq in actual.dropna().groupby(actual.daily_count.isna().cumsum()):
            fig.add_trace(
                go.Scatter(
                    x=seq.index,
                    y=seq.daily_count,
                    mode="lines",
                    line={"width": 0},
                    showlegend=False,
                    hoverinfo="skip",
                    fill="tozeroy",
                    fillcolor="rgba(237,196,119,0.09)",
                )
            )
        if has_fc:
            estimates = forecast.groupby("sensing_date")[["p50"]].sum()
            line(fig, estimates, "p50", "Model estimate", TEAL, "dot")
            if estimates.index.min() <= today <= estimates.index.max():
                fig.add_vline(x=today, line={"width": 1, "dash": "dash", "color": MUTED})
                fig.add_annotation(
                    x=today,
                    y=1,
                    yref="paper",
                    text="Today",
                    showarrow=False,
                    yshift=10,
                    font={"color": MUTED, "size": 11},
                )
        fig = legend(base_layout(fig, height=318))
        fig.update_xaxes(tickformat="%d %b", dtick=4 * 86400000, tick0=dates[0], fixedrange=True)
        fig.update_yaxes(fixedrange=True)
        plot(fig)
        if has_fc:
            issued = forecast.generated_at.max().tz_convert("Australia/Melbourne")
            note(
                f"Model run on {issued:%d %b at %H:%M} Melbourne time. The dotted line sums hourly medians, "
                "including estimates for elapsed days awaiting counts. Reporting coverage varies."
            )
        if not current:
            st.info("No upcoming predictions are available. Check back after the next weekly refresh.")
    with side:
        st.subheader("Busiest locations")
        note(f"Recorded counts · {week.sensing_date.min():%d %b} to {latest_date:%d %b}")
        ranking = "".join(
            f'<div class="rank"><b>{i:02d}</b><span>{escape(str(name))}</span>'
            f'<strong>{n:,.0f}</strong><i style="--w:{n / max(busiest.iloc[0], 1) * 100:.2f}%"></i></div>'
            for i, (name, n) in enumerate(busiest.head(5).items(), 1)
        )
        st.html('<div style="margin-top:1rem">' + ranking + "</div>")

    st.subheader("This week in Melbourne")
    insights = []
    if peak is not None:
        insights.append(
            (
                "Peak hour ahead",
                (
                    f"{peak.location_name} has the highest remaining hourly estimate, "
                    f"with {peak.p50:,.0f} crossings between {peak.ts:%H:%M} and "
                    f"{peak.ts + pd.Timedelta(hours=1):%H:%M} on {peak.ts:%A %d %b}."
                ),
            )
        )
    grouped = paired.groupby("location_id").agg(
        name=("location_name", "first"),
        n=("prior", "size"),
        now=("daily_count", "sum"),
        previous=("prior", "sum"),
    )
    eligible = grouped[(grouped.n == paired.sensing_date.nunique()) & (grouped.previous > 0)].copy()
    eligible["delta"] = eligible["now"] - eligible.previous
    for title, rows, word in [
        ("Biggest increase", eligible[eligible.delta > 0].nlargest(1, "delta"), "more"),
        ("Biggest drop", eligible[eligible.delta < 0].nsmallest(1, "delta"), "fewer"),
    ]:
        for row in rows.itertuples():
            insights.append(
                (
                    title,
                    (
                        f"{row.name.removeprefix('Mounted on Toilet - ')} recorded {abs(row.delta):,.0f} {word} crossings "
                        f"({row.delta / row.previous:+.1%}) than on the same {row.n} days a week earlier."
                    ),
                )
            )
    if insights:
        st.html(
            '<div class="notes">'
            + "".join(
                f'<article><div class="cap">{title}</div>{escape(body)}</article>'
                for title, body in insights
            )
            + "</div>"
        )
    with st.expander("How the weekly change is calculated"):
        st.write(
            "We compare a sensor with itself on the same weekday a week earlier. Both days must "
            "have 24 reported hours. Location rankings by change require all matched dates."
        )
        dates_used = sorted(paired.sensing_date.unique())
        st.write(
            f"{len(paired):,} matched sensor-days across {paired.location_id.nunique()} locations. "
            "Dates included — "
            + (", ".join(pd.Timestamp(d).strftime("%d %b") for d in dates_used) or "none")
        )
    if current and peak is not None:
        st.subheader("Plan for a busy day")
        full = balanced_forecast(remaining[remaining.sensing_date > today])
        if not full.empty:
            choices = sorted(full.sensing_date.unique())
            target = st.selectbox(
                "Forecast date", choices, format_func=lambda x: pd.Timestamp(x).strftime("%A %d %B")
            )
            by_day = full[full.sensing_date == target]
            totals = by_day.groupby("location_id").p50.sum().nlargest(10)
            peaks = (
                by_day.loc[by_day.groupby("location_id").p50.idxmax()]
                .set_index("location_id")
                .loc[totals.index]
            )
            table = pd.DataFrame(
                {
                    "Location": peaks.location_name,
                    "Expected crossings": totals.round().astype(int),
                    "Busiest hour": peaks.ts.dt.strftime("%H:%M"),
                    "Peak count": peaks.p50.round().astype(int),
                }
            )
            note(
                f"Top ten of {by_day.location_id.nunique()} locations with complete hourly estimates across the remaining full days."
            )
            st.dataframe(table, hide_index=True, width="stretch")

with places:
    # ---------------------------------------------------------------- location explorer
    st.subheader("Explore a location")
    options = daily.groupby("location_id").location_name.first().sort_values()
    default = week.groupby("location_id").daily_count.sum().idxmax()
    chosen = st.selectbox(
        "Location",
        options.index.tolist(),
        index=options.index.get_loc(default),
        format_func=lambda key: f"{options[key]} · {key}",
        label_visibility="collapsed",
    )
    loc_col1, loc_col2 = st.columns(2)

    loc_daily = daily[daily["location_id"] == chosen].sort_values("sensing_date")
    loc_daily = loc_daily[loc_daily["sensing_date"] > latest_date - timedelta(days=365)]
    loc_daily = loc_daily.set_index("sensing_date").asfreq("D").reset_index()
    loc_daily["rolling7"] = loc_daily["daily_count"].rolling(7, min_periods=1).mean()

    with loc_col1:
        st.markdown("**Daily traffic, last 12 months**")
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=loc_daily["sensing_date"],
                y=loc_daily["daily_count"],
                mode="lines",
                line={"color": "rgba(223,185,96,0.25)", "width": 1},
                hovertemplate="%{x|%a %d %b %Y}<br>%{y:,.0f}<extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=loc_daily["sensing_date"],
                y=loc_daily["rolling7"],
                mode="lines",
                line={"color": GOLD, "width": 2.2},
                hovertemplate="%{x|%a %d %b %Y}<br>7 day average: %{y:,.0f}<extra></extra>",
            )
        )
        fig = base_layout(fig, height=320)
        fig.update_yaxes(tickformat="~s")
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    loc_profile = profile[profile["location_id"] == chosen].copy()
    loc_profile["weight"] = loc_profile["avg_count"] * loc_profile["n_observations"]
    if not len(loc_profile):
        loc_col2.info("No recent readings for this location.")
    by_type = (
        loc_profile.groupby(["is_weekend", "hour_of_day"])[["weight", "n_observations"]]
        .sum()
        .assign(avg_count=lambda t: t.weight / t.n_observations)
        .reset_index()
    )

    with loc_col2:
        st.markdown("**Hourly profile, last 90 days**")
        fig = go.Figure()
        for is_weekend, label, color in [
            (False, "Weekdays", GOLD),
            (True, "Weekends", "#7BA7BC"),
        ]:
            subset = by_type[by_type["is_weekend"] == is_weekend]
            fig.add_trace(
                go.Scatter(
                    x=subset["hour_of_day"],
                    y=subset["avg_count"],
                    mode="lines",
                    name=label,
                    line={"color": color, "width": 2.2},
                    hovertemplate=label + " %{x}:00<br>%{y:,.0f} pedestrians per hour<extra></extra>",
                )
            )
        fig = base_layout(fig, height=320)
        fig.update_layout(showlegend=True, legend={"orientation": "h", "y": 1.1})
        fig.update_xaxes(tickvals=list(range(0, 24, 3)), ticktext=[f"{h:02d}:00" for h in range(0, 24, 3)])
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    if has_fc:
        loc_fc = forecast[forecast["location_id"] == chosen]
        loc_fc = loc_fc.sort_values("ts")
        if len(loc_fc):
            loc_fc = (
                loc_fc.set_index("ts")
                .reindex(pd.date_range(loc_fc.ts.min(), loc_fc.ts.max(), freq="h"))
                .rename_axis("ts")
                .reset_index()
            )
            st.markdown("**Model estimates by hour**")
            st.markdown(
                '<p class="section-note">Median forecast with the model\'s 10th to 90th '
                "percentile range.</p>",
                unsafe_allow_html=True,
            )
            fig = go.Figure()
            fig.add_trace(
                go.Scatter(
                    x=loc_fc["ts"],
                    y=loc_fc["p90"],
                    mode="lines",
                    line={"width": 0},
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=loc_fc["ts"],
                    y=loc_fc["p10"],
                    mode="lines",
                    line={"width": 0},
                    fill="tonexty",
                    fillcolor=GOLD_SOFT,
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=loc_fc["ts"],
                    y=loc_fc["p50"],
                    mode="lines",
                    line={"color": GOLD, "width": 2.2},
                    customdata=loc_fc[["p10", "p90"]],
                    hovertemplate="%{x|%a %d %b, %H:00}<br>%{y:,.0f} pedestrians "
                    "(%{customdata[0]:,.0f}–%{customdata[1]:,.0f})<extra></extra>",
                )
            )
            fig = base_layout(fig, height=300)
            fig.update_yaxes(tickformat="~s")
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


with trends:
    # ---------------------------------------------------------------- map + top locations
    map_col, rank_col = st.columns([1.15, 1])

    last28 = daily[daily["sensing_date"] > latest_date - timedelta(days=28)]
    per_location = (
        last28.groupby(["location_id", "location_name"], as_index=False)
        .agg(
            avg_daily=("daily_count", "mean"),
            latitude=("latitude", "first"),
            longitude=("longitude", "first"),
        )
        .dropna(subset=["latitude", "longitude"])
    )
    per_location["radius"] = (per_location["avg_daily"] ** 0.5) * 0.55
    per_location["avg_label"] = per_location["avg_daily"].map(lambda v: f"{v:,.0f}")

    with map_col:
        st.subheader("Where the city walks")
        st.markdown(
            '<p class="section-note">Average pedestrians per day over the last 28 days. '
            "Bigger circles mean busier footpaths.</p>",
            unsafe_allow_html=True,
        )
        layer = pdk.Layer(
            "ScatterplotLayer",
            per_location,
            get_position=["longitude", "latitude"],
            get_radius="radius",
            radius_min_pixels=3,
            radius_max_pixels=26,
            get_fill_color=[223, 185, 96, 165],
            get_line_color=[12, 15, 20, 200],
            line_width_min_pixels=1,
            stroked=True,
            pickable=True,
        )
        st.pydeck_chart(
            pdk.Deck(
                layers=[layer],
                initial_view_state=pdk.ViewState(
                    latitude=-37.8142, longitude=144.9632, zoom=13.4, pitch=30, bearing=0
                ),
                map_provider="carto",
                map_style="dark",
                tooltip={"html": "<b>{location_name}</b><br/>{avg_label} pedestrians per day"},
            ),
            height=430,
        )

    with rank_col:
        st.subheader("Busiest locations")
        st.markdown(
            '<p class="section-note">Total pedestrians over the last 28 days.</p>',
            unsafe_allow_html=True,
        )
        top10 = last28.groupby("location_name")["daily_count"].sum().sort_values(ascending=True).tail(10)
        fig = go.Figure(
            go.Bar(
                x=top10.values,
                y=top10.index,
                orientation="h",
                marker={"color": GOLD, "line": {"width": 0}},
                hovertemplate="%{y}<br>%{x:,.0f} pedestrians<extra></extra>",
            )
        )
        fig = base_layout(fig, height=430)
        fig.update_xaxes(tickformat="~s")
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # ---------------------------------------------------------------- citywide trend
    st.subheader("The citywide pulse")
    window = st.radio(
        "Range",
        ["90 days", "6 months", "1 year", "All"],
        horizontal=True,
        label_visibility="collapsed",
    )
    days = {"90 days": 90, "6 months": 182, "1 year": 365, "All": 10_000}[window]

    citywide = daily.groupby("sensing_date", as_index=False)["daily_count"].sum()
    citywide = citywide[citywide["sensing_date"] > latest_date - timedelta(days=days)]
    citywide = citywide.set_index("sensing_date").asfreq("D").reset_index()
    citywide["rolling7"] = citywide["daily_count"].rolling(7, min_periods=1).mean()

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=citywide["sensing_date"],
            y=citywide["daily_count"],
            mode="lines",
            line={"color": "rgba(223,185,96,0.30)", "width": 1},
            hovertemplate="%{x|%a %d %b %Y}<br>%{y:,.0f} pedestrians<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=citywide["sensing_date"],
            y=citywide["rolling7"],
            mode="lines",
            line={"color": GOLD, "width": 2.4},
            fill="tozeroy",
            fillcolor="rgba(223,185,96,0.06)",
            hovertemplate="%{x|%a %d %b %Y}<br>7 day average: %{y:,.0f}<extra></extra>",
        )
    )
    fig = base_layout(fig, height=360)
    fig.update_yaxes(tickformat="~s")
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # ---------------------------------------------------------------- rhythm heatmap
    st.subheader("The rhythm of the week")
    st.markdown(
        '<p class="section-note">Average pedestrians counted across all sensors, by hour and '
        "day of week, over the last 90 days. Lunch rush, Friday nights and quiet Sunday "
        "mornings all show up.</p>",
        unsafe_allow_html=True,
    )

    rhythm = (
        profile.groupby(["day_name", "hour_of_day"], as_index=False)["avg_count"]
        .sum()
        .pivot(index="day_name", columns="hour_of_day", values="avg_count")
        .reindex(DAY_ORDER)
    )
    fig = go.Figure(
        go.Heatmap(
            z=rhythm.values,
            x=[f"{h:02d}" for h in rhythm.columns],
            y=rhythm.index,
            colorscale=[[0, "#10141C"], [0.4, "#5C4D28"], [1, GOLD]],
            hovertemplate="%{y} %{x}:00<br>%{z:,.0f} pedestrians per hour<extra></extra>",
            showscale=False,
        )
    )
    fig = base_layout(fig, height=340)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


with accuracy:
    st.subheader("How did past forecasts hold up?")
    note(
        "These predictions were saved before the day began. Daily totals are scored only where all 24 hours "
        "are available for the model, the sensor and the same weekday a week earlier."
    )
    history_path = MARTS_DIR / "mart_forecast_history.parquet"
    if history_path.exists():
        history = pd.read_parquet(history_path)
        scores = score_history(history, daily).dropna(subset=["prior"])
        if not scores.empty:
            locations = scores.groupby("location_id").location_name.first().sort_values()
            column, period = st.columns([2, 1])
            sensor = column.selectbox(
                "Compare forecasts for",
                [None, *locations.index],
                format_func=lambda x: "All matched locations" if x is None else f"{locations[x]} · {x}",
            )
            history_range = period.selectbox("History", ["All releases", "Last 90 days", "Last 28 days"])
            if sensor is not None:
                scores = scores[scores.location_id == sensor]
            if history_range != "All releases":
                scores = scores[
                    scores.sensing_date > latest_date - timedelta(days=int(history_range.split()[1]))
                ]
        if scores.empty:
            st.info("There are no complete matched days in this selection.")
        else:
            err, base = wape(scores, "absolute_error"), wape(scores, "baseline_error")
            readings(
                ("Daily model error", percentage(err), "Weighted absolute error", True),
                ("Baseline error", percentage(base), "Repeat last week", False),
                ("Sensor-days", f"{len(scores):,}", f"{scores.location_id.nunique()} locations", False),
                (
                    "Days scored",
                    f"{scores.sensing_date.nunique()}",
                    f"{scores.sensing_date.min():%d %b} to {scores.sensing_date.max():%d %b %Y}",
                    False,
                ),
            )
            st.markdown(f"**{comparison(err, base)}**")
            chart = scores.groupby("sensing_date")[["daily_count", "prediction", "prior"]].sum()
            chart = chart.reindex(pd.date_range(chart.index.min(), chart.index.max()))
            fig = go.Figure()
            line(fig, chart, "daily_count", "Observed", GOLD)
            line(fig, chart, "prediction", "Forecast", TEAL)
            line(fig, chart, "prior", "Last week", MUTED, "dot")
            plot(legend(base_layout(fig, 365)))
            note(
                "The lines show totals for matched sensors on each date. Their number varies. "
                "Gaps indicate no eligible predictions or readings. The error above is calculated per sensor-day."
            )
            with st.expander("Weekly error and underlying predictions"):
                releases = scores.groupby("generated_at", as_index=False).agg(
                    total=("daily_count", "sum"),
                    error=("absolute_error", "sum"),
                    naive=("baseline_error", "sum"),
                )
                releases["issued"] = releases.generated_at.dt.tz_convert("Australia/Melbourne").dt.strftime(
                    "%d %b %Y"
                )
                fig = go.Figure()
                for name, field, color in [("Model", "error", TEAL), ("Last week", "naive", MUTED)]:
                    fig.add_bar(
                        x=releases.issued,
                        y=releases[field] / releases.total.replace(0, float("nan")),
                        name=name,
                        marker_color=color,
                        hovertemplate="%{x} · %{y:.1%}<extra>" + name + "</extra>",
                    )
                fig = legend(base_layout(fig, 280))
                fig.update_xaxes(type="category", nticks=6)
                fig.update_yaxes(tickformat=".0%")
                plot(fig)
                st.download_button(
                    "Download matched predictions",
                    scores.to_csv(index=False),
                    "melbourne-forecast-check.csv",
                    "text/csv",
                )
    else:
        st.info("Archived forecasts will appear after the next refresh.")

    if fc_metrics is not None and not fc_metrics.empty:
        st.divider()
        st.subheader(f"Hourly backtest over {fc_metrics.fold_cutoff.nunique()} weeks")
        note(
            "For each week, the model trains only on earlier dates. This separate test scores individual hours "
            "and compares both methods on exactly the same observations."
        )
        overall = fc_metrics[fc_metrics.scope == "overall"].set_index("method")
        model, naive = overall.loc["model"], overall.loc["seasonal_naive"]
        readings(
            ("Model WAPE", percentage(model.wape), f"{int(model.n_rows):,} hours across sensors", True),
            ("Baseline WAPE", percentage(naive.wape), "Same hour last week", False),
            ("80% band coverage", percentage(model.band_coverage), "Average across weeks", False),
            (
                "Forecast coverage",
                percentage(
                    len(forecast)
                    / (
                        daily.loc[
                            daily.sensing_date > latest_date - timedelta(days=14), "location_id"
                        ].nunique()
                        * 24
                        * forecast.sensing_date.nunique()
                    )
                )
                if has_fc
                else "—",
                f"{forecast.location_id.nunique()} locations in model window"
                if has_fc
                else "Awaiting update",
                False,
            ),
        )
        st.markdown(f"**{comparison(model.wape, naive.wape)}**")
        folds = fc_metrics[fc_metrics.scope == "fold"].pivot(
            index="fold_cutoff", columns="method", values="wape"
        )
        fig = go.Figure()
        for method, name, color in [("model", "LightGBM", TEAL), ("seasonal_naive", "Last week", MUTED)]:
            fig.add_bar(
                x=(folds.index + timedelta(days=7)).strftime("%d %b"),
                y=folds[method],
                name=name,
                marker_color=color,
                texttemplate="%{y:.1%}",
                textposition="outside",
                hovertemplate="Week ending %{x} · %{y:.1%}<extra>" + name + "</extra>",
            )
        fig = legend(base_layout(fig, 315))
        fig.update_yaxes(tickformat=".0%", range=[0, folds.max().max() * 1.22])
        fig.update_xaxes(title="Week ending")
        plot(fig)
        note(
            "WAPE divides the sum of absolute errors by the sum of observed counts. Lower is better. "
            "Hourly errors and daily errors measure different things and should be compared only within each test."
        )

# ---------------------------------------------------------------- footer
st.divider()
st.markdown(
    f'<p style="color:{MUTED}; font-size:0.85rem;">Data: '
    '<a href="https://data.melbourne.vic.gov.au/explore/dataset/pedestrian-counting-system-monthly-counts-per-hour/information/" '
    f'style="color:{GOLD};">City of Melbourne Pedestrian Counting System</a> (CC BY 4.0). '
    "Counts are sensor readings, not exact footfall. "
    f'Built by Dennis Jojo Kuriakose · <a href="https://github.com/atmozki/melbourne-on-foot" style="color:{GOLD};">GitHub</a></p>',
    unsafe_allow_html=True,
)
