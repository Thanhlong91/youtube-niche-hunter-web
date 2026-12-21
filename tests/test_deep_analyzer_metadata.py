"""Regression tests for channel metadata (subscribers, age, activity, video count).

yt-dlp flat playlists no longer provide channel_follower_count, lockup
metadata rows contain their upload date in the single row, and watch-page
HTML may be replaced by a bot-check variant on datacenter IPs. These tests
pin the /about aboutChannelViewModel + lockup relative-date fallbacks.
"""

import json
import unittest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from analysis.deep_analyzer import DeepAnalyzer
import analysis.deep_analyzer as deep_analyzer_module

TODAY = date.today()


def _ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def _entries(n: int = 5) -> list[dict]:
    return [
        {"id": f"vid{i}", "title": f"T{i}", "view_count": (i + 1) * 1000, "duration": 600}
        for i in range(n)
    ]


def _fake_urlopen(html: str):
    page = MagicMock()
    page.__enter__.return_value.read.return_value = html.encode("utf-8")
    return page


def _videos_page_with_oldest_chip(newest_lockup: dict | None = None) -> str:
    contents = [{"richItemRenderer": {"content": newest_lockup}}] if newest_lockup else []
    initial = {
        "contents": {
            "twoColumnBrowseResultsRenderer": {
                "tabs": [
                    {
                        "tabRenderer": {
                            "title": "Videos",
                            "content": {
                                "richGridRenderer": {
                                    "header": {
                                        "chipBarViewModel": {
                                            "chips": [
                                                {
                                                    "chipViewModel": {
                                                        "text": "Oldest",
                                                        "tapCommand": {
                                                            "innertubeCommand": {
                                                                "continuationCommand": {
                                                                    "token": "fixture-token"
                                                                }
                                                            }
                                                        },
                                                    }
                                                }
                                            ]
                                        }
                                    },
                                    "contents": contents,
                                }
                            },
                        }
                    }
                ]
            }
        }
    }
    return "var ytInitialData = " + json.dumps(initial) + ";"


def _lockup(video_id: str, date_text: str, date_label: str) -> dict:
    return {
        "lockupViewModel": {
            "contentId": video_id,
            "metadata": {
                "lockupMetadataViewModel": {
                    "metadata": {
                        "contentMetadataViewModel": {
                            "metadataRows": [
                                {
                                    "metadataParts": [
                                        {"text": {"content": "1.5M"}},
                                        {
                                            "text": {"content": date_text},
                                            "accessibilityLabel": date_label,
                                        },
                                    ]
                                }
                            ]
                        }
                    }
                }
            },
        }
    }


class TestCountAndDateParsing(unittest.TestCase):
    def setUp(self):
        self.analyzer = DeepAnalyzer(cookie_path="missing-fixture-cookie.txt")

    def test_parse_count_text_suffixes_and_locale_units(self):
        parse = self.analyzer._parse_count_text
        self.assertEqual(parse("4.36M subscribers"), 4_360_000)
        self.assertEqual(parse("80.9K subscribers"), 80_900)
        self.assertEqual(parse("1.2B views"), 1_200_000_000)
        self.assertEqual(parse("841,979,328 views"), 841_979_328)
        self.assertEqual(parse("879 videos"), 879)
        self.assertEqual(parse("461 thousand subscribers"), 461_000)
        self.assertEqual(parse("1.5 million views"), 1_500_000)
        self.assertEqual(parse("No subscribers"), 0)
        self.assertEqual(parse(""), 0)
        self.assertEqual(parse(None), 0)

    def test_parse_joined_date_text_and_dict(self):
        parse = self.analyzer._parse_joined_date
        self.assertEqual(parse("Joined Apr 7, 2017"), "20170407")
        self.assertEqual(parse({"content": "Joined Jan 31, 2013"}), "20130131")
        self.assertEqual(parse("Joined Sept 12, 2015"), "20150912")
        self.assertIsNone(parse(""))
        self.assertIsNone(parse("Joined someday"))
        self.assertIsNone(parse(None))

    def test_estimate_relative_text_short_and_long_forms(self):
        estimate = self.analyzer._estimate_date_from_relative_text
        cases = {
            "2d ago": 2,
            "2 days ago": 2,
            "3w ago": 21,
            "2mo ago": 60,
            "6y ago": 6 * 365,
            "11 years ago": 11 * 365,
            "Streamed 2 years ago": 2 * 365,
            "5h ago": 0,
            "30 minutes ago": 0,
            "2 năm trước": 2 * 365,
        }
        for text, days in cases.items():
            with self.subTest(text=text):
                self.assertEqual(
                    estimate(text),
                    _ymd(TODAY - timedelta(days=days)),
                )


