"""
dashboard/app.py
-------------------
Streamlit live dashboard for the UBA system. This is a READ-ONLY viewer:
it reads from storage/results.csv (and storage/alerts.csv) and never writes
to them. The stream processor (run separately via `python main.py --stream`)
is the only writer.

Run with:
    streamlit run dashboard/app.py
"""

import sys
import time
from pathlib import Path

# Allow running `streamlit run dashboard/app.py` from anywhere by ensuring
# the project root is on sys.path (so `import config` etc. works).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st
import matplotlib.pyplot as plt
import seaborn as sns

from config import RESULTS_CSV_PATH, ALERTS_CSV_PATH, DASHBOARD_REFRESH_SECONDS, DASHBOARD_LIVE_FEED_SIZE, DASHBOARD_TOP_SUSPECTS_COUNT

st.set_page_config(page_title="UBA — Insider Threat Detection", layout="wide", page_icon="🛡️")

sns.set_style("darkgrid")

RISK_COLORS = {"Low": "#2ecc71", "Medium": "#f1c40f", "High": "#e67e22", "Critical": "#e74c3c"}


def load_results() -> pd.DataFrame:
    if not RESULTS_CSV_PATH.exists() or RESULTS_CSV_PATH.stat().st_size == 0:
        return pd.DataFrame()
    try:
        df = pd.read_csv(RESULTS_CSV_PATH)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()
    if df.empty:
        return df
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    return df


def load_alerts() -> pd.DataFrame:
    if not ALERTS_CSV_PATH.exists() or ALERTS_CSV_PATH.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(ALERTS_CSV_PATH)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def render_metrics(df: pd.DataFrame):
    total = len(df)
    counts = df["risk_label"].value_counts().to_dict() if not df.empty else {}
    avg_risk = df["risk_score"].mean() if not df.empty else 0.0

    cols = st.columns(6)
    cols[0].metric("Total Events", total)
    cols[1].metric("Low", counts.get("Low", 0))
    cols[2].metric("Medium", counts.get("Medium", 0))
    cols[3].metric("High", counts.get("High", 0))
    cols[4].metric("Critical", counts.get("Critical", 0))
    cols[5].metric("Avg Risk Score", f"{avg_risk:.1f}")


def render_live_feed(df: pd.DataFrame):
    st.subheader(f"📡 Live Feed (latest {DASHBOARD_LIVE_FEED_SIZE})")
    if df.empty:
        st.info("No events processed yet. Start the stream processor with `python main.py --stream`.")
        return

    latest = df.sort_values("timestamp", ascending=False).head(DASHBOARD_LIVE_FEED_SIZE)
    display_cols = ["timestamp", "employee_id", "role", "action_type", "risk_score", "risk_label", "explanation"]

    def highlight_risk(row):
        color = RISK_COLORS.get(row["risk_label"], "#ffffff")
        return [f"background-color: {color}30" for _ in row]

    styled = latest[display_cols].style.apply(highlight_risk, axis=1)
    st.dataframe(styled, use_container_width=True, height=500)


def render_top_suspects(df: pd.DataFrame):
    st.subheader(f"🚨 Top {DASHBOARD_TOP_SUSPECTS_COUNT} Suspects")
    if df.empty:
        st.info("No data yet.")
        return

    agg = (
        df.groupby(["employee_id", "role"])
        .agg(avg_risk=("risk_score", "mean"), max_risk=("risk_score", "max"), event_count=("risk_score", "count"))
        .reset_index()
        .sort_values("avg_risk", ascending=False)
        .head(DASHBOARD_TOP_SUSPECTS_COUNT)
    )
    agg["avg_risk"] = agg["avg_risk"].round(1)
    st.dataframe(agg, use_container_width=True)


def render_charts(df: pd.DataFrame):
    if df.empty:
        return

    st.subheader("📊 Analytics")
    c1, c2 = st.columns(2)
    c3, c4 = st.columns(2)

    with c1:
        st.caption("Risk Distribution")
        fig, ax = plt.subplots(figsize=(5, 3.5))
        order = ["Low", "Medium", "High", "Critical"]
        counts = df["risk_label"].value_counts().reindex(order).fillna(0)
        ax.bar(counts.index, counts.values, color=[RISK_COLORS[l] for l in order])
        ax.set_ylabel("Events")
        st.pyplot(fig)
        plt.close(fig)

    with c2:
        st.caption("Login Hour Pattern")
        fig, ax = plt.subplots(figsize=(5, 3.5))
        ax.hist(df["login_hour"], bins=24, range=(0, 24), color="#3498db", edgecolor="white")
        ax.set_xlabel("Hour of day")
        ax.set_ylabel("Events")
        st.pyplot(fig)
        plt.close(fig)

    with c3:
        st.caption("Action Type Distribution")
        fig, ax = plt.subplots(figsize=(5, 3.5))
        action_counts = df["action_type"].value_counts().head(8)
        ax.barh(action_counts.index[::-1], action_counts.values[::-1], color="#9b59b6")
        st.pyplot(fig)
        plt.close(fig)

    with c4:
        st.caption("Risk Score Over Time")
        fig, ax = plt.subplots(figsize=(5, 3.5))
        sorted_df = df.sort_values("timestamp")
        ax.plot(sorted_df["timestamp"], sorted_df["risk_score"], color="#e74c3c", linewidth=0.8, alpha=0.7)
        ax.set_ylabel("Risk score")
        fig.autofmt_xdate()
        st.pyplot(fig)
        plt.close(fig)


def main():
    st.title("🛡️ UBA — Insider Threat Detection Dashboard")
    st.caption("Real-time User Behavior Analytics for banking environments")

    placeholder = st.empty()

    auto_refresh = st.sidebar.checkbox("Auto-refresh", value=True)
    refresh_interval = st.sidebar.slider("Refresh interval (seconds)", 1.0, 10.0, DASHBOARD_REFRESH_SECONDS)

    with placeholder.container():
        df = load_results()
        render_metrics(df)
        st.divider()
        left, right = st.columns([2, 1])
        with left:
            render_live_feed(df)
        with right:
            render_top_suspects(df)
        st.divider()
        render_charts(df)

    if auto_refresh:
        time.sleep(refresh_interval)
        st.rerun()


if __name__ == "__main__":
    main()
