import streamlit as st
import pandas as pd
import requests
import plotly.express as px
import plotly.graph_objects as go
from datetime import datetime
import os

# -------------------------------------------------
# Page config – works well on mobile
# -------------------------------------------------
st.set_page_config(
    page_title="Natural Gas Fundamentals Dashboard",
    page_icon="🔥",
    layout="wide",
    initial_sidebar_state="expanded"
)

# -------------------------------------------------
# Sidebar – API key & settings
# -------------------------------------------------
st.sidebar.title("⚙️ Settings")
st.sidebar.markdown("Get a free key at [eia.gov/opendata](https://www.eia.gov/opendata/register.php)")

# Prefer Streamlit secrets, then environment variable, then manual input
api_key = ""
try:
    api_key = st.secrets.get("EIA_API_KEY", "")
except Exception:
    pass

if not api_key:
    api_key = os.getenv("EIA_API_KEY", "")

api_key = st.sidebar.text_input(
    "EIA API Key",
    value=api_key,
    type="password",
    help="Paste your free EIA API key here (or set it in Streamlit Secrets)"
)

lookback_weeks = st.sidebar.slider("Storage history (weeks)", 52, 260, 156)
lookback_months = st.sidebar.slider("Power Burn history (months)", 24, 60, 36)

st.sidebar.markdown("---")
st.sidebar.info("Data source: U.S. Energy Information Administration (EIA)")

# -------------------------------------------------
# Helper functions
# -------------------------------------------------
@st.cache_data(ttl=3600)  # cache 1 hour
def fetch_eia(url: str, params: dict) -> pd.DataFrame:
    try:
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        if "response" not in data or "data" not in data["response"]:
            st.error("Unexpected API response structure")
            return pd.DataFrame()
        df = pd.DataFrame(data["response"]["data"])
        return df
    except Exception as e:
        st.error(f"API request failed: {e}")
        return pd.DataFrame()


def get_storage_data(api_key: str, weeks: int = 156) -> pd.DataFrame:
    """Lower 48 weekly working gas in underground storage (Bcf)"""
    url = "https://api.eia.gov/v2/natural-gas/stor/wkly/data/"
    params = {
        "api_key": api_key,
        "frequency": "weekly",
        "data[0]": "value",
        "facets[duoarea][]": "R48",          # Lower 48
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": weeks + 10
    }
    df = fetch_eia(url, params)
    if df.empty:
        return df

    df["period"] = pd.to_datetime(df["period"])
    df = df.sort_values("period").reset_index(drop=True)
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df.rename(columns={"value": "storage_bcf"})
    df["week_change"] = df["storage_bcf"].diff()
    return df[["period", "storage_bcf", "week_change"]].dropna(subset=["storage_bcf"])


def get_power_burn_proxy(api_key: str, months: int = 36) -> pd.DataFrame:
    """
    Natural-gas-fired electricity net generation (thousand MWh)
    This is the standard public proxy for power-sector gas demand ("power burn")
    """
    url = "https://api.eia.gov/v2/electricity/electric-power-operational-data/data/"
    params = {
        "api_key": api_key,
        "frequency": "monthly",
        "data[0]": "net-generation",
        "facets[fueltypeid][]": "NG",
        "facets[location][]": "US",
        "facets[sectorid][]": "99",          # All sectors
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": months + 5
    }
    df = fetch_eia(url, params)
    if df.empty:
        return df

    df["period"] = pd.to_datetime(df["period"] + "-01")
    df = df.sort_values("period").reset_index(drop=True)
    df["net_generation"] = pd.to_numeric(df["net-generation"], errors="coerce")
    df = df.rename(columns={"net_generation": "power_burn_mwh"})
    return df[["period", "power_burn_mwh"]].dropna()


def compute_signal(storage_df: pd.DataFrame, power_df: pd.DataFrame) -> dict:
    """
    Very simple combined signal for Version 1.
    Storage: more bullish when inventories are building slower / drawing faster than recent average.
    Power burn: higher recent generation → more bullish for gas demand.
    """
    if storage_df.empty or power_df.empty:
        return {"signal": "Insufficient data", "color": "gray", "details": {}}

    # --- Storage component ---
    latest_storage = storage_df.iloc[-1]
    recent_change = storage_df["week_change"].tail(4).mean()          # last ~1 month avg weekly change
    longer_avg_change = storage_df["week_change"].tail(26).mean()     # ~6-month avg

    storage_score = 0
    if recent_change < longer_avg_change - 5:       # drawing more / injecting less
        storage_score = 1
    elif recent_change > longer_avg_change + 5:     # building more
        storage_score = -1

    # --- Power burn component ---
    latest_power = power_df.iloc[-1]["power_burn_mwh"]
    avg_power = power_df["power_burn_mwh"].tail(12).mean()

    power_score = 0
    if latest_power > avg_power * 1.05:
        power_score = 1
    elif latest_power < avg_power * 0.95:
        power_score = -1

    total = storage_score + power_score

    if total >= 1:
        signal = "BULLISH"
        color = "#00C853"
    elif total <= -1:
        signal = "BEARISH"
        color = "#FF1744"
    else:
        signal = "NEUTRAL"
        color = "#FFD600"

    return {
        "signal": signal,
        "color": color,
        "details": {
            "latest_storage_bcf": latest_storage["storage_bcf"],
            "latest_week_change": latest_storage["week_change"],
            "recent_avg_change": recent_change,
            "longer_avg_change": longer_avg_change,
            "latest_power_mwh": latest_power,
            "avg_power_12m": avg_power,
            "storage_score": storage_score,
            "power_score": power_score
        }
    }


