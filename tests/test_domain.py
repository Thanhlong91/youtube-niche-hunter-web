"""Tests for the pure domain layer (plan Task 3)."""

import unittest
from collections import OrderedDict

from models import ChannelInfo, VideoInfo
from web.domain import (
    build_search_params,
    channel_dto,
    dict_to_channel,
    job_dto,
    merge_deep_scan_results,
    merge_keyword_videos,
    repeated_keywords,
)
from web.jobs import JobStatus


def _video(channel_id: str, video_id: str, title: str = "T") -> VideoInfo:
    return VideoInfo(
        video_id=video_id,
        title=title,
        channel_id=channel_id,
        channel_name="Ch",
        view_count=10,
        thumbnail_url=f"https://img/{video_id}.jpg",
    )


class TestBuildSearchParams(unittest.TestCase):
    def test_locale_maps_to_gl_hl(self):
        params = build_search_params({"locale": "Japan (ja)"})
        self.assertEqual((params["gl"], params["hl"]), ("JP", "ja"))

    def test_unknown_locale_falls_back_to_vn(self):
        params = build_search_params({"locale": "Nowhere (zz)"})
        self.assertEqual((params["gl"], params["hl"]), ("VN", "vi"))

    def test_filter_labels_map_to_api_keys(self):
        params = build_search_params({
            "duration": "> 20 min (long)",
            "date": "This year",
            "sort": "Popularity (Views)",
        })
        self.assertEqual(params["duration"], "long")
        self.assertEqual(params["upload_date"], "year")
        self.assertEqual(params["sort_by"], "view_count")

    def test_defaults_and_features(self):
        params = build_search_params({})
        self.assertEqual(params["sort_by"], "relevance")
        self.assertIsNone(params["upload_date"])
        self.assertIsNone(params["duration"])
        self.assertEqual(params["features"], [])


class TestDictToChannel(unittest.TestCase):
    def test_snake_case_round_trip(self):
        info = ChannelInfo(
            channel_id="UC123",
            channel_name="Chan",
            channel_url="https://www.youtube.com/channel/UC123",
            subscriber_count=42,
            has_shorts=True,
            spike_ratio=1.75,
            scan_status="done",
        )
        restored = dict_to_channel(info.to_dict())
        self.assertEqual(restored.channel_id, "UC123")
        self.assertEqual(restored.subscriber_count, 42)
        self.assertTrue(restored.has_shorts)
        self.assertEqual(restored.spike_ratio, 1.75)

    def test_display_keys_fallback(self):
        restored = dict_to_channel({
            "Channel ID": "UC999",
            "Channel": "Disp",
            "Subscribers": 7,
            "Has Shorts": "Yes",
            "Age (days)": 3,
        })
        self.assertEqual(restored.channel_id, "UC999")
        self.assertEqual(restored.channel_name, "Disp")
        self.assertTrue(restored.has_shorts)
        self.assertEqual(restored.channel_age_days, 3)


class TestMergeKeywordVideos(unittest.TestCase):
    def test_dedupes_and_creates_stubs(self):
        channel_map: OrderedDict = OrderedDict()
        channel_map["UCexist"] = ChannelInfo(channel_id="UCexist", channel_name="E", scan_status="done")
        merge_keyword_videos(channel_map, [
            _video("UCexist", "v1"),
            _video("UCnew1", "v2", title="First"),
            _video("UCnew1", "v3"),
            _video("", "v4"),
        ])
        self.assertEqual(list(channel_map.keys()), ["UCexist", "UCnew1"])
        stub = channel_map["UCnew1"]
        self.assertEqual(stub.scan_status, "pending")
        self.assertEqual(stub.trigger_video_title, "First")
        self.assertEqual(stub.trigger_video_id, "v2")
        self.assertEqual(stub.channel_url, "https://www.youtube.com/channel/UCnew1")


class TestMergeDeepScan(unittest.TestCase):
    def test_preserves_trigger_fields(self):
        channel_map: OrderedDict = OrderedDict()
        channel_map["UC1"] = ChannelInfo(
            channel_id="UC1", channel_name="Old", scan_status="pending",
            trigger_video_title="Trig", trigger_video_id="tid", trigger_video_thumb="tthumb",
        )
        scanned = ChannelInfo(channel_id="UC1", channel_name="New", subscriber_count=100, scan_status="done")
        merge_deep_scan_results(channel_map, {"channels": [scanned], "completed": 1, "total": 1})
        merged = channel_map["UC1"]
        self.assertEqual(merged.scan_status, "done")
        self.assertEqual(merged.subscriber_count, 100)
        self.assertEqual(merged.trigger_video_title, "Trig")
        self.assertEqual(merged.trigger_video_id, "tid")
        self.assertEqual(merged.trigger_video_thumb, "tthumb")


class TestRepeatedKeywords(unittest.TestCase):
    def test_counts_and_stop_words(self):
        # Words of 2 letters or fewer are excluded (desktop behavior: len(word) > 2).
        rows = repeated_keywords(["gpt tools", "gpt agents", "the gpt tools"])
        pairs = {(row["Keyword / phrase"], row["Videos"]) for row in rows}
        self.assertIn(("gpt", 3), pairs)
        self.assertIn(("tools", 2), pairs)
        self.assertIn(("gpt tools", 2), pairs)
        words = {row["Keyword / phrase"] for row in rows}
        self.assertNotIn("agents", words)  # count 1 filtered out
        self.assertNotIn("the", words)  # stop word
        self.assertNotIn("ai", words)  # 2-letter words excluded
        self.assertEqual(
            repeated_keywords(["ai tools", "ai agents"]), []
        )


class TestChannelDto(unittest.TestCase):
    EXPECTED_KEYS = {
        "channel_id", "channel_name", "channel_url", "subscriber_count", "total_videos",
        "total_view", "avg_view_recent10", "avg_view_long", "first_video_date",
        "last_video_date", "avg_video_length_min", "has_shorts", "spike_ratio",
        "view_per_sub", "channel_age_days", "is_active", "scan_status", "error_message",
        "trigger_video_title", "trigger_video_id", "trigger_video_thumb", "niche_score",
        "recent_views",
    }

    def test_pending_has_no_niche_score(self):
        dto = channel_dto(ChannelInfo(channel_id="UC1", scan_status="pending"))
        self.assertEqual(set(dto.keys()), self.EXPECTED_KEYS)
        self.assertIsNone(dto["niche_score"])

    def test_done_has_integer_niche_score(self):
        info = ChannelInfo(
            channel_id="UC1", channel_name="C", subscriber_count=1000,
            spike_ratio=2.0, view_per_sub=0.5, avg_view_long=100000,
            channel_age_days=100, last_video_date="20991201", scan_status="done",
        )
        dto = channel_dto(info)
        self.assertIsInstance(dto["niche_score"], int)
        self.assertTrue(0 <= dto["niche_score"] <= 100)


class TestJobDto(unittest.TestCase):
    def test_none_passthrough(self):
        self.assertIsNone(job_dto(None))

    def test_fields(self):
        status = JobStatus(
            job_id="j1", owner_session_id="s1", generation_id=2, kind="keyword",
            state="running", progress=40, message="msg", error=None,
        )
        dto = job_dto(status)
        self.assertEqual(
            set(dto.keys()), {"job_id", "kind", "state", "progress", "message", "error"}
        )
        self.assertEqual(dto["job_id"], "j1")
        self.assertEqual(dto["progress"], 40)


if __name__ == "__main__":
    unittest.main()
