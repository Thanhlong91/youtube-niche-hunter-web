"""Streamlit session state helpers kept separate from business modules."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any
from uuid import uuid4


def init_session_state(st: Any) -> None:
    defaults = {
        "session_id": uuid4().hex,
        "generation_id": 0,
        "active_job_id": None,
        "last_job_id": None,
        "last_job_kind": None,
        "current_keyword": "",
        "current_mode": "Keyword Search",
        "keyword_scrapers": {},
        "current_scraper_keyword": None,
        "channel_map": OrderedDict(),
        "master_frame": None,
        "selected_channel_ids": [],
        "cookie_path": None,
        "session_cookie_digest": None,
        "cookie_consumed_digest": None,
        "cookie_job_id": None,
        "last_artifact": None,
        "last_error": None,
        "restore_requested": False,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def next_generation(st: Any) -> int:
    generation = int(st.session_state.get("generation_id", 0)) + 1
    st.session_state["generation_id"] = generation
    return generation


def current_generation(st: Any) -> int:
    return int(st.session_state.get("generation_id", 0))
