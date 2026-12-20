"""Trend Hunter page."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Mapping

import pandas as pd
import streamlit as st

from db.session_store import add_keyword_history, list_sessions, load_session, save_session
from db.watchlist import load_watchlist, remove_from_watchlist, save_to_watchlist
from models import ChannelInfo
from scrapers.keyword_scraper import KeywordScraper
from web.adapters import run_deep_scan, run_keyword_search
from web.exports import csv_bytes, html_bytes, xlsx_bytes
from web.jobs import JobBusyError, get_job_manager
from web.state import current_generation, next_generation
from web.ui_common import (
    channel_frame, display_channel_table, filter_channel_frame, public_warning,
    render_job, upload_cookie, cleanup_session_cookie,
)


def build_search_params(values: Mapping[str, Any]) -> dict[str, Any]:
    sort_map = {
        "Relevance": KeywordScraper.SORT_RELEVANCE,
        "Popularity (Views)": KeywordScraper.SORT_VIEW_COUNT,
        "Upload Date": KeywordScraper.SORT_UPLOAD_DATE,
        "Rating": KeywordScraper.SORT_RATING,
    }
    date_map = KeywordScraper.DATE_FILTERS
    duration_map = KeywordScraper.DURATION_FILTERS
    gl, hl = {
        "Vietnam (vi)": ("VN", "vi"), "United States (en)": ("US", "en"),
        "United Kingdom (en)": ("GB", "en"), "Australia (en)": ("AU", "en"),
        "Canada (en)": ("CA", "en"), "France (fr)": ("FR", "fr"),
        "Germany (de)": ("DE", "de"), "Japan (ja)": ("JP", "ja"),
        "South Korea (ko)": ("KR", "ko"),
    }.get(values.get("locale"), ("VN", "vi"))
    return {
        "sort_by": sort_map.get(values.get("sort"), KeywordScraper.SORT_RELEVANCE),
        "upload_date": date_map.get(values.get("date")),
        "duration": duration_map.get(values.get("duration")),
        "features": [],
        "gl": gl,
        "hl": hl,
    }


def _dict_to_channel(data: dict[str, Any]) -> ChannelInfo:
    return ChannelInfo(
        channel_id=str(data.get("channel_id") or data.get("Channel ID") or ""),
        channel_name=str(data.get("channel_name") or data.get("Channel") or ""),
        channel_url=str(data.get("channel_url") or data.get("Channel URL") or ""),
        subscriber_count=int(data.get("subscriber_count", data.get("Subscribers", 0)) or 0),
        total_videos=int(data.get("total_videos", data.get("Total Videos", 0)) or 0),
        total_view=int(data.get("total_view", data.get("Total View", 0)) or 0),
        avg_view_recent10=float(data.get("avg_view_recent10", data.get("Avg View (Top 10)", 0)) or 0),
        avg_view_long=float(data.get("avg_view_long", data.get("Avg View (Long)", 0)) or 0),
        first_video_date=data.get("first_video_date"), last_video_date=data.get("last_video_date"),
        avg_video_length_min=float(data.get("avg_video_length_min", data.get("Avg Length (min)", 0)) or 0),
        has_shorts=str(data.get("has_shorts", data.get("Has Shorts", "No"))).lower() in {"yes", "true", "1"},
        spike_ratio=float(data.get("spike_ratio", data.get("Spike Ratio", 0)) or 0),
        view_per_sub=float(data.get("view_per_sub", data.get("View/Sub", 0)) or 0),
        channel_age_days=int(data.get("channel_age_days", data.get("Age (days)", 0)) or 0),
        is_active=bool(data.get("is_active", data.get("Is Active", True))),
        scan_status=str(data.get("scan_status", "done")), error_message=str(data.get("error_message", "")),
        trigger_video_title=str(data.get("trigger_video_title", data.get("Video Title", ""))),
        trigger_video_id=str(data.get("trigger_video_id", "")), trigger_video_thumb=str(data.get("trigger_video_thumb", "")),
        recent_views=data.get("recent_views", []) or [], recent_views_long=data.get("recent_views_long", []) or [],
        recent_views_shorts=data.get("recent_views_shorts", []) or [],
    )


def _merge_videos(videos: list[Any]) -> None:
    channel_map: OrderedDict[str, ChannelInfo] = st.session_state["channel_map"]
    for video in videos:
        if not video.channel_id or video.channel_id in channel_map:
            continue
        channel_map[video.channel_id] = ChannelInfo(
            channel_id=video.channel_id,
            channel_name=video.channel_name,
            channel_url=f"https://www.youtube.com/channel/{video.channel_id}",
            scan_status="pending",
            trigger_video_title=video.title or "",
            trigger_video_id=video.video_id or "",
            trigger_video_thumb=video.thumbnail_url or "",
        )


def _merge_deep_scan(results: dict[str, Any]) -> None:
    channel_map: OrderedDict[str, ChannelInfo] = st.session_state["channel_map"]
    for info in results.get("channels", []):
        previous = channel_map.get(info.channel_id)
        if previous:
            info.trigger_video_title = previous.trigger_video_title
            info.trigger_video_id = previous.trigger_video_id
            info.trigger_video_thumb = previous.trigger_video_thumb
        channel_map[info.channel_id] = info


def _ack_job() -> None:
    job_id = st.session_state.get("active_job_id")
    if not job_id:
        return
    status = get_job_manager().snapshot(job_id)
    if not status or status.state not in {"done", "failed", "cancelled"}:
        return
    if status.state == "done" and status.generation_id == current_generation(st):
        if status.kind == "keyword":
            _merge_videos(status.result.get("videos", []))
            st.session_state["current_scraper"] = status.result.get("scraper")
            st.session_state["current_scraper_keyword"] = status.result.get("keyword")
        elif status.kind == "deep_scan":
            _merge_deep_scan(status.result)
    if st.session_state.get("cookie_job_id") == job_id:
        cleanup_session_cookie(st)
    st.session_state["last_job_id"] = job_id
    st.session_state["active_job_id"] = None


def _submit(kind: str, fn, generation: int | None = None, uses_cookie: bool = False) -> bool:
    try:
        job_id = get_job_manager().submit(
            kind,
            st.session_state["session_id"],
            current_generation(st) if generation is None else generation,
            fn,
        )
        st.session_state["active_job_id"] = job_id
        if uses_cookie and st.session_state.get("cookie_path"):
            st.session_state["cookie_job_id"] = job_id
        return True
    except JobBusyError as exc:
        st.error(str(exc))
        return False


def _sidebar_filters() -> dict[str, Any]:
    with st.sidebar:
        st.subheader("Channel filters")
        max_subs = st.number_input("Max subscribers", min_value=0, max_value=10_000_000, value=500_000, step=1_000)
        min_spike = st.number_input("Min Spike Ratio", min_value=0.0, max_value=20.0, value=0.0, step=0.1)
        no_shorts = st.checkbox("Exclude channels with Shorts")
        active_only = st.checkbox("Active only (< 30 days)")
    return {"max_subs": max_subs or None, "min_spike": min_spike or None, "no_shorts": no_shorts, "active_only": active_only}


def render_trend_hunter() -> None:
    st.title("YouTube Niche Hunter")
    st.caption("Tìm kênh YouTube ngách và kiểm tra động lực tăng trưởng.")
    public_warning()
    _ack_job()
    cookie_path = upload_cookie("trend_cookie_upload")
    filters = _sidebar_filters()

    with st.container(border=True):
        st.subheader("Keyword Search")
        with st.form("keyword-search"):
            keywords = st.text_input("Keywords", placeholder="AI finance, faceless history")
            duration = st.selectbox("Duration", list(KeywordScraper.DURATION_FILTERS.keys()), index=1)
            date = st.selectbox("Upload date", list(KeywordScraper.DATE_FILTERS.keys()), index=5)
            sort = st.selectbox("Sort by", ["Relevance", "Popularity (Views)", "Upload Date", "Rating"])
            locale = st.selectbox("Region and language", ["Vietnam (vi)", "United States (en)", "United Kingdom (en)", "Australia (en)", "Canada (en)", "France (fr)", "Germany (de)", "Japan (ja)", "South Korea (ko)"])
            submitted = st.form_submit_button("Start scan", type="primary", icon=":material/search:")
        if submitted:
            clean_keywords = [item.strip() for item in keywords.split(",") if item.strip()]
            if not clean_keywords:
                st.error("Nhập ít nhất một keyword.")
            elif get_job_manager().is_busy():
                st.error("Đang có job khác chạy.")
            else:
                params = build_search_params({"duration": duration, "date": date, "sort": sort, "locale": locale})
                add_keyword_history(", ".join(clean_keywords))
                # Preserve desktop semantics: the final keyword owns Load More.
                def job(token, progress):
                    final = None
                    for index, keyword in enumerate(clean_keywords, start=1):
                        final = run_keyword_search(token, lambda value, msg: progress(int(((index - 1) * 100 + value) / len(clean_keywords)), msg), keyword, params)
                    return final
                candidate_generation = current_generation(st) + 1
                if _submit("keyword", job, generation=candidate_generation):
                    st.session_state["generation_id"] = candidate_generation
                    st.session_state["channel_map"] = OrderedDict()
                    st.session_state["current_keyword"] = clean_keywords[-1]
                    add_keyword_history(", ".join(clean_keywords))

    status = render_job(st.session_state.get("active_job_id") or st.session_state.get("last_job_id"), "Keyword Search")
    if status and status.state in {"running", "cancelling"}:
        if st.button("Stop current job", icon=":material/stop:"):
            get_job_manager().cancel(status.job_id)
        st.caption("Bấm Reload hoặc tương tác với app để cập nhật trạng thái nếu trình duyệt không tự poll.")

    frame = channel_frame(st.session_state["channel_map"])
    filtered = filter_channel_frame(frame, filters)
    st.subheader(f"Channels ({len(filtered)})")
    display_channel_table(filtered)

    with st.container(horizontal=True):
        busy = get_job_manager().is_busy()
        if st.button("Load more", disabled=busy or not st.session_state.get("current_scraper"), icon=":material/add:"):
            scraper = st.session_state.get("current_scraper")
            _submit("keyword", lambda token, progress: run_keyword_search(token, progress, st.session_state.get("current_scraper_keyword", ""), {}, scraper=scraper))
        if st.button("Deep scan", disabled=busy or frame.empty, icon=":material/manage_search:"):
            pending = [(cid, info.channel_name) for cid, info in st.session_state["channel_map"].items() if info.scan_status != "done"]
            threads = st.number_input("Workers", min_value=1, max_value=4, value=2, step=1, key="deep_workers")
            candidate_generation = current_generation(st) + 1
            if _submit(
                "deep_scan",
                lambda token, progress: run_deep_scan(token, progress, pending, int(threads), cookie_path),
                generation=candidate_generation,
                uses_cookie=bool(cookie_path),
            ):
                st.session_state["generation_id"] = candidate_generation
        if st.button("Save session", disabled=frame.empty, icon=":material/save:"):
            save_session(st.session_state.get("current_keyword", ""), "Keyword Search", list(st.session_state["channel_map"].values()))
            st.success("Đã lưu session.")

    if not frame.empty:
        c1, c2, c3 = st.columns(3)
        c1.download_button("CSV", csv_bytes(frame), "niche_analysis.csv", "text/csv", width="stretch")
        c2.download_button("Excel", xlsx_bytes(frame), "niche_analysis.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
        c3.download_button("HTML", html_bytes(frame), "niche_analysis.html", "text/html", width="stretch")

    with st.expander("Restore a saved session"):
        sessions = list_sessions()
        if sessions:
            choice = st.selectbox("Session", sessions, format_func=lambda item: f"#{item['id']} — {item['keyword']} — {item['scanned_at']}")
            if st.button("Restore"):
                if get_job_manager().is_busy():
                    st.error("Không thể restore khi đang có job chạy. Hãy chờ hoặc dừng job trước.")
                else:
                    next_generation(st)
                    st.session_state["channel_map"] = OrderedDict((item["channel_id"], _dict_to_channel(item)) for item in load_session(choice["id"]))
                    st.session_state["current_scraper"] = None
                    st.session_state["current_scraper_keyword"] = None
                    st.session_state["current_keyword"] = choice["keyword"]
                    st.success("Đã phục hồi session.")
        else:
            st.caption("Chưa có session đã lưu.")

    with st.expander("Watchlist"):
        watchlist = load_watchlist()
        if watchlist:
            st.dataframe(pd.DataFrame([item.to_dict() for item in watchlist]), hide_index=True, alt="Saved channel watchlist")
            remove_id = st.text_input("Channel ID to remove")
            if st.button("Remove from watchlist") and remove_id:
                remove_from_watchlist(remove_id.strip())
                st.success("Đã xóa.")
        else:
            st.caption("Watchlist đang trống.")
        save_id = st.text_input("Channel ID to save")
        if st.button("Save channel to watchlist") and save_id:
            info = st.session_state["channel_map"].get(save_id.strip())
            if info:
                save_to_watchlist(info)
                st.success("Đã lưu vào watchlist.")
            else:
                st.error("Channel ID chưa có trong kết quả hiện tại.")

