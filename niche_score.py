"""
analysis/niche_score.py
Computes a composite Niche Score (0–100) for a ChannelInfo.

Formula:
  Spike Ratio  (0–30 pts): normalized to max 3.0
  View/Sub     (0–20 pts): high ratio = good
  Avg View     (0–20 pts): Top-10 avg views
  Age          (0–15 pts): younger = better opportunity
  Activity      (0–15 pts): more recent upload = better
"""
from __future__ import annotations

from models import ChannelInfo
from analysis.metrics import days_since_last_upload


def compute_niche_score(info: ChannelInfo) -> int:
    """Return integer Niche Score 0‒100."""
    score = 0.0

    # 1. Spike Ratio (0–30): spike >= 3.0 = perfect
    spike = info.spike_ratio or 0.0
    spike_pts = min(spike / 3.0, 1.0) * 30
    score += spike_pts

    # 2. View/Sub ratio (0–20): >= 1.0 = perfect (viral territory)
    vps = info.view_per_sub or 0.0
    vps_pts = min(vps / 1.0, 1.0) * 20
    score += vps_pts

    # 3. Avg View Long (0–20): >= 1M = perfect
    avg_v = info.avg_view_long or 0.0
    avg_pts = min(avg_v / 1_000_000, 1.0) * 20
    score += avg_pts

    # 4. Channel Age (0–15): < 365 days = perfect, > 5 years = 0
    age_days = info.channel_age_days or 9999
    if age_days <= 365:
        age_pts = 15
    elif age_days <= 730:
        age_pts = 10
    elif age_days <= 1825:
        age_pts = 5
    else:
        age_pts = 0
    score += age_pts

    # 5. Activity / Last Upload (0–15): < 7 days = perfect, > 60 days = 0
    last_date = info.last_video_date or ""
    days_ago = days_since_last_upload(last_date)
    if days_ago <= 7:
        act_pts = 15
    elif days_ago <= 14:
        act_pts = 12
    elif days_ago <= 30:
        act_pts = 8
    elif days_ago <= 60:
        act_pts = 3
    else:
        act_pts = 0
    score += act_pts

    return min(int(round(score)), 100)


def score_label(score: int) -> tuple[str, str]:
    """Return (emoji_label, hex_color) for a score."""
    if score >= 80:
        return "🔥 Xuất sắc", "#4CAF50"
    if score >= 60:
        return "🟢 Tiềm năng", "#8BC34A"
    if score >= 40:
        return "🟡 Trung bình", "#FFC107"
    if score >= 20:
        return "🟠 Yếu", "#FF9800"
    return "🔴 Thấp", "#F44336"
