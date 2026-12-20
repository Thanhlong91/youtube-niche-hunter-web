"""Standalone analysis tools page."""

from __future__ import annotations

import json
import os
import re
from collections import Counter

import pandas as pd
import streamlit as st

from web.adapters import run_monetization, run_outlier, run_saturation, run_transcript, run_xray
from web.exports import dataframe_xlsx_bytes
from web.jobs import JobBusyError, get_job_manager
from web.ui_common import cleanup_session_cookie, public_warning, render_job, upload_cookie


def _configured_gemini_key() -> str:
    try:
        value = st.secrets.get("GEMINI_API_KEY", "")
    except Exception:
        value = ""
    return str(value or os.environ.get("GEMINI_API_KEY", ""))


def _clear_gemini_key() -> None:
    st.session_state["xray_key_input"] = ""


_KEYWORD_STOP_WORDS = {
    "các", "và", "của", "cho", "với", "là", "trong", "để", "có", "không", "một", "những",
    "được", "này", "cũng", "đến", "khi", "người", "như", "ra", "về", "từ", "làm", "rằng",
    "the", "and", "to", "of", "in", "for", "is", "on", "that", "by", "this", "with", "i",
    "you", "it", "not", "or", "be", "are", "from", "at", "as", "your", "all", "have", "new",
    "how", "what", "we", "my", "so", "up", "out", "if", "about", "who", "get", "which",
}


def _repeated_keywords(titles: list[str]) -> pd.DataFrame:
    counter: Counter[str] = Counter()
    for title in titles:
        words = [word for word in re.findall(r"\b\w+\b", title.lower()) if not word.isdigit() and len(word) > 2]
        valid = [word for word in words if word not in _KEYWORD_STOP_WORDS]
        for word in set(valid):
            counter[word] += 1
        for index in range(len(valid) - 1):
            counter[f"{valid[index]} {valid[index + 1]}"] += 1
    return pd.DataFrame(
        [{"Keyword / phrase": word, "Videos": count} for word, count in counter.most_common(100) if count > 1]
    )


def _cleanup_terminal_cookie(status) -> None:
    if (
        status
        and status.state in {"done", "failed", "cancelled"}
        and st.session_state.get("cookie_job_id") == status.job_id
    ):
        cleanup_session_cookie(st)


def _submit(kind: str, fn, uses_cookie: bool = False) -> bool:
    try:
        key = f"{kind}_job_id"
        job_id = get_job_manager().submit(kind, st.session_state["session_id"], 0, fn)
        st.session_state[key] = job_id
        if uses_cookie and st.session_state.get("cookie_path"):
            st.session_state["cookie_job_id"] = job_id
        return True
    except JobBusyError as exc:
        st.error(str(exc))
        return False


def render_saturation_tool() -> None:
    st.subheader("Saturation")
    with st.form("saturation-form"):
        target = st.text_input("Channel or video URL")
        video_count = st.number_input("Recent videos", 1, 20, 5)
        similarity = st.number_input("Similarity threshold", 30, 95, 50)
        go = st.form_submit_button("Analyze saturation", type="primary")
    if go:
        _submit("saturation", lambda token, progress: run_saturation(token, progress, target, video_count, similarity))
    status = render_job(st.session_state.get("saturation_job_id"), "Saturation")
    _cleanup_terminal_cookie(status)
    if status and status.state == "done" and status.result:
        report = status.result
        st.metric("Category", report.get("category", "—"))
        st.metric("Saturation index", report.get("saturation_index", 0))
        st.write(report.get("description", ""))
        st.dataframe(pd.DataFrame(report.get("videos", [])), hide_index=True, alt="Saturation competitors")
        st.download_button("Download saturation JSON", json.dumps(report, ensure_ascii=False, indent=2), "saturation.json", "application/json", width="stretch")
        competitors = [item for row in report.get("videos", []) for item in row.get("competitors", [])]
        if competitors:
            st.bar_chart(pd.DataFrame(competitors).head(20), x="title", y="views", height=260, alt="Competitor views")


def render_xray_tool() -> None:
    st.subheader("Channel X-Ray")
    handoff_target = st.session_state.pop("xray_handoff_target", None)
    if handoff_target:
        st.session_state["xray_target"] = handoff_target
    previous_status = get_job_manager().snapshot(st.session_state.get("xray_job_id"))
    if previous_status and previous_status.state in {"done", "failed", "cancelled"}:
        st.session_state["xray_key_input"] = ""
    with st.form("xray-form"):
        target = st.text_input("Channel URL or ID", key="xray_target")
        count = st.selectbox("Videos", [50, 100, 200])
        key = st.text_input("Gemini API key (optional)", value=_configured_gemini_key(), type="password", key="xray_key_input")
        go = st.form_submit_button("Run X-Ray", type="primary")
    if go:
        _submit("xray", lambda token, progress: run_xray(token, progress, target, count, key))
    st.button("Clear Gemini key", key="clear_xray_key", on_click=_clear_gemini_key)
    status = render_job(st.session_state.get("xray_job_id"), "X-Ray")
    _cleanup_terminal_cookie(status)
    if status and status.state == "done" and status.result:
        result = status.result
        ai = result.get("ai", {})
        st.write(f"**Niche:** {ai.get('niche', 'Không xác định')}")
        st.write(ai.get("niche_potential", ""))
        if ai.get("deep_report"):
            st.markdown(ai["deep_report"])
        st.dataframe(pd.DataFrame(result.get("keyword_stats", [])), hide_index=True, alt="Channel keyword analysis")


