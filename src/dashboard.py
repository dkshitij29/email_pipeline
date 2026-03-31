#!/usr/bin/env python3
"""Job Application Tracker Dashboard — Streamlit + Plotly."""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import yaml
from pathlib import Path

from sqlalchemy import create_engine


@st.cache_resource
def get_engine():
    config_path = Path(__file__).parent / "config.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)
    db = config["database"]
    return create_engine(
        f"postgresql+psycopg2://{db['user']}:{db['password']}@{db['host']}:{db['port']}/{db['name']}"
    )


@st.cache_data(ttl=300)
def load_applications():
    engine = get_engine()
    return pd.read_sql("""
        SELECT id, company, role, current_status, first_contact_date,
               latest_update_date, email_count, created_at
        FROM applications ORDER BY first_contact_date DESC
    """, engine, parse_dates=["first_contact_date", "latest_update_date", "created_at"])


@st.cache_data(ttl=300)
def load_classified():
    engine = get_engine()
    return pd.read_sql("""
        SELECT email_id, category, company, role, confidence, classified_at
        FROM classified_emails
        WHERE category != 'not_job_related'
    """, engine, parse_dates=["classified_at"])


# ── Page config ──────────────────────────────────────────────────────────────

st.set_page_config(page_title="Job Tracker", page_icon="📊", layout="wide")

st.markdown("""
<style>
    .block-container { padding-top: 1.5rem; }
    [data-testid="stMetric"] {
        background: #0e1117; border: 1px solid #262730; border-radius: .5rem;
        padding: .75rem 1rem; box-shadow: 0 1px 3px rgba(0,0,0,.3);
    }
    [data-testid="stMetric"] label { font-size: .85rem; color: #808495; }
    [data-testid="stMetric"] [data-testid="stMetricValue"] { font-size: 1.8rem; }
</style>
""", unsafe_allow_html=True)

# ── Load data ────────────────────────────────────────────────────────────────

apps = load_applications()
classified = load_classified()

if apps.empty:
    st.error("No application data found in the database.")
    st.stop()

apps["first_contact_date"] = apps["first_contact_date"].dt.tz_localize(None)
apps["latest_update_date"] = apps["latest_update_date"].dt.tz_localize(None)
apps["month"] = apps["first_contact_date"].dt.to_period("M")

STATUS_COLORS = {
    "applied": "#636efa",
    "rejected": "#ef553b",
    "interviewing": "#00cc96",
    "offered": "#ffa15a",
    "in_progress": "#ab63fa",
}

# ── Header ───────────────────────────────────────────────────────────────────

st.title(" Job Application Tracker")

if st.button(" Refresh data"):
    st.cache_data.clear()
    st.rerun()

# ── KPI Cards ────────────────────────────────────────────────────────────────

total = len(apps)
rejected = len(apps[apps.current_status == "rejected"])
ghosted = len(apps[apps.current_status == "applied"])
interviewing = len(apps[apps.current_status == "interviewing"])
offered = len(apps[apps.current_status == "offered"])
in_progress = len(apps[apps.current_status == "in_progress"])
responded = total - ghosted
response_rate = round(responded / total * 100, 1) if total else 0

rej_with_dates = apps[
    (apps.current_status == "rejected") &
    apps.first_contact_date.notna() &
    apps.latest_update_date.notna() &
    (apps.latest_update_date > apps.first_contact_date)
]
avg_rej_days = round(
    (rej_with_dates.latest_update_date - rej_with_dates.first_contact_date).dt.days.mean(), 1
) if not rej_with_dates.empty else 0

c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
c1.metric("Total Applied", f"{total:,}")
c2.metric("Got Response", f"{responded:,}", f"{response_rate}%")
c3.metric("Rejected", f"{rejected:,}", f"{round(rejected/total*100,1)}%" if total else "0%")
c4.metric("Ghosted", f"{ghosted:,}")
c5.metric("Interviewing", f"{interviewing:,}")
c6.metric("Offered", f"{offered:,}")
c7.metric("Avg Days to Reject", f"{avg_rej_days}")

st.divider()

# ── Monthly applications (stacked bar) ───────────────────────────────────────

left, right = st.columns([3, 2])

with left:
    st.subheader("Monthly Applications")
    monthly = (
        apps[apps.first_contact_date.notna()]
        .groupby([apps.first_contact_date.dt.to_period("M").astype(str), "current_status"])
        .size()
        .reset_index(name="count")
    )
    monthly.columns = ["month", "status", "count"]
    monthly = monthly.sort_values("month")

    fig_monthly = px.bar(
        monthly, x="month", y="count", color="status",
        color_discrete_map=STATUS_COLORS,
        labels={"month": "", "count": "Applications", "status": "Status"},
    )
    fig_monthly.update_layout(
        barmode="stack", legend=dict(orientation="h", y=-0.15),
        margin=dict(l=0, r=0, t=10, b=0), height=400,
    )
    st.plotly_chart(fig_monthly, width="stretch")

# ── Funnel ───────────────────────────────────────────────────────────────────

