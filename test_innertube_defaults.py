"""Regression checks: the desktop port must not require an operator API key."""

import importlib
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from analysis.deep_analyzer import DeepAnalyzer
import scrapers.outlier_scraper as outlier


class InnerTubeDefaultsTest(unittest.TestCase):
    def test_outlier_posts_without_operator_key(self):
        with patch.dict(os.environ):
            os.environ.pop("INNERTUBE_API_KEY", None)
            importlib.reload(outlier)
            scraper = outlier.OutlierScraper()
            response = MagicMock()
            response.json.return_value = {"contents": {"fixture": True}}
            with patch.object(scraper._session, "post", return_value=response) as post:
                result = scraper._post_innertube(outlier.INNERTUBE_BROWSE_URL, {"browseId": "UCfixture"})
            self.assertEqual(result, {"contents": {"fixture": True}})
            self.assertEqual(
                post.call_args.args[0],
                "https://www.youtube.com/youtubei/v1/browse?key=AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8",
            )

    def test_oldest_lookup_continues_without_operator_key(self):
        initial = {"contents": {"twoColumnBrowseResultsRenderer": {"tabs": [{
            "tabRenderer": {"title": "Videos", "content": {"richGridRenderer": {
                "header": {"chipBarViewModel": {"chips": [{"chipViewModel": {
                    "text": "Oldest", "tapCommand": {"innertubeCommand": {
                        "continuationCommand": {"token": "fixture-continuation"}
                    }}
                }}]}}
            }}}
        }]}}}
        continuation = {"onResponseReceivedActions": [{"reloadContinuationItemsCommand": {
            "continuationItems": [{"richItemRenderer": {"content": {"videoRenderer": {
                "videoId": "oldest-fixture", "publishedTimeText": {"simpleText": "3 years ago"}
            }}}}]
        }}]}
        page = MagicMock()
        page.__enter__.return_value.read.return_value = (
            "var ytInitialData = " + json.dumps(initial) + ";"
        ).encode()
        browse = MagicMock()
        browse.__enter__.return_value.read.return_value = json.dumps(continuation).encode()
        with patch.dict(os.environ):
            os.environ.pop("INNERTUBE_API_KEY", None)
            with patch("time.sleep"), patch(
                "analysis.deep_analyzer.urllib.request.urlopen", side_effect=[page, browse]
            ) as urlopen:
                result = DeepAnalyzer(cookie_path="missing-fixture-cookie.txt")._fetch_oldest_video_info_innertube("UCfixture")
        self.assertEqual(result, ("oldest-fixture", "3 years ago"))
        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data)["continuation"], "fixture-continuation")


if __name__ == "__main__":
    unittest.main()