def render_monetization_tool() -> None:
    st.subheader("Monetization checker")
    with st.form("monetization-form"):
        target = st.text_input("Channel ID, handle, or URL")
        go = st.form_submit_button("Check monetization", type="primary")
    if go:
        _submit("monetization", lambda token, progress: run_monetization(token, progress, target))
    status = render_job(st.session_state.get("monetization_job_id"), "Monetization")
    _cleanup_terminal_cookie(status)
    if status and status.state == "done" and status.result:
        st.json(status.result)


def render_transcript_tool() -> None:
    st.subheader("Transcript export")
    cookie_path = upload_cookie("transcript_cookie_upload")
    with st.form("transcript-form"):
        url = st.text_input("Video or channel URL")
        mode = st.selectbox("Mode", ["popular", "latest", "single"])
        content = st.selectbox("Content", ["all", "long", "shorts"])
        count_preset = st.selectbox("Count", [10, 20, 50, "Custom"])
        custom_count = st.number_input("Custom count", min_value=1, max_value=500, value=10, disabled=count_preset != "Custom")
        language = st.selectbox("Language", ["orig", "en", "vi", "ja", "ko", "zh", "fr", "es", "de", "ru"])
        go = st.form_submit_button("Export transcripts", type="primary")
    if go:
        count = custom_count if count_preset == "Custom" else count_preset
        options = {"url": url, "mode": mode, "single_video": mode == "single", "content_filter": content, "top_n": count, "target_lang": language}
        _submit("transcript", lambda token, progress: run_transcript(token, progress, options, cookie_path), uses_cookie=bool(cookie_path))
    status = render_job(st.session_state.get("transcript_job_id"), "Transcript")
    _cleanup_terminal_cookie(status)
    if status and status.state == "done" and status.result:
        st.download_button("Download transcript ZIP", status.result["zip_bytes"], status.result["filename"], "application/zip", width="stretch")
        st.dataframe(pd.DataFrame(status.result.get("files", [])), hide_index=True, alt="Transcript export results")


def render_outlier_tool() -> None:
    st.subheader("Outlier Hunter")
    cookie_path = upload_cookie("outlier_cookie_upload")
    with st.form("outlier-form"):
        seeds = st.text_area("Seed channels — one URL or ID per line")
        ratio = st.number_input("Outlier ratio", 2.0, 20.0, 3.0, step=0.5)
        max_subs = st.selectbox("Max subscribers", [100_000, 500_000, 1_000_000, 99_999_999], index=1)
        language = st.selectbox("Language", ["all", "vi", "en", "ja", "ko"])
        go = st.form_submit_button("Scan seed channels", type="primary")
    if go:
        values = [line.strip() for line in seeds.splitlines() if line.strip()]
        _submit("outlier", lambda token, progress: run_outlier(token, progress, values, ratio, max_subs, language, cookie_path), uses_cookie=bool(cookie_path))
    status = render_job(st.session_state.get("outlier_job_id"), "Outlier")
    _cleanup_terminal_cookie(status)
    if status and status.state == "done" and status.result:
        rows = [item.__dict__ for item in status.result["results"]]
        frame = pd.DataFrame(rows)
        st.download_button("Export outliers XLSX", dataframe_xlsx_bytes(frame, "Outliers"), "outliers.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
        st.dataframe(frame, hide_index=True, alt="Outlier video results")
        channels = sorted({row.channel_id for row in status.result["results"] if row.channel_id})
        if channels:
            selected_channel = st.selectbox("Channel to inspect in X-Ray", channels, key="outlier_xray_channel")
            if st.button("Prepare channel for X-Ray", key="outlier_xray_handoff"):
                st.session_state["xray_handoff_target"] = selected_channel
                st.success("Đã chuẩn bị channel. Mở tab X-Ray để chạy phân tích.")
        keyword_frame = _repeated_keywords([row.title for row in status.result["results"]])
        with st.expander("Repeated keywords"):
            if keyword_frame.empty:
                st.caption("Chưa có từ khóa lặp lại trên hai video.")
            else:
                st.dataframe(keyword_frame, hide_index=True, alt="Repeated outlier keywords")
    with st.expander("Outlier history"):
        from db.outlier_store import list_outlier_scans, load_outlier_scan
        history = list_outlier_scans()
        if history:
            selected = st.selectbox("Saved scan", history, format_func=lambda item: f"#{item['id']} — {item['scanned_at']} — {item['row_count']} videos")
            if st.button("Load saved scan"):
                st.dataframe(pd.DataFrame(load_outlier_scan(selected["id"])), hide_index=True, alt="Saved outlier scan")
        else:
            st.caption("Chưa có lịch sử Outlier.")


def render_analysis_tools() -> None:
    st.title("Analysis tools")
    public_warning()
    tab1, tab2, tab3, tab4, tab5 = st.tabs(["Saturation", "X-Ray", "Monetization", "Transcript", "Outlier"])
    with tab1:
        render_saturation_tool()
    with tab2:
        render_xray_tool()
    with tab3:
        render_monetization_tool()
    with tab4:
        render_transcript_tool()
    with tab5:
        render_outlier_tool()
