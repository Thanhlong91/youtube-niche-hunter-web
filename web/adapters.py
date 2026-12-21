"""Plain Python adapters around the reusable YouTube analysis code."""

from __future__ import annotations

import io
import json
import re
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Mapping

from thefuzz import fuzz

from analysis.deep_analyzer import DeepAnalyzer
from analysis.keyword_extractor import analyze_keywords_ai, analyze_keywords_fallback
from api.ytlarge_scraper import MonetizationChecker
from models import ChannelInfo
from scrapers.keyword_scraper import KeywordScraper
from scrapers.outlier_scraper import OutlierScraper
from utils.transcript_exporter import YouTubeTranscriptExporter
from web.jobs import CancellationToken, JobCancelled
from web.logging import log
from web.saturation_cache import load_cached, save_cache

Progress = Callable[[int, str], None]


def _check(token: CancellationToken) -> None:
    token.raise_if_cancelled()


def fetch_channel_profile(channel_id: str, cookie_path: str | None = None) -> ChannelInfo | None:
    """Fetch minimal channel metadata from the /about page for an arbitrary ID.

    Used by the watchlist "add by ID/URL" flow: one cheap request instead of a
    full deep scan. Returns None when the channel cannot be resolved.
    """
    analyzer = DeepAnalyzer(cookie_path=cookie_path or "")
    about = analyzer.fetch_about_metadata(channel_id)
    if not about:
        return None
    return ChannelInfo(
        channel_id=channel_id,
        channel_name=str(about.get("channel_name") or channel_id),
        channel_url=f"https://www.youtube.com/channel/{channel_id}",
        subscriber_count=int(about.get("subscriber_count") or 0),
        total_videos=int(about.get("video_count") or 0),
        total_view=int(about.get("total_view") or 0),
        first_video_date=about.get("joined_date"),
        scan_status="done",
    )


def run_keyword_search(
    token: CancellationToken,
    progress: Progress,
    keyword: str,
    params: Mapping[str, Any],
    scraper: KeywordScraper | None = None,
) -> dict[str, Any]:
    """Fetch one batch and return the scraper for a later Load More call."""
    _check(token)
    active_scraper = scraper or KeywordScraper()
    if scraper is None:
        active_scraper.setup(
            keyword=keyword,
            sort_by=params.get("sort_by", KeywordScraper.SORT_RELEVANCE),
            upload_date=params.get("upload_date"),
            duration=params.get("duration"),
            features=params.get("features", []),
            gl=params.get("gl", "VN"),
            hl=params.get("hl", "vi"),
        )
    progress(20, f"Đang tìm kiếm: {keyword}")
    videos = active_scraper.fetch_batch()
    _check(token)
    progress(100, f"Đã nhận {len(videos)} video")
    return {
        "keyword": keyword,
        "videos": videos,
        "scraper": active_scraper,
        "has_more": active_scraper.has_more,
    }


def run_deep_scan(
    token: CancellationToken,
    progress: Progress,
    channels: list[tuple[str, str]],
    max_workers: int = 2,
    cookie_path: str | None = None,
) -> dict[str, Any]:
    """Analyze channels concurrently and return every completed ChannelInfo."""
    if not channels:
        return {"channels": [], "completed": 0, "total": 0}
    analyzer = DeepAnalyzer(cookie_path=cookie_path)
    results: list[ChannelInfo] = []
    total = len(channels)
    done = 0

    def one(channel: tuple[str, str]) -> ChannelInfo:
        _check(token)
        cid, name = channel
        return analyzer.analyze_channel(cid, name)

    with ThreadPoolExecutor(max_workers=max(1, min(int(max_workers), 4))) as executor:
        futures = {executor.submit(one, channel): channel for channel in channels}
        for future in as_completed(futures):
            _check(token)
            result = future.result()
            results.append(result)
            done += 1
            progress(int(done * 100 / total), f"Deep Scan: {done}/{total}")
    return {"channels": results, "completed": done, "total": total}


def _channel_id_from_target(target: str) -> str:
    value = (target or "").strip()
    if not value:
        raise ValueError("Vui lòng nhập Channel ID hoặc URL YouTube.")
    if value.startswith("UC") and "/" not in value:
        return value
    match = re.search(r"(?:channel/)(UC[\w-]+)", value)
    if match:
        return match.group(1)
    return value