with right:
    st.subheader("Application Funnel")
    funnel_data = pd.DataFrame({
        "Stage": ["Applied", "Got Response", "In Progress", "Interviewing", "Offered"],
        "Count": [total, responded, in_progress, interviewing, offered],
    })
    fig_funnel = go.Figure(go.Funnel(
        y=funnel_data["Stage"], x=funnel_data["Count"],
        textinfo="value+percent initial",
        marker=dict(color=["#636efa", "#ab63fa", "#ffa15a", "#00cc96", "#19d3f3"]),
    ))
    fig_funnel.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=400)
    st.plotly_chart(fig_funnel, width="stretch")

st.divider()

# ── Status breakdown + Top companies ─────────────────────────────────────────

left2, right2 = st.columns(2)

with left2:
    st.subheader("Status Breakdown")
    status_counts = apps.current_status.value_counts().reset_index()
    status_counts.columns = ["status", "count"]
    fig_pie = px.pie(
        status_counts, names="status", values="count",
        color="status", color_discrete_map=STATUS_COLORS,
        hole=0.45,
    )
    fig_pie.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=380)
    st.plotly_chart(fig_pie, width="stretch")

with right2:
    st.subheader("Top 15 Companies")
    top = apps.company.value_counts().head(15).reset_index()
    top.columns = ["company", "count"]
    fig_top = px.bar(
        top, x="count", y="company", orientation="h",
        color_discrete_sequence=["#636efa"],
        labels={"count": "Applications", "company": ""},
    )
    fig_top.update_layout(
        yaxis=dict(autorange="reversed"),
        margin=dict(l=0, r=0, t=10, b=0), height=380,
    )
    st.plotly_chart(fig_top, width="stretch")

st.divider()

# ── Response rate over time ──────────────────────────────────────────────────

st.subheader("Response Rate by Month")
monthly_total = (
    apps[apps.first_contact_date.notna()]
    .groupby(apps.first_contact_date.dt.to_period("M").astype(str))
    .agg(total=("id", "count"), ghosted=("current_status", lambda x: (x == "applied").sum()))
    .reset_index()
)
monthly_total.columns = ["month", "total", "ghosted"]
monthly_total["response_rate"] = round((monthly_total.total - monthly_total.ghosted) / monthly_total.total * 100, 1)
monthly_total = monthly_total.sort_values("month")

fig_rate = px.line(
    monthly_total, x="month", y="response_rate",
    markers=True, labels={"month": "", "response_rate": "Response Rate (%)"},
    color_discrete_sequence=["#00cc96"],
)
fig_rate.update_layout(
    margin=dict(l=0, r=0, t=10, b=0), height=300,
    yaxis=dict(range=[0, 100]),
)
st.plotly_chart(fig_rate, width="stretch")

st.divider()

# ── Monthly detailed table ───────────────────────────────────────────────────

st.subheader("Monthly Breakdown Table")
monthly_detail = (
    apps[apps.first_contact_date.notna()]
    .assign(month=apps.first_contact_date.dt.to_period("M").astype(str))
    .groupby("month")
    .agg(
        Applied=("id", "count"),
        Rejected=("current_status", lambda x: (x == "rejected").sum()),
        Ghosted=("current_status", lambda x: (x == "applied").sum()),
        Responded=("current_status", lambda x: (x.isin(["interviewing", "offered", "in_progress"])).sum()),
        Interviewing=("current_status", lambda x: (x == "interviewing").sum()),
        Offered=("current_status", lambda x: (x == "offered").sum()),
    )
    .sort_index(ascending=False)
    .reset_index()
)
monthly_detail.columns = ["Month", "Applied", "Rejected", "Ghosted", "Responded", "Interviewing", "Offered"]
st.dataframe(monthly_detail, width="stretch", hide_index=True)

st.divider()

# ── Recent applications ──────────────────────────────────────────────────────

st.subheader("Recent Applications")
col_filter, _ = st.columns([1, 3])
with col_filter:
    status_filter = st.multiselect(
        "Filter by status", options=sorted(apps.current_status.unique()),
        default=None, placeholder="All statuses",
    )

filtered = apps if not status_filter else apps[apps.current_status.isin(status_filter)]
display_cols = ["company", "role", "current_status", "first_contact_date", "latest_update_date", "email_count"]
st.dataframe(
    filtered[display_cols].head(50).rename(columns={
        "company": "Company", "role": "Role", "current_status": "Status",
        "first_contact_date": "Applied", "latest_update_date": "Last Update",
        "email_count": "Emails",
    }),
    width="stretch", hide_index=True,
)

# ── Search ───────────────────────────────────────────────────────────────────

st.divider()
st.subheader("Search Applications")
search = st.text_input("Search by company or role", placeholder="e.g. Google, Software Engineer")
if search:
    mask = (
        apps.company.str.contains(search, case=False, na=False) |
        apps.role.str.contains(search, case=False, na=False)
    )
    results = apps[mask][display_cols].rename(columns={
        "company": "Company", "role": "Role", "current_status": "Status",
        "first_contact_date": "Applied", "latest_update_date": "Last Update",
        "email_count": "Emails",
    })
    st.write(f"Found **{len(results)}** matches")
    st.dataframe(results, width="stretch", hide_index=True)
