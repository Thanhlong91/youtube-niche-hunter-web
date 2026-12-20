"""
models.py - Data models for video and channel information.
"""
from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime


@dataclass
class VideoInfo:
    """Lightweight data for a single video (returned by scrapers)."""
    video_id: str
    title: str
    channel_id: str
    channel_name: str
    view_count: int = 0
    upload_date: Optional[str] = None        # "YYYYMMDD" string from yt-dlp
    duration_seconds: int = 0
    thumbnail_url: str = ""

    @property
    def youtube_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


@dataclass
class ChannelInfo:
    """Full channel profile after deep analysis."""
    channel_id: str
    channel_name: str = ""
    channel_url: str = ""

    # Subscriber / size
    subscriber_count: int = 0
    total_videos: int = 0

    # View metrics
    total_view: int = 0                  # Sum of views across ALL fetched videos
    avg_view_recent10: float = 0.0       # Average views of last 10 videos mixed
    avg_view_long: float = 0.0           # Average views of last 10 LONG videos
    
    # Age / activity
    first_video_date: Optional[str] = None   # "YYYYMMDD"
    last_video_date: Optional[str] = None    # "YYYYMMDD"

    # Content characteristics
    avg_video_length_min: float = 0.0    # Average video length in minutes
    has_shorts: bool = False

    # Computed
    spike_ratio: float = 0.0
    view_per_sub: float = 0.0
    channel_age_days: int = 0
    is_active: bool = True

    # Raw status
    scan_status: str = "pending"         # "pending" | "scanning" | "done" | "error"
    error_message: str = ""
    trigger_video_title: str = ""        # The video title that surfaced this channel
    trigger_video_id: str = ""           # Added for Thumbnail preview
    trigger_video_thumb: str = ""        # Direct URL to the video thumbnail
    recent_views: list[int] = field(default_factory=list) # For drawing Line GraphsMIXED
    recent_views_long: list[int] = field(default_factory=list) # Raw list for long videos
    recent_views_shorts: list[int] = field(default_factory=list) # Raw list for shorts

    @property
    def last_upload_display(self) -> str:
        if self.last_video_date and len(self.last_video_date) == 8:
            try:
                d = datetime.strptime(self.last_video_date, "%Y%m%d")
                return d.strftime("%Y-%m-%d")
            except ValueError:
                pass
        return self.last_video_date or "N/A"

    @property
    def first_upload_display(self) -> str:
        if self.first_video_date and len(self.first_video_date) == 8:
            try:
                d = datetime.strptime(self.first_video_date, "%Y%m%d")
                return d.strftime("%Y-%m-%d")
            except ValueError:
                pass
        return self.first_video_date or "N/A"

    def to_dict(self) -> dict:
        """Serialise to a flat dict for Pandas / export."""
        return {
            "Channel ID": self.channel_id,
            "Channel": self.channel_name,
            "Channel URL": self.channel_url or f"https://www.youtube.com/channel/{self.channel_id}",
            "Subscribers": self.subscriber_count,
            "Age (days)": self.channel_age_days,
            "Total Videos": self.total_videos,
            "Total View": self.total_view,
            "Avg View (Top 10)": round(self.avg_view_recent10),
            "Avg View (Long)": round(self.avg_view_long),
            "Spike Ratio": round(self.spike_ratio, 2),
            "Has Shorts": "Yes" if self.has_shorts else "No",
            "Is Active": bool(self.is_active),
            "Last Upload": self.last_upload_display,
            "Avg Length (min)": round(self.avg_video_length_min, 1),
            "View/Sub": round(self.view_per_sub, 2),
            "Video Title": self.trigger_video_title,
        }
