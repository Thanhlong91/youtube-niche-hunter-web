"""Streamlit entrypoint for YouTube Niche Hunter Web."""

from __future__ import annotations

import streamlit as st

from web.state import init_session_state
from web.pages.analysis_tools import render_analysis_tools
from web.pages.trend_hunter import render_trend_hunter


st.set_page_config(page_title="YouTube Niche Hunter", page_icon=":material/search:", layout="wide")
init_session_state(st)

page = st.sidebar.radio("View", ["Trend Hunter", "Analysis tools"], key="page")
if page == "Trend Hunter":
    render_trend_hunter()
else:
    render_analysis_tools()