class TestFetchAboutMetadata(unittest.TestCase):
    def setUp(self):
        self.analyzer = DeepAnalyzer(cookie_path="missing-fixture-cookie.txt")

    def _about_html(self, avm: dict) -> str:
        data = {
            "metadata": {
                "channelMetadataRenderer": {"title": "Fireship"},
                "aboutChannelViewModel": avm,
            }
        }
        return "<html><script>var ytInitialData = " + json.dumps(data) + ";</script></html>"

    def test_parses_subscribers_views_videos_and_join_date(self):
        html = self._about_html(
            {
                "subscriberCountText": "4.36M subscribers",
                "viewCountText": "841,979,328 views",
                "videoCountText": "879 videos",
                "joinedDateText": {"content": "Joined Apr 7, 2017"},
                "description": "x" * 5000,
            }
        )
        with patch.object(
            deep_analyzer_module.urllib.request,
            "urlopen",
            return_value=_fake_urlopen(html),
        ) as urlopen:
            result = self.analyzer._fetch_about_metadata("UCfixture")

        self.assertEqual(result["channel_name"], "Fireship")
        self.assertEqual(result["subscriber_count"], 4_360_000)
        self.assertEqual(result["total_view"], 841_979_328)
        self.assertEqual(result["video_count"], 879)
        self.assertEqual(result["joined_date"], "20170407")
        called_url = urlopen.call_args.args[0].full_url
        self.assertIn("/channel/UCfixture/about", called_url)

    def test_public_wrapper_delegates_to_private_fetch(self):
        with patch.object(
            self.analyzer, "_fetch_about_metadata", return_value={"subscriber_count": 1}
        ) as inner:
            self.assertEqual(self.analyzer.fetch_about_metadata("UCfixture"), {"subscriber_count": 1})
        inner.assert_called_once_with("UCfixture")

    def test_returns_empty_dict_when_fetch_or_parse_fails(self):
        with patch.object(
            deep_analyzer_module.urllib.request, "urlopen", side_effect=OSError("boom")
        ):
            result = self.analyzer._fetch_about_metadata("UCfixture")
        self.assertEqual(result, {})

        with patch.object(
            deep_analyzer_module.urllib.request,
            "urlopen",
            return_value=_fake_urlopen("<html>no initial data</html>"),
        ):
            self.assertEqual(self.analyzer._fetch_about_metadata("UCfixture"), {})


class TestVideosTabLockupDates(unittest.TestCase):
    def setUp(self):
        self.analyzer = DeepAnalyzer(cookie_path="missing-fixture-cookie.txt")

    def test_single_row_lockup_yields_oldest_and_newest_dates(self):
        page_html = _videos_page_with_oldest_chip(_lockup("newest-fixture", "2d ago", "2 days ago"))
        browse_payload = {
            "onResponseReceivedActions": [
                {
                    "reloadContinuationItemsCommand": {
                        "continuationItems": [
                            {
                                "richItemRenderer": {
                                    "content": _lockup("oldest-fixture", "6y ago", "6 years ago")
                                }
                            }
                        ]
                    }
                }
            ]
        }
        browse = MagicMock()
        browse.__enter__.return_value.read.return_value = json.dumps(browse_payload).encode()

        with patch("time.sleep"), patch(
            "analysis.deep_analyzer.urllib.request.urlopen",
            side_effect=[_fake_urlopen(page_html), browse],
        ):
            result = self.analyzer._fetch_videos_tab_info("UCfixture")

        self.assertEqual(result, ("oldest-fixture", "6 years ago", "2 days ago"))

    def test_oldest_info_wrapper_keeps_two_tuple_contract(self):
        page_html = _videos_page_with_oldest_chip(_lockup("newest-fixture", "2d ago", "2 days ago"))
        browse_payload = {
            "onResponseReceivedActions": [
                {
                    "reloadContinuationItemsCommand": {
                        "continuationItems": [
                            {
                                "richItemRenderer": {
                                    "content": _lockup("oldest-fixture", "6y ago", "6 years ago")
                                }
                            }
                        ]
                    }
                }
            ]
        }
        browse = MagicMock()
        browse.__enter__.return_value.read.return_value = json.dumps(browse_payload).encode()
        with patch("time.sleep"), patch(
            "analysis.deep_analyzer.urllib.request.urlopen",
            side_effect=[_fake_urlopen(page_html), browse],
        ):
            result = self.analyzer._fetch_oldest_video_info_innertube("UCfixture")
        self.assertEqual(result, ("oldest-fixture", "6 years ago"))