def run_saturation(
    token: CancellationToken,
    progress: Progress,
    target: str,
    video_count: int = 5,
    similarity_threshold: int = 50,
) -> dict[str, Any]:
    """Run the desktop saturation algorithm without the Qt worker."""
    from urllib.request import Request, urlopen
    import subprocess
    import sys

    video_count = max(1, min(20, int(video_count)))
    similarity_threshold = max(30, min(95, int(similarity_threshold)))
    clean_id = _channel_id_from_target(target)
    cached = load_cached(clean_id, video_count, similarity_threshold)
    if cached:
        progress(100, "Đã lấy kết quả từ cache 24 giờ.")
        return cached

    url = target.rstrip("/") if target.startswith("http") else f"https://www.youtube.com/channel/{clean_id}/videos"
    if "watch?v=" not in url and not url.endswith(("/videos", "/shorts", "/streams")):
        url += "/videos"
    progress(10, "Đang lấy video mới nhất của kênh…")
    cmd = [sys.executable, "-m", "yt_dlp", "--dump-json", "--flat-playlist", "--no-warnings", "--playlist-end", str(video_count), url]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    original_videos = []
    for line in proc.stdout.strip().splitlines():
        try:
            data = json.loads(line)
            if data.get("title"):
                original_videos.append({
                    "title": data["title"], "id": data.get("id", ""),
                    "views": data.get("view_count") or 0,
                    "url": data.get("webpage_url") or data.get("url", ""),
                })
        except (ValueError, TypeError):
            continue
    if not original_videos:
        raise RuntimeError("Không tìm thấy video nào để phân tích.")

    def competitors(item: dict[str, Any]) -> dict[str, Any]:
        _check(token)
        found = []
        for video in __import__("scrapers.youtube_search", fromlist=["search_videos"]).search_videos(
            query=item["title"], max_results=20, sleep=0
        ):
            _check(token)
            ratio = fuzz.partial_ratio(item["title"].lower(), (video.title or "").lower())
            if ratio >= similarity_threshold and video.channel_id and video.channel_id != clean_id:
                found.append({
                    "title": video.title, "channel_name": video.channel_name,
                    "channel_id": video.channel_id, "video_id": video.video_id,
                    "upload_date": video.upload_date, "views": video.view_count,
                    "similarity": ratio,
                })
        return {"original_title": item["title"], "original_views": item["views"], "original_url": item["url"], "competitors": sorted(found, key=lambda row: row["similarity"], reverse=True)}

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(5, len(original_videos))) as executor:
        futures = [executor.submit(competitors, item) for item in original_videos]
        for index, future in enumerate(as_completed(futures), start=1):
            results.append(future.result())
            progress(20 + int(index * 70 / len(futures)), f"Đang tìm đối thủ: {index}/{len(futures)}")
    total_competitors = sum(len(item["competitors"]) for item in results)
    low_views = sum(1 for item in results for comp in item["competitors"] if comp["views"] < 1000)
    saturation_index = round(low_views / total_competitors, 2) if total_competitors else 0.0
    if total_competitors <= 3:
        category, description = "BLUE_OCEAN", "Đại dương xanh — rất ít đối thủ tương tự."
    elif saturation_index > 0.7:
        category, description = "SATURATED", f"Bão hòa cao — {low_views}/{total_competitors} đối thủ dưới 1K view."
    elif saturation_index <= 0.3:
        category, description = "HIGH_DEMAND", "Nhu cầu cao — đối thủ vẫn có view tốt."
    else:
        category, description = "NORMAL", "Thị trường cạnh tranh ở mức trung bình."
    report = {"channel_id": clean_id, "channel_url": url, "videos": results, "total_competitors": total_competitors, "saturation_index": saturation_index, "category": category, "description": description, "similarity_threshold": similarity_threshold}
    save_cache(clean_id, video_count, report, similarity_threshold)
    progress(100, "Hoàn tất Saturation.")
    return report


def _extract_id(value: str) -> str:
    value = (value or "").strip()
    for marker in ("/channel/", "/@", "/c/", "/user/"):
        if marker in value:
            return value.split(marker, 1)[1].split("/", 1)[0].split("?", 1)[0]
    return value.rstrip("/").split("/")[-1].split("?", 1)[0]


def run_monetization(token: CancellationToken, progress: Progress, target: str) -> dict[str, Any]:
    _check(token)
    channel_id = _extract_id(target)
    if not channel_id:
        raise ValueError("Vui lòng nhập Channel ID hoặc URL kênh.")
    progress(20, "Đang lấy dữ liệu YTLarge…")
    result = MonetizationChecker.get_channel_info(channel_id)
    progress(100, "Hoàn tất kiểm tra kiếm tiền.")
    return result


