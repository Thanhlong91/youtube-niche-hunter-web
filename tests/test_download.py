"""Tests for the video/MP3 download tab (probe + job manager + endpoints)."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import requests

from tests.api_helpers import get_server, wait_for


class DownloadUrlTest(unittest.TestCase):
    def test_youtube_links_are_canonicalized(self):
        from web.downloader import normalize_video_url

        cases = {
            "https://www.youtube.com/watch?v=jNQXAC9IVRw": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "https://youtu.be/jNQXAC9IVRw?t=10": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "https://www.youtube.com/shorts/jNQXAC9IVRw": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "https://m.youtube.com/watch?v=jNQXAC9IVRw&list=PL123": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "https://www.youtube.com/embed/jNQXAC9IVRw": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_video_url(raw), expected)

    def test_other_platform_links_are_accepted(self):
        from web.downloader import normalize_video_url

        cases = {
            "https://vimeo.com/76979871": "https://vimeo.com/76979871",
            "https://www.tiktok.com/@user/video/7300000000000000000?is_from_webapp=1": (
                "https://www.tiktok.com/@user/video/7300000000000000000?is_from_webapp=1"
            ),
            "https://www.dailymotion.com/video/x8nd7z3": "https://www.dailymotion.com/video/x8nd7z3",
            "dailymotion.com/video/x8nd7z3": "https://dailymotion.com/video/x8nd7z3",
            "https://x.com/user/status/12345?s=20#frag": "https://x.com/user/status/12345?s=20",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_video_url(raw), expected)

    def test_youtube_channel_links_rejected(self):
        from web.downloader import DownloadError, normalize_video_url

        with self.assertRaises(DownloadError) as caught:
            normalize_video_url("https://www.youtube.com/@Fireship")
        self.assertEqual(
            str(caught.exception),
            "Không tìm thấy ID video trong link YouTube. Hãy dán link video cụ thể.",
        )

    def test_empty_and_unsupported_schemes_rejected(self):
        from web.downloader import DownloadError, normalize_video_url

        with self.assertRaises(DownloadError) as caught:
            normalize_video_url("   ")
        self.assertEqual(str(caught.exception), "Hãy dán link video.")
        for raw in ("ftp://example.com/video.mp4", "file:///etc/passwd", "javascript:alert(1)"):
            with self.subTest(raw=raw):
                with self.assertRaises(DownloadError) as caught:
                    normalize_video_url(raw)
                self.assertEqual(str(caught.exception), "Chỉ hỗ trợ link http/https.")

    def test_private_and_local_hosts_rejected(self):
        from web.downloader import DownloadError, normalize_video_url

        blocked = [
            "http://localhost:8080/video",
            "http://localhost/x",
            "http://127.0.0.1/x",
            "http://[::1]/x",
            "http://192.168.1.1/x",
            "http://10.0.0.5/x",
            "http://172.16.0.1/x",
            "http://169.254.169.254/latest/meta-data",
            "http://printer.local/x",
            "http://2130706433/x",
            "http://0x7f000001/x",
        ]
        for raw in blocked:
            with self.subTest(raw=raw):
                with self.assertRaises(DownloadError) as caught:
                    normalize_video_url(raw)
                self.assertEqual(
                    str(caught.exception),
                    "Không hỗ trợ link trỏ tới địa chỉ mạng nội bộ.",
                )
                self.assertEqual(caught.exception.status_code, 422)

    def test_nonstandard_port_rejected(self):
        from web.downloader import DownloadError, normalize_video_url

        with self.assertRaises(DownloadError) as caught:
            normalize_video_url("http://example.com:22/x")
        self.assertEqual(str(caught.exception), "Chỉ hỗ trợ link http/https cổng 80 hoặc 443.")

    def test_too_long_url_rejected(self):
        from web.downloader import DownloadError, normalize_video_url

        with self.assertRaises(DownloadError) as caught:
            normalize_video_url("https://example.com/" + "a" * 3000)
        self.assertEqual(str(caught.exception), "Link quá dài (tối đa 2048 ký tự).")


class ProbeVideoTest(unittest.TestCase):
    def _patch_extract(self, payload):
        patcher = mock.patch("web.downloader._extract_info", return_value=payload)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _info(self, **overrides):
        info = {
            "id": "jNQXAC9IVRw",
            "title": "Video Test",
            "channel": "Kênh Test",
            "duration": 252,
            "view_count": 12345,
            "upload_date": "20261214",
            "thumbnail": "https://i.ytimg.com/vi/jNQXAC9IVRw/hq.jpg",
            "is_live": False,
            "formats": [
                {"height": 360, "vcodec": "avc1", "acodec": "none", "ext": "mp4", "filesize": 20_000_000},
                {"height": 720, "vcodec": "avc1", "acodec": "none", "ext": "mp4", "filesize": 60_000_000},
                {"height": 1080, "vcodec": "avc1", "acodec": "none", "ext": "mp4", "filesize": 120_000_000},
                {"vcodec": "none", "acodec": "mp4a", "ext": "m4a", "filesize": 6_000_000, "abr": 128},
            ],
        }
        info.update(overrides)
        return info

    def test_probe_builds_video_and_audio_options(self):
        from web.downloader import probe_video

        self._patch_extract(self._info())
        result = probe_video("https://youtu.be/jNQXAC9IVRw")

        self.assertEqual(result["url"], "https://www.youtube.com/watch?v=jNQXAC9IVRw")
        self.assertEqual(result["platform"], "YouTube")
        self.assertEqual(result["title"], "Video Test")
        self.assertEqual(result["duration_seconds"], 252)
        self.assertEqual([item["height"] for item in result["video_options"]], [360, 720, 1080])
        sizes = {item["height"]: item["size_bytes"] for item in result["video_options"]}
        self.assertEqual(sizes[720], 66_000_000)
        audio = {item["quality"]: item["size_bytes"] for item in result["audio_options"]}
        self.assertEqual(audio["128"], 4_032_000)
        self.assertEqual(audio["192"], 6_048_000)
        self.assertEqual(audio["320"], 10_080_000)
        self.assertEqual(audio["m4a"], 6_000_000)

    def test_probe_rejects_too_long_video(self):
        from web.downloader import DownloadError, probe_video

        self._patch_extract(self._info(duration=3601))
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://youtu.be/jNQXAC9IVRw")
        self.assertEqual(
            str(caught.exception),
            "Video dài hơn 60 phút — giới hạn của bản public để bảo vệ server.",
        )

    def test_probe_rejects_live_video(self):
        from web.downloader import DownloadError, probe_video

        self._patch_extract(self._info(is_live=True))
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://youtu.be/jNQXAC9IVRw")
        self.assertEqual(
            str(caught.exception),
            "Không hỗ trợ livestream đang phát hoặc video chưa ra mắt.",
        )

    def test_probe_maps_extractor_failure(self):
        from web.downloader import DownloadError, probe_video

        def boom(url, opts):
            raise RuntimeError("Sign in to confirm you're not a bot")

        patcher = mock.patch("web.downloader._extract_info", boom)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://youtu.be/jNQXAC9IVRw")
        self.assertEqual(caught.exception.status_code, 502)
        self.assertIn("Không lấy được thông tin video từ YouTube", str(caught.exception))

    def test_probe_accepts_other_platform_with_muxed_formats(self):
        from web.downloader import probe_video

        self._patch_extract({
            "id": "x8nd7z3",
            "title": "Clip Dailymotion",
            "uploader": "Kênh DM",
            "duration": 120,
            "view_count": None,
            "upload_date": None,
            "thumbnail": "https://example.com/t.jpg",
            "extractor_key": "Dailymotion",
            "width": 1280,
            "height": 720,
            "formats": [
                {"format_id": "hls-380", "height": 288, "ext": "mp4", "vcodec": "avc1.42001e",
                 "acodec": "mp4a.40.2", "protocol": "m3u8_native", "tbr": 460.56},
                {"format_id": "hls-720", "height": 720, "ext": "mp4", "vcodec": "avc1.64001f",
                 "acodec": "mp4a.40.2", "protocol": "m3u8_native", "tbr": 2149.28},
            ],
        })
        result = probe_video("https://www.dailymotion.com/video/x8nd7z3")

        self.assertEqual(result["url"], "https://www.dailymotion.com/video/x8nd7z3")
        self.assertEqual(result["platform"], "Dailymotion")
        self.assertEqual(result["channel_name"], "Kênh DM")
        self.assertEqual(result["view_count"], 0)
        self.assertEqual(result["subscriber_count"], 0)
        self.assertEqual([item["height"] for item in result["video_options"]], [288, 720])
        sizes = {item["height"]: item["size_bytes"] for item in result["video_options"]}
        # Muxed format already contains audio: do not double-count audio bytes.
        self.assertAlmostEqual(sizes[720], 32_239_200, delta=5)
        audio = {item["quality"]: item for item in result["audio_options"]}
        self.assertEqual(set(audio), {"128", "192", "320", "m4a"})
        self.assertEqual(audio["m4a"]["size_bytes"], 1_920_000)
        self.assertEqual(audio["192"]["size_bytes"], 2_880_000)

    def test_probe_hides_audio_options_for_silent_video(self):
        from web.downloader import probe_video

        self._patch_extract({
            "id": "1",
            "title": "No audio",
            "duration": 30,
            "extractor_key": "Generic",
            "formats": [
                {"height": 720, "ext": "mp4", "vcodec": "avc1", "acodec": "none", "filesize": 5_000_000},
            ],
        })
        result = probe_video("https://example.com/clip.mp4")

        self.assertEqual(result["url"], "https://example.com/clip.mp4")
        self.assertEqual(result["platform"], "example.com")
        self.assertEqual(result["audio_options"], [])
        self.assertEqual(result["video_options"][0]["size_bytes"], 5_000_000)

    def test_probe_accepts_audio_only_source(self):
        from web.downloader import probe_video

        self._patch_extract({
            "id": "123",
            "title": "Track Test",
            "uploader": "DJ Test",
            "duration": 200,
            "extractor_key": "Soundcloud",
            "thumbnail": "https://example.com/cover.jpg",
            "formats": [
                {"format_id": "mp3_128", "ext": "mp3", "vcodec": None, "acodec": "mp3",
                 "abr": 128, "filesize": 3_200_000},
            ],
        })
        result = probe_video("https://soundcloud.com/dj-test/track-test")

        self.assertEqual(result["platform"], "SoundCloud")
        self.assertEqual(result["video_options"], [])
        audio = {item["quality"]: item for item in result["audio_options"]}
        self.assertEqual(set(audio), {"128", "192", "320", "m4a"})
        self.assertEqual(audio["m4a"]["size_bytes"], 3_200_000)
        self.assertEqual(audio["128"]["size_bytes"], 3_200_000)

    def test_probe_rejects_source_without_media_formats(self):
        from web.downloader import DownloadError, probe_video

        self._patch_extract({
            "id": "1", "title": "Trang trống", "duration": 30,
            "extractor_key": "Generic", "formats": [],
        })
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://example.com/page")
        self.assertEqual(
            str(caught.exception),
            "Link này không có video hoặc âm thanh để tải.",
        )

    def test_probe_maps_login_required_error(self):
        from web.downloader import DownloadError, probe_video

        def need_login(url, opts):
            raise RuntimeError(
                "ERROR: [vimeo] 76979871: The web client only works when logged-in. "
                "Use --cookies, --cookies-from-browser, --username and --password"
            )

        patcher = mock.patch("web.downloader._extract_info", need_login)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://vimeo.com/76979871")
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.code, "login_required")
        self.assertIn("đăng nhập", str(caught.exception))
        self.assertIn("Cookie", str(caught.exception))

    def test_probe_maps_unsupported_url_error(self):
        from web.downloader import DownloadError, probe_video

        def unsupported(url, opts):
            raise RuntimeError("ERROR: Unsupported URL: https://example.com/page")

        patcher = mock.patch("web.downloader._extract_info", unsupported)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://example.com/page")
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.code, "unsupported")
        self.assertIn("không được hỗ trợ", str(caught.exception))

    def test_probe_maps_generic_upstream_error_without_youtube_wording(self):
        from web.downloader import DownloadError, probe_video

        def boom(url, opts):
            raise RuntimeError("Unable to extract player data")

        patcher = mock.patch("web.downloader._extract_info", boom)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.assertRaises(DownloadError) as caught:
            probe_video("https://www.dailymotion.com/video/x8nd7z3")
        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(caught.exception.code, "upstream")
        self.assertEqual(
            str(caught.exception),
            "Không lấy được thông tin video. Link có thể sai, video bị xoá/private "
            "hoặc nền tảng đang chặn server — thử lại sau ít phút.",
        )

    def test_build_filename_sanitizes_forbidden_characters(self):
        from web.downloader import build_filename

        name = build_filename('A/B:C*D?"E<F>G|H' + "x" * 200, "video", "720", ".mp4")
        self.assertTrue(name.endswith(" [720p].mp4"))
        for bad in '\\/:*?"<>|':
            self.assertNotIn(bad, name)
        self.assertLessEqual(len(name), 140)


class FriendlyDownloadErrorTest(unittest.TestCase):
    def _job(self, kind="video", quality="720"):
        from web.downloader import DownloadJob

        return DownloadJob(
            job_id="j1", session_id="s1", url="https://www.dailymotion.com/video/x8nd7z3",
            kind=kind, quality=quality, work_dir="unused",
        )

    def test_maps_generic_403_wording(self):
        from web.downloader import _friendly_download_error

        err = _friendly_download_error(
            RuntimeError("ERROR: unable to download video data: HTTP Error 403: Forbidden"),
            self._job(),
        )
        self.assertEqual(err.status_code, 502)
        self.assertEqual(err.code, "upstream")
        self.assertIn("403", str(err))
        self.assertNotIn("YouTube", str(err))
        self.assertIn("cookie", str(err).lower())

    def test_maps_login_required(self):
        from web.downloader import _friendly_download_error

        err = _friendly_download_error(
            RuntimeError("ERROR: [vimeo] The web client only works when logged-in. Use --cookies"),
            self._job("audio", "m4a"),
        )
        self.assertEqual(err.status_code, 422)
        self.assertEqual(err.code, "login_required")
        self.assertIn("đăng nhập", str(err))

    def test_maps_unsupported_url(self):
        from web.downloader import _friendly_download_error

        err = _friendly_download_error(
            RuntimeError("ERROR: Unsupported URL: https://example.com/page"),
            self._job(),
        )
        self.assertEqual(err.status_code, 422)
        self.assertEqual(err.code, "unsupported")

    def test_maps_drm(self):
        from web.downloader import _friendly_download_error

        err = _friendly_download_error(
            RuntimeError("ERROR: This video is DRM protected"),
            self._job(),
        )
        self.assertEqual(err.status_code, 422)
        self.assertEqual(err.code, "drm")
        self.assertIn("DRM", str(err))

    def test_maps_unavailable_and_missing_format(self):
        from web.downloader import _friendly_download_error

        unavailable = _friendly_download_error(RuntimeError("ERROR: Video unavailable"), self._job())
        self.assertEqual(str(unavailable), "Video không khả dụng (private, đã xoá hoặc bị chặn).")
        missing = _friendly_download_error(
            RuntimeError("ERROR: Requested format is not available"),
            self._job("audio", "m4a"),
        )
        self.assertIn("âm thanh", str(missing))
        self.assertNotIn("YouTube", str(missing))

    def test_keeps_youtube_bot_check_copy(self):
        from web.downloader import _friendly_download_error

        err = _friendly_download_error(
            RuntimeError("Sign in to confirm you're not a bot"),
            self._job(),
        )
        self.assertEqual(err.status_code, 502)
        self.assertIn("YouTube đang yêu cầu xác minh", str(err))


class DownloadToFileOptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _run_with_fake_ytdlp(self, kind, quality, ext="mp4"):
        from web.downloader import DownloadJob, download_to_file

        captured = {}
        tmp_dir = Path(self.tmp.name)

        class FakeYDL:
            def __init__(self, opts):
                captured["opts"] = opts

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download=True):
                captured["url"] = url
                (tmp_dir / f"source.{ext}").write_bytes(b"media-bytes")
                return {"title": "Clip Test"}

        fake_module = types.SimpleNamespace(YoutubeDL=FakeYDL)
        job = DownloadJob(
            job_id="j1", session_id="s1", url="https://www.dailymotion.com/video/x8nd7z3",
            kind=kind, quality=quality, work_dir=self.tmp.name, title="Clip Test",
        )
        events = []
        with mock.patch.dict(sys.modules, {"yt_dlp": fake_module}):
            path, title = download_to_file(
                job, None,
                lambda pct, msg, phase: events.append(("progress", pct, phase)),
                lambda level, msg: events.append((level, msg)),
            )
        return captured, path, title, events

    def test_video_selector_has_muxed_fallback(self):
        captured, path, title, events = self._run_with_fake_ytdlp("video", "720")
        opts = captured["opts"]
        self.assertIn("/best[height<=720]", opts["format"])
        self.assertEqual(opts["merge_output_format"], "mp4")
        self.assertEqual(path.name, "source.mp4")
        self.assertEqual(title, "Clip Test")
        self.assertTrue(any("720p" in item[1] for item in events if len(item) == 2))

    def test_m4a_adds_extract_postprocessor_for_non_m4a_source(self):
        captured, _, _, _ = self._run_with_fake_ytdlp("audio", "m4a", ext="webm")
        opts = captured["opts"]
        self.assertTrue(opts["format"].endswith("/best"))
        self.assertEqual(opts["postprocessors"][-1]["key"], "FFmpegExtractAudio")
        self.assertEqual(opts["postprocessors"][-1]["preferredcodec"], "m4a")

    def test_mp3_audio_selector_has_muxed_fallback(self):
        captured, _, _, _ = self._run_with_fake_ytdlp("audio", "192", ext="mp3")
        opts = captured["opts"]
        self.assertTrue(opts["format"].endswith("/best"))
        self.assertEqual(opts["postprocessors"][-1]["preferredcodec"], "mp3")
        self.assertEqual(opts["postprocessors"][-1]["preferredquality"], "192")


class DownloadEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = get_server()
        cls.base = cls.server.base

    def setUp(self):
        self.session = requests.Session()
        self.session.get(f"{self.base}/api/session", timeout=5)
        self.manager = None

    def tearDown(self):
        if self.manager is not None:
            for job_id in list(self.manager._jobs):
                self.manager.release(job_id)

    def _manager(self):
        if self.manager is None:
            from web.downloader import get_download_manager

            self.manager = get_download_manager()
        return self.manager

    def _patch(self, name, value):
        patcher = mock.patch(f"web.downloader.{name}", value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _wait_job(self, job_id, states, timeout=8.0):
        last = None

        def done():
            nonlocal last
            response = self.session.get(f"{self.base}/api/download/{job_id}", timeout=5)
            if response.status_code == 404:
                return True
            last = response.json()
            return last.get("state") in states

        self.assertTrue(wait_for(done, timeout=timeout), f"job did not reach {states}: {last}")
        return last

    def test_bootstrap_exposes_download_capabilities(self):
        data = requests.get(f"{self.base}/api/bootstrap", timeout=5).json()
        self.assertIn("download", data)
        self.assertEqual(data["download"]["max_duration_seconds"], 3600)
        self.assertEqual(data["download"]["max_file_bytes"], 2 * 1024 * 1024 * 1024)
        self.assertIn("ffmpeg_available", data["download"])

    def test_info_endpoint_returns_probe_payload(self):
        payload = {
            "url": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "title": "Video Test",
            "video_options": [],
            "audio_options": [],
        }
        captured = {}

        def fake_probe(url, cookie_path=None):
            captured["url"] = url
            return payload

        self._patch("probe_video", fake_probe)
        response = self.session.post(
            f"{self.base}/api/download/info",
            json={"url": "https://youtu.be/jNQXAC9IVRw"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["title"], "Video Test")
        self.assertEqual(captured["url"], "https://www.youtube.com/watch?v=jNQXAC9IVRw")

    def test_info_endpoint_accepts_non_youtube_link(self):
        captured = {}

        def fake_probe(url, cookie_path=None):
            captured["url"] = url
            return {
                "url": url,
                "title": "Vimeo Clip",
                "platform": "Vimeo",
                "video_options": [],
                "audio_options": [],
            }

        self._patch("probe_video", fake_probe)
        response = self.session.post(
            f"{self.base}/api/download/info",
            json={"url": "https://vimeo.com/76979871"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["platform"], "Vimeo")
        self.assertEqual(captured["url"], "https://vimeo.com/76979871")

    def test_info_endpoint_rejects_private_host(self):
        response = self.session.post(
            f"{self.base}/api/download/info",
            json={"url": "http://127.0.0.1:8080/secret"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["error"]["message"],
            "Không hỗ trợ link trỏ tới địa chỉ mạng nội bộ.",
        )

    def test_info_endpoint_maps_upstream_error(self):
        from web.downloader import DownloadError

        def fake_probe(url, cookie_path=None):
            raise DownloadError("Không lấy được thông tin video từ YouTube.", 502, "upstream")

        self._patch("probe_video", fake_probe)
        response = self.session.post(
            f"{self.base}/api/download/info",
            json={"url": "https://youtu.be/jNQXAC9IVRw"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"]["code"], "upstream")

    def test_download_lifecycle_and_file_delivery(self):
        written = {}

        def fake_download(job, cookie_path, progress, log_event):
            job_dir = Path(job.work_dir)
            job_dir.mkdir(parents=True, exist_ok=True)
            progress(40, "Đang tải video 720p… 40%", "download")
            log_event("info", "Bắt đầu tải video 720p")
            time.sleep(0.05)
            path = job_dir / "source.mp4"
            path.write_bytes(b"fake-video-bytes")
            written["path"] = path
            return path, "Video Test"

        self._patch("download_to_file", fake_download)
        response = self.session.post(
            f"{self.base}/api/download",
            json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "video", "quality": "720"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job_id"]

        final = self._wait_job(job_id, {"done", "failed", "cancelled"})
        self.assertEqual(final["state"], "done")
        self.assertEqual(final["filename"], "Video Test [720p].mp4")
        self.assertEqual(final["size_bytes"], len(b"fake-video-bytes"))
        self.assertTrue(written["path"].exists())

        file_response = self.session.get(f"{self.base}/api/download/{job_id}/file", timeout=5)
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.content, b"fake-video-bytes")
        self.assertIn("attachment", file_response.headers.get("content-disposition", ""))
        self.assertIn("Video Test", file_response.headers.get("content-disposition", ""))

        again = self.session.get(f"{self.base}/api/download/{job_id}/file", timeout=5)
        self.assertEqual(again.status_code, 404)
        status = self.session.get(f"{self.base}/api/download/{job_id}", timeout=5)
        self.assertEqual(status.status_code, 404)

    def test_generic_platform_download_lifecycle(self):
        def fake_download(job, cookie_path, progress, log_event):
            path = Path(job.work_dir) / "source.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"generic-video")
            return path, "Clip DM"

        self._patch("download_to_file", fake_download)
        response = self.session.post(
            f"{self.base}/api/download",
            json={
                "url": "https://www.dailymotion.com/video/x8nd7z3",
                "kind": "video",
                "quality": "720",
            },
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job_id"]
        final = self._wait_job(job_id, {"done", "failed", "cancelled"})
        self.assertEqual(final["state"], "done")
        self.assertEqual(final["url"], "https://www.dailymotion.com/video/x8nd7z3")
        self.assertEqual(final["filename"], "Clip DM [720p].mp4")
        fetched = self.session.get(f"{self.base}/api/download/{job_id}/file", timeout=5)
        self.assertEqual(fetched.content, b"generic-video")

    def test_second_download_in_same_session_is_busy(self):
        entered = threading.Event()
        release = threading.Event()

        def fake_download(job, cookie_path, progress, log_event):
            entered.set()
            release.wait(timeout=10)
            path = Path(job.work_dir) / "source.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"bytes")
            return path, "Video Test"

        self._patch("download_to_file", fake_download)
        first = self.session.post(
            f"{self.base}/api/download",
            json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "video", "quality": "720"},
            timeout=5,
        )
        self.assertEqual(first.status_code, 200)
        job_id = first.json()["job_id"]
        self.assertTrue(entered.wait(timeout=5))
        try:
            snapshot = self.session.get(f"{self.base}/api/session", timeout=5).json()
            self.assertEqual(snapshot["download"]["job_id"], job_id)

            second = self.session.post(
                f"{self.base}/api/download",
                json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "audio", "quality": "192"},
                timeout=5,
            )
            self.assertEqual(second.status_code, 409)
            self.assertEqual(second.json()["error"]["code"], "busy")
        finally:
            release.set()
            self._wait_job(job_id, {"done", "failed", "cancelled"})
            self.session.get(f"{self.base}/api/download/{job_id}/file", timeout=5)

    def test_cancel_download(self):
        from web.downloader import DownloadCancelled

        started = threading.Event()

        def fake_download(job, cookie_path, progress, log_event):
            started.set()
            while not job.cancel_event.is_set():
                time.sleep(0.02)
            raise DownloadCancelled("Đã hủy tải.")

        self._patch("download_to_file", fake_download)
        response = self.session.post(
            f"{self.base}/api/download",
            json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "audio", "quality": "192"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job_id"]
        self.assertTrue(started.wait(timeout=5))

        cancel = self.session.post(f"{self.base}/api/download/{job_id}/cancel", timeout=5)
        self.assertEqual(cancel.status_code, 200)
        final = self._wait_job(job_id, {"cancelled", "failed", "done"})
        self.assertEqual(final["state"], "cancelled")
        self.assertEqual(final["message"], "Đã hủy tải.")
        file_response = self.session.get(f"{self.base}/api/download/{job_id}/file", timeout=5)
        self.assertEqual(file_response.status_code, 404)

    def test_rejects_invalid_kind_and_quality(self):
        bad_kind = self.session.post(
            f"{self.base}/api/download",
            json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "gif", "quality": "720"},
            timeout=5,
        )
        self.assertEqual(bad_kind.status_code, 422)
        self.assertEqual(bad_kind.json()["error"]["message"], "Loại tải không hợp lệ.")

        bad_quality = self.session.post(
            f"{self.base}/api/download",
            json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "audio", "quality": "999"},
            timeout=5,
        )
        self.assertEqual(bad_quality.status_code, 422)
        self.assertEqual(
            bad_quality.json()["error"]["message"], "Chất lượng âm thanh không hợp lệ."
        )

    def test_download_over_size_limit_fails(self):
        def fake_download(job, cookie_path, progress, log_event):
            path = Path(job.work_dir) / "source.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"0123456789")
            return path, "Video Test"

        self._patch("download_to_file", fake_download)
        patcher = mock.patch("web.downloader.MAX_FILE_BYTES", 8)
        patcher.start()
        self.addCleanup(patcher.stop)

        response = self.session.post(
            f"{self.base}/api/download",
            json={"url": "https://youtu.be/jNQXAC9IVRw", "kind": "video", "quality": "720"},
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job_id"]
        final = self._wait_job(job_id, {"done", "failed", "cancelled"})
        self.assertEqual(final["state"], "failed")
        self.assertEqual(
            final["message"], "File vượt giới hạn 2 GB. Chọn chất lượng thấp hơn."
        )
        self.assertFalse((Path(self._manager()._jobs[job_id].work_dir) / "source.mp4").exists())


if __name__ == "__main__":
    unittest.main()