class TestAnalyzeChannelFallbacks(unittest.TestCase):
    def setUp(self):
        self.analyzer = DeepAnalyzer(cookie_path="missing-fixture-cookie.txt")
        self.about = {
            "subscriber_count": 4_360_000,
            "total_view": 841_979_328,
            "video_count": 879,
            "joined_date": "20170407",
        }

    def _run(self, **patches):
        defaults = {
            "_fetch_videos_data": {
                "entries": _entries(),
                "channel": "Fireship",
                "channel_follower_count": None,
            },
            "_fetch_videos_tab_info": ("vid4", "6y ago", "2d ago"),
            "_fetch_about_metadata": self.about,
            "_fetch_video_date": None,
            "_fetch_channel_video_count": 0,
            "_fetch_channel_total_view": 0,
        }
        defaults.update(patches)
        managers = []
        for name, value in defaults.items():
            if isinstance(value, Exception) or callable(value):
                managers.append(patch.object(self.analyzer, name, side_effect=value))
            else:
                managers.append(patch.object(self.analyzer, name, return_value=value))
        with patch("web.logging.log"):
            for manager in managers:
                manager.start()
            try:
                return self.analyzer.analyze_channel("UCsBjURrPoezykLs9EqgamOA", "Fireship")
            finally:
                for manager in managers:
                    manager.stop()

    def test_about_and_relative_dates_replace_missing_ytdlp_and_watch_data(self):
        info = self._run()
        self.assertEqual(info.scan_status, "done")
        self.assertEqual(info.subscriber_count, 4_360_000)
        self.assertEqual(info.total_videos, 879)
        self.assertEqual(info.total_view, 841_979_328)
        self.assertEqual(info.first_video_date, "20170407")
        self.assertEqual(info.channel_age_days, (TODAY - date(2017, 4, 7)).days)
        self.assertEqual(info.last_video_date, _ymd(TODAY - timedelta(days=2)))
        self.assertTrue(info.is_active)
        self.assertGreater(info.view_per_sub, 0)

    def test_exact_watch_dates_take_priority_when_available(self):
        class _DateSequence:
            def __init__(self):
                self.values = ["20200101", "20261220"]

            def __call__(self, _video_id):
                return self.values.pop(0)

        info = self._run(_fetch_video_date=_DateSequence())
        self.assertEqual(info.first_video_date, "20200101")
        self.assertEqual(info.last_video_date, "20261220")

    def test_fallbacks_when_about_and_joined_date_missing(self):
        info = self._run(
            _fetch_about_metadata={},
            _fetch_videos_data={
                "entries": _entries(),
                "channel": "Fireship",
                "channel_follower_count": 1234,
            },
            _fetch_videos_tab_info=("vid4", "3 years ago", ""),
            _fetch_channel_video_count=42,
            _fetch_channel_total_view=0,
            _fetch_video_date=None,
        )
        self.assertEqual(info.subscriber_count, 1234)
        self.assertEqual(info.total_videos, 42)
        self.assertEqual(info.total_view, 15000)
        self.assertEqual(info.first_video_date, _ymd(TODAY - timedelta(days=3 * 365)))
        self.assertIsNone(info.last_video_date)
        self.assertFalse(info.is_active)

    def test_about_video_count_never_below_fetched_entries(self):
        info = self._run(
            _fetch_videos_data={
                "entries": _entries(10),
                "channel": "Fireship",
                "channel_follower_count": None,
            },
            _fetch_about_metadata={**self.about, "video_count": 3},
        )
        self.assertEqual(info.total_videos, 10)


if __name__ == "__main__":
    unittest.main()