def run_xray(token: CancellationToken, progress: Progress, target: str, video_count: int, api_key: str = "") -> dict[str, Any]:
    import subprocess
    import sys
    video_count = max(50, min(200, int(video_count)))
    url = target if target.startswith("http") else f"https://www.youtube.com/channel/{target}"
    progress(10, "Đang lấy danh sách video…")
    cmd = [sys.executable, "-m", "yt_dlp", "--flat-playlist", "--dump-single-json", "--playlist-end", str(video_count), "--no-warnings", "--quiet", f"{url.rstrip('/')}/videos"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "yt-dlp thất bại.")
    videos = json.loads(result.stdout).get("entries", [])
    _check(token)
    local_stats = analyze_keywords_fallback(videos)
    ai_data = {"niche": "Không xác định", "niche_potential": "", "keywords": [], "deep_report": ""}
    if api_key.strip():
        from urllib.request import Request, urlopen
        prompt = json.dumps({"videos": videos[:60], "local_stats": local_stats[:30]}, ensure_ascii=False)
        req = Request("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent", data=json.dumps({"contents": [{"parts": [{"text": "Phân tích kênh YouTube và trả JSON gồm niche, niche_potential, keywords, deep_report. Dữ liệu:\n" + prompt}]}]}).encode(), headers={"Content-Type": "application/json", "X-Goog-Api-Key": api_key})
        with urlopen(req, timeout=300) as response:
            payload = json.loads(response.read().decode())
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
        match = re.search(r"\{.*\}", re.sub(r"```json\n?|```", "", text), re.DOTALL)
        if match:
            ai_data = json.loads(match.group(0))
    stats = analyze_keywords_ai(videos, ai_data.get("keywords", [])) or local_stats
    progress(100, "Hoàn tất X-Ray.")
    return {"target": url, "videos": videos, "keyword_stats": stats, "ai": ai_data}


def run_transcript(token: CancellationToken, progress: Progress, options: Mapping[str, Any], cookie_path: str | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="youtube-transcript-") as temp_dir:
        exporter = YouTubeTranscriptExporter(cookie_path=cookie_path)
        progress(10, "Đang tải transcript…")
        files = exporter.export_from_video(
            options["url"], temp_dir, top_n=int(options.get("top_n", 10)),
            single_video=bool(options.get("single_video", False)), mode=options.get("mode", "popular"),
            content_filter=options.get("content_filter", "all"), target_lang=options.get("target_lang", "orig"),
            cancel_cb=lambda: token.is_cancelled,
            progress_cb=lambda value: progress(value, "Đang xuất transcript…"),
        )
        _check(token)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for item in files:
                path = Path(item["output_path"])
                if path.exists():
                    bundle.writestr(path.name, path.read_bytes())
        progress(100, f"Đã đóng gói {len(files)} transcript.")
        public_files = [{key: value for key, value in item.items() if key != "output_path"} for item in files]
        return {"files": public_files, "zip_bytes": archive.getvalue(), "filename": "youtube_transcripts.zip"}


def run_outlier(token: CancellationToken, progress: Progress, seed_channels: list[str], ratio: float = 3, max_subscribers: int = 500_000, language: str = "all", cookie_path: str | None = None) -> dict[str, Any]:
    if not seed_channels:
        raise ValueError("Vui lòng nhập ít nhất một seed channel.")
    import scrapers.outlier_scraper as module
    module.MIN_OUTLIER_RATIO = max(2.0, min(20.0, float(ratio)))
    module.MAX_SUB_FOR_OUTLIER = int(max_subscribers)
    scraper = OutlierScraper(cookie_path=cookie_path)
    results = []
    for index, channel in enumerate(seed_channels, start=1):
        _check(token)
        results.extend(scraper.scan_seed_channel(channel.strip(), lang_filter=language or "all"))
        progress(int(index * 100 / len(seed_channels)), f"Đang phân tích kênh {index}/{len(seed_channels)}")
    results.sort(key=lambda item: item.outlier_ratio, reverse=True)
    from db.outlier_store import save_outlier_scan
    save_outlier_scan("seed_channel", "\n".join(seed_channels), results, float(ratio), int(max_subscribers))
    return {"results": results, "count": len(results)}
