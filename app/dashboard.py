"""LogPulse dashboard (owner: D).

    streamlit run app/dashboard.py
Reads data/processed/ if present, otherwise falls back to tests/fixtures/.
"""
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from store.evidence import get_lines, get_raw_lines  # noqa: E402

PROCESSED = ROOT / "data" / "processed"
FIXTURES = ROOT / "tests" / "fixtures"


def find(name: str) -> Path | None:
    for p in (PROCESSED / f"{name}.parquet", FIXTURES / f"sample_{name}.parquet"):
        if p.exists():
            return p
    return None


st.set_page_config(page_title="LogPulse", layout="wide")
st.title("LogPulse – Predictive Incident Intelligence")
st.caption("Instance alerts use complete sessions. Their timestamps show the last recorded event in the session.")

anom_path = find("anomalies")
if anom_path is None:
    st.warning("No anomalies yet. Run `python graph.py` or `python -m tests.make_fixtures`.")
    st.stop()

anoms = pd.read_parquet(anom_path)
st.caption(f"Source: {anom_path.relative_to(ROOT)}")

c1, c2, c3 = st.columns(3)
c1.metric("Anomalies", len(anoms))
c2.metric("High severity", int((anoms["severity"] == "high").sum()))
c3.metric("Detectors", anoms["detector"].nunique())

if len(anoms):
    st.subheader("Anomaly timeline")
    fig = px.scatter(anoms, x="ts", y="detector", color="severity", size="score",
                     hover_data=["anomaly_id", "service", "instance_id", "source"])
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Evidence")
    pick = st.selectbox("Anomaly", anoms["anomaly_id"])
    row = anoms.set_index("anomaly_id").loc[pick]
    st.write(row.to_dict())
    if row["scope"] == "instance":
        st.caption("Evidence favors templates occurring more often than the median normal session. The detector also uses other session features.")
    else:
        st.caption("Evidence highlights contributing records or recent service activity for low-volume windows.")
    events_path = find("events")
    if events_path:
        lines = list(row["evidence_line_nos"])
        st.dataframe(get_lines(str(events_path), lines))
        raw = get_raw_lines(str(ROOT / "data" / "raw"), lines)
        for number, text in raw.items():
            st.text(f"Line {number}: {text}")
    else:
        st.info("No events.parquet yet, so evidence lines can't be shown.")


windows_path = find("windows")
if windows_path:
    windows = pd.read_parquet(windows_path)
    if not windows.empty:
        st.subheader("Service overview")
        for title, columns in [("Event volume and errors", ["n_events", "n_errors"]), ("HTTP errors", ["n_4xx", "n_5xx"]), ("Response time (seconds)", ["p50_resp", "p95_resp"])]:
            chart = windows.melt(id_vars=["win", "service", "source"], value_vars=columns, var_name="metric", value_name="value")
            st.plotly_chart(px.line(chart, x="win", y="value", color="service", line_dash="metric", facet_row="source", title=title), use_container_width=True)

templates_path = find("templates")
if templates_path:
    templates = pd.read_parquet(templates_path)
    st.subheader("Template explorer")
    order = st.selectbox("Order templates by", ["Most frequent", "Rarest", "Newest"])
    sort_col = "first_seen" if order == "Newest" else "count"
    st.dataframe(templates.sort_values(sort_col, ascending=order == "Rarest").head(100), use_container_width=True)

incidents_path = find("incidents")
if incidents_path:
    incidents = pd.read_parquet(incidents_path)
    if not incidents.empty:
        st.subheader("Correlated incidents")
        st.dataframe(incidents, use_container_width=True)

predictions_path = find("predictions")
if predictions_path:
    predictions = pd.read_parquet(predictions_path)
    if not predictions.empty:
        st.subheader("Failure risk predictions (next 15 min)")
        st.dataframe(predictions, use_container_width=True)

advisories_path = find("advisories")
if advisories_path:
    advisories = pd.read_parquet(advisories_path)
    if not advisories.empty:
        st.subheader("Advisor recommendations")
        for adv in advisories.to_dict("records"):
            with st.expander(f"{adv['incident_id']} ({adv['severity']}) — {adv['root_cause_service'] or 'unknown'}"):
                st.write(adv["summary"])
                st.write("Recommended actions:", list(adv["recommended_actions"]))
                st.caption(f"Grounded: {adv['grounded']} | Cited lines: {list(adv['cited_line_nos'])}")