# -------------------------------------------------
# Main app
# -------------------------------------------------
st.title("🔥 Natural Gas Fundamentals Dashboard")
st.caption("Version 1 – Storage + Power Burn + Simple Signal | Data: EIA")

if not api_key:
    st.warning("Please enter your free EIA API key in the sidebar (or set EIA_API_KEY in Streamlit Secrets) to load live data.")
    st.stop()

# Fetch data
with st.spinner("Fetching latest EIA data…"):
    storage = get_storage_data(api_key, lookback_weeks)
    power = get_power_burn_proxy(api_key, lookback_months)

if storage.empty and power.empty:
    st.error("Could not retrieve data. Check your API key and try again.")
    st.stop()

# Signal
signal_info = compute_signal(storage, power)

# -------------------------------------------------
# Top metrics + Signal
# -------------------------------------------------
col1, col2, col3, col4 = st.columns(4)

with col1:
    if not storage.empty:
        latest = storage.iloc[-1]
        st.metric(
            "Working Gas (Lower 48)",
            f"{latest['storage_bcf']:,.0f} Bcf",
            f"{latest['week_change']:+.0f} Bcf vs prior week"
        )

with col2:
    if not power.empty:
        latest_p = power.iloc[-1]
        st.metric(
            "NG Power Generation (latest)",
            f"{latest_p['power_burn_mwh']/1000:,.1f} TWh",
            help="Thousand MWh converted to TWh for readability"
        )

with col3:
    st.metric("Combined Signal", signal_info["signal"])

with col4:
    st.markdown(
        f"""
        <div style="background-color:{signal_info['color']}; 
                    padding:18px; border-radius:10px; text-align:center;
                    color:black; font-weight:700; font-size:1.3rem;">
            {signal_info['signal']}
        </div>
        """,
        unsafe_allow_html=True
    )

st.markdown("---")

# -------------------------------------------------
# Charts
# -------------------------------------------------
tab1, tab2, tab3 = st.tabs(["📦 Storage", "⚡ Power Burn", "📊 Signal Details"])

with tab1:
    if not storage.empty:
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=storage["period"], y=storage["storage_bcf"],
            mode="lines", name="Working Gas (Bcf)",
            line=dict(width=2.5, color="#1f77b4")
        ))
        fig.update_layout(
            title="U.S. Lower 48 Working Natural Gas in Underground Storage",
            xaxis_title="Week Ending",
            yaxis_title="Billion Cubic Feet (Bcf)",
            height=420,
            margin=dict(l=20, r=20, t=50, b=20),
            hovermode="x unified"
        )
        st.plotly_chart(fig, use_container_width=True)

        # Weekly change bar
        fig2 = px.bar(
            storage.tail(52),
            x="period", y="week_change",
            title="Weekly Change in Storage (last 52 weeks)",
            color="week_change",
            color_continuous_scale=["#FF1744", "#EEEEEE", "#00C853"]
        )
        fig2.update_layout(height=320, margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig2, use_container_width=True)
    else:
        st.warning("Storage data unavailable.")

with tab2:
    if not power.empty:
        fig = px.line(
            power, x="period", y="power_burn_mwh",
            title="Natural Gas-Fired Electricity Net Generation (Power Burn Proxy)",
            markers=True
        )
        fig.update_layout(
            yaxis_title="Thousand MWh",
            height=420,
            margin=dict(l=20, r=20, t=50, b=20)
        )
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Higher values generally indicate stronger power-sector demand for natural gas.")
    else:
        st.warning("Power generation data unavailable.")

with tab3:
    st.subheader("How the simple signal is calculated")
    st.markdown("""
    **Storage score**
    - Recent 4-week average weekly change vs longer-term (26-week) average  
    - Drawing more / injecting less than average → +1 (bullish for price)  
    - Building more than average → –1 (bearish)

    **Power Burn score**
    - Latest monthly NG generation vs trailing 12-month average  
    - >5% above average → +1  
    - <5% below average → –1

    **Combined**
    - Total ≥ +1 → **BULLISH**
    - Total ≤ –1 → **BEARISH**
    - Otherwise → **NEUTRAL**
    """)
    st.json(signal_info["details"])

# -------------------------------------------------
# Footer
# -------------------------------------------------
st.markdown("---")
st.caption(
    f"Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M')} local | "
    "Data provided by the U.S. Energy Information Administration (EIA). "
    "This is not trading advice."
)
