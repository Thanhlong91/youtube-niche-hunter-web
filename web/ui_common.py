"""Shared Streamlit rendering and data conversion helpers."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping

import pandas as pd
import streamlit as st

from analysis.niche_score import compute_niche_score
from config import UPLOAD_DIR
from models import ChannelInfo
from web.jobs import JobStatus, get_job_manager
from web.logging import get_log_buffer


def public_warning() -> None:
    st.warning(
        "Đây là app công khai. Không nhập API key hoặc upload cookie nếu bạn chia sẻ URL này. "
        "Cookie chỉ dùng trong phiên hiện tại và không có tự động đăng nhập/refresh.",
        icon=":material/warning:",
    )


def upload_cookie(key: str = "cookie_upload") -> str | None:
    uploaded = st.file_uploader("Cookie YouTube tùy chọn (Netscape format)", type=["txt"], key=key)
    if uploaded is None:
        if not st.session_state.get("cookie_path"):
            st.session_state["cookie_consumed_digest"] = None
        elif not get_job_manager().is_busy():
            cleanup_session_cookie(st)
        return None
    digest = hashlib.sha256(uploaded.getvalue()).hexdigest()
    if (
        digest == st.session_state.get("cookie_consumed_digest")
        and not st.session_state.get("cookie_path")
    ):
        return None
    current = st.session_state.get("session_cookie_digest")
    if current != digest:
        fd, raw_path = tempfile.mkstemp(prefix="youtube-cookie-", suffix=".txt", dir=UPLOAD_DIR)
        os.close(fd)
        path = Path(raw_path)
        path.write_bytes(uploaded.getvalue())
        if st.session_state.get("cookie_path"):
            try:
                Path(st.session_state["cookie_path"]).unlink(missing_ok=True)
            except OSError:
                pass
        st.session_state["cookie_path"] = str(path)
        st.session_state["session_cookie_digest"] = digest
        st.session_state["cookie_consumed_digest"] = None
        st.session_state["cookie_job_id"] = None
    return st.session_state.get("cookie_path")


def cleanup_session_cookie(st_module: Any) -> None:
    path = st_module.session_state.get("cookie_path")
    digest = st_module.session_state.get("session_cookie_digest")
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
    st_module.session_state["cookie_path"] = None
    st_module.session_state["session_cookie_digest"] = None
    st_module.session_state["cookie_consumed_digest"] = digest
    st_module.session_state["cookie_job_id"] = None


def channel_frame(channel_map: Mapping[str, ChannelInfo]) -> pd.DataFrame:
    rows = []
    for index, info in enumerate(channel_map.values(), start=1):
        row = info.to_dict()
        row["STT"] = index
        row["Thumb"] = info.trigger_video_thumb
        row["Niche Score"] = compute_niche_score(info) if info.scan_status == "done" else None
        row["Status"] = info.scan_status
        row["Error"] = info.error_message
        rows.append(row)
    return pd.DataFrame(rows)


def filter_channel_frame(frame: pd.DataFrame, filters: Mapping[str, Any]) -> pd.DataFrame:
    filtered = frame.copy()
    if filtered.empty:
        return filtered
    max_subs = filters.get("max_subs")
    if max_subs:
        filtered = filtered[(filtered["Subscribers"].fillna(0) <= int(max_subs)) | (filtered["Status"] != "done")]
    min_spike = filters.get("min_spike")
    if min_spike:
        filtered = filtered[(filtered["Spike Ratio"].fillna(0) >= float(min_spike)) | (filtered["Status"] != "done")]
    if filters.get("no_shorts"):
        filtered = filtered[(filtered["Has Shorts"] != "Yes") | (filtered["Status"] != "done")]
    if filters.get("active_only"):
        filtered = filtered[(filtered["Is Active"] == True) | (filtered["Status"] != "done")]  # noqa: E712
    return filtered


def render_job(job_id: str | None, title: str = "Job status") -> JobStatus | None:
    if not job_id:
        return None
    status = get_job_manager().snapshot(job_id)
    if status is None:
        st.error("Job không còn trong bộ nhớ của app. Có thể app vừa restart.")
        return None
    state = "complete" if status.state == "done" else "error" if status.state == "failed" else "running"
    with st.status(f"{title}: {status.message}", state=state, expanded=status.state in {"running", "cancelling"}):
        st.progress(status.progress, text=f"{status.progress}% — {status.message}")
        if status.error:
            st.error(status.error)
        entries = get_log_buffer().snapshot()[-20:]
        if entries:
            st.code("\n".join(f"{entry.timestamp} [{entry.level}] {entry.message}" for entry in entries), language="text")
    return status


def display_channel_table(frame: pd.DataFrame) -> None:
    if frame.empty:
        st.info("Chưa có kết quả.")
        return
    display = frame.copy()
    if "Channel URL" in display:
        display["Channel URL"] = display["Channel URL"].fillna("")
    st.dataframe(
        display,
        hide_index=True,
        width="stretch",
        column_config={
            "Channel URL": st.column_config.LinkColumn("Channel URL"),
            "Niche Score": st.column_config.ProgressColumn("Niche Score", min_value=0, max_value=100),
            "Thumb": st.column_config.ImageColumn("Thumb"),
        },
        alt="YouTube channel scan results",
    )
