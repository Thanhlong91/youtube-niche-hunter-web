// 🎬 Tải Video & MP3 tab: paste a video link from any site yt-dlp handles
// (YouTube, TikTok, Facebook, Instagram, X, Vimeo, Dailymotion…), pick a video
// quality or MP3/M4A audio, watch ffmpeg-backed progress, receive the file.
// No dynamic HTML: every label goes through textContent / createTextNode.

import { el, formatCount } from "../util.js";

const ACTIVE_STATES = new Set(["queued", "running", "cancelling"]);
const MB = 1024 * 1024;
const GB = 1024 * 1024 * 1024;

const AUDIO_META = {
  "128": { name: "MP3 128 kbps", desc: "nhẹ nhất, dễ chia sẻ" },
  "192": { name: "MP3 192 kbps", desc: "cân bằng chất lượng / dung lượng", tag: { text: "Phổ biến", blue: true } },
  "320": { name: "MP3 320 kbps", desc: "chất lượng cao nhất", tag: { text: "Nét" } },
  m4a: { name: "M4A (AAC)", desc: "âm thanh gốc nếu có, không thì chuyển sang M4A" },
};
const AUDIO_ORDER = ["128", "192", "320", "m4a"];

function videoMeta(height) {
  switch (Number(height)) {
    case 360: return { name: "360p", desc: "MP4 · nhẹ, tải nhanh" };
    case 480: return { name: "480p", desc: "MP4 · tiết kiệm dữ liệu" };
    case 720: return { name: "720p HD", desc: "MP4 · H.264 + AAC", tag: { text: "Phổ biến", blue: true } };
    case 1080: return { name: "1080p Full HD", desc: "MP4 · H.264 + AAC", tag: { text: "Nét" } };
    case 1440: return { name: "1440p (2K)", desc: "MP4 · ghép bằng ffmpeg" };
    case 2160: return { name: "2160p (4K)", desc: "MP4 · rất lớn", tag: { text: "File lớn" } };
    default: return { name: `${height}p`, desc: "Video · tải thẳng hoặc ghép bằng ffmpeg" };
  }
}

function formatDuration(totalSeconds) {
  let sec = Math.max(0, Math.round(Number(totalSeconds) || 0));
  const h = Math.floor(sec / 3600);
  sec -= h * 3600;
  const m = Math.floor(sec / 60);
  sec -= m * 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  return `${m}:${String(sec).padStart(2, "0")}`;
}

function formatDateVi(raw) {
  const s = String(raw || "");
  if (/^\d{8}$/.test(s)) return `${s.slice(6, 8)}/${s.slice(4, 6)}/${s.slice(0, 4)}`;
  return s || "—";
}

function formatSizeShort(bytes, kind) {
  const n = Number(bytes) || 0;
  if (n <= 0) return "? MB";
  if (n >= GB) return `${(n / GB).toFixed(2)} GB`;
  const mb = n / MB;
  if (kind === "audio") return `${mb >= 100 ? mb.toFixed(0) : mb.toFixed(1)} MB`;
  if (mb >= 100) return `${Math.round(mb)} MB`;
  if (mb >= 10) return `${Math.round(mb)} MB`;
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${mb.toFixed(2)} MB`;
}

function formatTotalSize(bytes, kind) {
  const n = Number(bytes) || 0;
  if (n <= 0) return "—";
  if (n >= GB) return `${(n / GB).toFixed(2)} GB`;
  const mb = n / MB;
  if (kind === "audio" || mb < 10) return `${mb.toFixed(1)} MB`;
  return `${Math.round(mb)} MB`;
}

function formatSpeed(bytesPerSec) {
  if (bytesPerSec >= MB) return `${(bytesPerSec / MB).toFixed(1)} MB/s`;
  if (bytesPerSec >= 1024) return `${Math.round(bytesPerSec / 1024)} KB/s`;
  return `${Math.max(1, Math.round(bytesPerSec))} B/s`;
}

function predictedFilename(title, kind, quality) {
  const base = String(title || "Video").replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim() || "Video";
  if (kind === "video") return `${base} [${quality}p].mp4`;
  if (String(quality) === "m4a") return `${base} [M4A].m4a`;
  return `${base} [MP3 ${quality}kbps].mp3`;
}

function guideCard(title, items) {
  const card = el("div", "guide-card");
  card.appendChild(el("h3", null, title));
  const list = el("ul");
  for (const parts of items) {
    const li = document.createElement("li");
    for (const [text, bold] of parts) {
      if (bold) li.appendChild(el("b", null, text));
      else li.appendChild(document.createTextNode(text));
    }
    list.appendChild(li);
  }
  card.appendChild(list);
  return card;
}

export default {
  render(root, ctx) {
    const wrapper = el("div", "dl-view");
    root.appendChild(wrapper);

    const bootstrap = ctx.state.bootstrap || {};
    const dlInfo = bootstrap.download || {};
    const ffmpegOk = Boolean(dlInfo.ffmpeg_available);

    // ── heading ──
    const heading = el("h2", "view-title");
    heading.appendChild(document.createTextNode("🎬 Tải Video & MP3 "));
    heading.appendChild(el("span", "sub", "Chọn chất lượng video hoặc chỉ tải âm thanh — YouTube, TikTok, Facebook, Instagram, X, Vimeo, Dailymotion…"));
    wrapper.appendChild(heading);

    // ── link panel ──
    const linkPanel = el("div", "panel");
    const linkRow = el("div", "link-row");
    const urlInput = el("input");
    urlInput.type = "text";
    urlInput.placeholder = "Dán link video: YouTube, TikTok, Facebook, Instagram, X, Vimeo, Dailymotion…";
    urlInput.autocomplete = "off";
    urlInput.spellcheck = false;
    const fetchBtn = el("button", "btn primary", "🔍 Lấy thông tin");
    fetchBtn.type = "button";
    linkRow.appendChild(urlInput);
    linkRow.appendChild(fetchBtn);
    linkPanel.appendChild(linkRow);

    const hintRow = el("div", "hint-row");
    const ffmpegBadge = el(
      "span",
      `badge ${ffmpegOk ? "good" : "warn"}`,
      ffmpegOk ? "✓ ffmpeg sẵn sàng" : "⚠ Thiếu ffmpeg",
    );
    for (const [cls, text] of [
      [null, "YouTube · TikTok · Facebook · Instagram · X · Vimeo · 1800+ trang"],
      [null, "1 file mỗi lúc"],
      [null, "Tối đa 60 phút / 2 GB"],
      [null, "File tự xoá sau khi gửi"],
    ]) {
      hintRow.appendChild(el("span", cls ? `badge ${cls}` : "badge", text));
    }
    hintRow.prepend(ffmpegBadge);
    linkPanel.appendChild(hintRow);
    wrapper.appendChild(linkPanel);

    // ── empty / guide state ──
    const guidePanel = el("div");
    const guideBox = el("div", "panel");
    const guideGrid = el("div", "guide-grid");
    guideGrid.appendChild(guideCard("🎞 Tải video nhiều chất lượng", [
      [["360p · 480p · 720p", true], [" — nhẹ, tải nhanh"]],
      [["1080p Full HD", true], [" — nét cho học tập, lưu trữ"]],
      [["1440p (2K) · 2160p (4K)", true], [" — chất lượng gốc, file lớn"]],
      [["Tự ghép hình + tiếng thành "], ["MP4", true], [" bằng ffmpeg; trang chỉ có 1 luồng thì tải thẳng"]],
    ]));
    guideGrid.appendChild(guideCard("🎵 Hoặc chỉ tải âm thanh — MP3 / M4A", [
      [["MP3 128 kbps", true], [" — nhẹ nhất, dễ chia sẻ"]],
      [["MP3 192 kbps", true], [" — cân bằng chất lượng / dung lượng"]],
      [["MP3 320 kbps", true], [" — chất lượng cao nhất"]],
      [["M4A (AAC)", true], [" — giữ âm thanh gốc nếu có, không thì chuyển sang M4A"]],
    ]));
    guideGrid.appendChild(guideCard("🛡 Lưu ý khi dùng", [
      [["Chỉ tải video bạn sở hữu, video "], ["Creative Commons", true], [" hoặc được phép tải."]],
      [["Video private, có phí, giới hạn tuổi hoặc cần đăng nhập sẽ báo lỗi rõ ràng — có thể upload cookie để tải."]],
      [["Server dùng IP datacenter — một số nền tảng (nhất là YouTube) thỉnh thoảng bắt xác minh, thử lại sau ít phút."]],
    ]));
    guideBox.appendChild(guideGrid);
    guidePanel.appendChild(guideBox);
    const notePanel = el("div", "note-panel");
    notePanel.appendChild(el("span", null, "ℹ️"));
    const noteText = el("span");
    noteText.appendChild(el("b", null, "Cách dùng:"));
    noteText.appendChild(document.createTextNode(
      " dán link video (YouTube, TikTok, Facebook, Instagram, X, Vimeo, Dailymotion…) vào ô trên rồi bấm Lấy thông tin. App sẽ hiện tiêu đề, kênh, thời lượng và các mức chất lượng khả dụng kèm dung lượng dự kiến để bạn chọn.",
    ));
    notePanel.appendChild(noteText);
    guidePanel.appendChild(notePanel);
    wrapper.appendChild(guidePanel);

    // ── info card ──
    const infoPanel = el("div", "panel hidden");
    const infoCard = el("div", "info-card");
    const thumbWrap = el("div", "thumb-wrap");
    const infoBody = el("div", "info-body");
    const infoTitleRow = el("div", "info-title-row");
    const infoTitle = el("h3", "info-title", "");
    const changeLinkBtn = el("button", "btn small", "Đổi link");
    changeLinkBtn.type = "button";
    const infoActions = el("div", "info-actions");
    infoActions.appendChild(changeLinkBtn);
    infoTitleRow.appendChild(infoTitle);
    infoTitleRow.appendChild(infoActions);

    const infoChannels = el("div", "info-channels");
    const infoAvatar = el("span", "info-avatar", "?");
    const infoChannel = el("b", null, "");
    const infoDot = el("span", null, "·");
    const infoSubs = el("span", null, "");
    infoChannels.appendChild(infoAvatar);
    infoChannels.appendChild(infoChannel);
    infoChannels.appendChild(infoDot);
    infoChannels.appendChild(infoSubs);

    const infoMeta = el("div", "info-meta");
    const platformBadge = el("span", "badge blue", "");
    const viewsBadge = el("span", "badge", "👁 — views");
    const dateBadge = el("span", "badge", "📅 —");
    const durBadge = el("span", "badge", "⏱ 0:00");
    const aspectBadge = el("span", "badge blue", "16:9");
    const audioBadge = el("span", "badge good", "✓ Có sẵn âm thanh gốc");
    const infoFootnote = el("div", "muted");
    infoFootnote.style.fontSize = "11.5px";
    infoFootnote.style.marginTop = "auto";
    infoFootnote.textContent = "Dung lượng dưới đây là ước tính theo bitrate thực tế của video; file tải về có thể nhỏ/lớn hơn chút ít.";

    infoBody.appendChild(infoTitleRow);
    infoBody.appendChild(infoChannels);
    infoBody.appendChild(infoMeta);
    infoBody.appendChild(infoFootnote);
    infoCard.appendChild(thumbWrap);
    infoCard.appendChild(infoBody);
    infoPanel.appendChild(infoCard);
    wrapper.appendChild(infoPanel);

    // ── options grid ──
    const optGrid = el("div", "opt-grid hidden");

    const videoPanel = el("div", "opt-panel");
    const videoHead = el("div", "opt-head");
    videoHead.appendChild(el("h3", null, "🎞 Video (MP4)"));
    const videoHeadBadge = el("span", `badge ${ffmpegOk ? "good" : "warn"}`, ffmpegOk ? "ffmpeg ✓" : "thiếu ffmpeg");
    videoHead.appendChild(videoHeadBadge);
    const videoList = el("div", "opt-list");
    const videoBtn = el("button", "btn primary", "⬇ Tải video");
    videoBtn.type = "button";
    const videoNote = el(
      "p",
      "opt-note",
      "Video có luồng hình + tiếng tách rời (như YouTube 1080p) được ghép bằng ffmpeg trên server; trang chỉ có 1 luồng sẵn hình + tiếng sẽ được tải thẳng. Không chọn được mức không có sẵn trong video — app sẽ tự ẩn.",
    );
    videoPanel.appendChild(videoHead);
    videoPanel.appendChild(videoList);
    videoPanel.appendChild(videoBtn);
    videoPanel.appendChild(videoNote);

    const audioPanel = el("div", "opt-panel");
    const audioHead = el("div", "opt-head");
    audioHead.appendChild(el("h3", null, "🎵 Chỉ âm thanh / MP3"));
    const audioHeadBadge = el("span", `badge ${ffmpegOk ? "good" : "warn"}`, ffmpegOk ? "ffmpeg ✓" : "thiếu ffmpeg");
    audioHead.appendChild(audioHeadBadge);
    const audioList = el("div", "opt-list");
    const audioBtn = el("button", "btn primary", "🎵 Tải âm thanh");
    audioBtn.type = "button";
    const audioNote = el(
      "p",
      "opt-note",
      "MP3 được chuyển từ âm thanh gốc bằng ffmpeg (libmp3lame). M4A giữ nguyên nếu nguồn đã là M4A, còn lại được tách / chuyển sang M4A (AAC).",
    );
    audioPanel.appendChild(audioHead);
    audioPanel.appendChild(audioList);
    audioPanel.appendChild(audioBtn);
    audioPanel.appendChild(audioNote);

    optGrid.appendChild(videoPanel);
    optGrid.appendChild(audioPanel);
    wrapper.appendChild(optGrid);

    // ── progress panel ──
    const progressPanel = el("div", "panel progress-panel");
    const progHead = el("div", "prog-head");
    const progIcon = el("span", "file-icon video", "🎞");
    const progHeadText = el("div");
    progHeadText.style.flex = "1";
    progHeadText.style.minWidth = "0";
    const progTitle = el("div", "prog-title", "");
    const progSub = el("div", "prog-sub", "");
    progHeadText.appendChild(progTitle);
    progHeadText.appendChild(progSub);
    const cancelBtn = el("button", "btn stop", "✕ Hủy tải");
    cancelBtn.type = "button";
    progHead.appendChild(progIcon);
    progHead.appendChild(progHeadText);
    progHead.appendChild(cancelBtn);

    const progressOuter = el("div", "progress-outer");
    const progBar = el("div", "progress-inner");
    progressOuter.appendChild(progBar);
    const progressMeta = el("div", "progress-meta");
    const progLeft = el("span");
    const progRight = el("span");
    progressMeta.appendChild(progLeft);
    progressMeta.appendChild(progRight);

    const stages = el("div", "stages");
    const stageNodes = [];
    const stageLabels = ["1 · Tải dữ liệu", "2 · Ghép / chuyển bằng ffmpeg", "3 · Gửi file về máy"];
    stageLabels.forEach((label, index) => {
      if (index > 0) stages.appendChild(el("span", "stage-arrow", "→"));
      const node = el("span", "stage", label);
      node.dataset.stage = String(index + 1);
      stageNodes.push(node);
      stages.appendChild(node);
    });
    const dlLog = el("div", "dl-log");

    progressPanel.appendChild(progHead);
    progressPanel.appendChild(progressOuter);
    progressPanel.appendChild(progressMeta);
    progressPanel.appendChild(stages);
    progressPanel.appendChild(dlLog);
    wrapper.appendChild(progressPanel);

    // ── state ──
    let info = null;
    let job = null;
    let phase = "empty"; // empty | loaded | downloading | done
    let loadingInfo = false;
    let videoOpts = [];
    let audioOpts = [];
    let selectedVideo = null;
    let selectedAudio = null;
    let disposed = false;
    let lastStage = 1;
    const finishedHandled = new Set();
    const speedState = { jobId: null, lastTime: 0, lastProgress: 0, speedBps: 0 };

    function applyVisibility() {
      guidePanel.classList.toggle("hidden", phase !== "empty");
      infoPanel.classList.toggle("hidden", phase === "empty" || !info);
      optGrid.classList.toggle("hidden", phase !== "loaded" || !info);
      progressPanel.classList.toggle("show", phase === "downloading" || phase === "done");
      const active = phase === "downloading";
      urlInput.disabled = active;
      fetchBtn.disabled = active || loadingInfo;
      changeLinkBtn.disabled = active;
    }

    function setLoading(isLoading) {
      loadingInfo = isLoading;
      fetchBtn.textContent = "";
      if (isLoading) {
        fetchBtn.appendChild(el("span", "spinner", ""));
        fetchBtn.appendChild(document.createTextNode("Đang lấy thông tin…"));
      } else {
        fetchBtn.textContent = "🔍 Lấy thông tin";
      }
      fetchBtn.disabled = isLoading || phase === "downloading";
    }

    function populateInfo(payload) {
      infoTitle.textContent = payload.title || "Video";
      const channelName = payload.channel_name || "Không rõ kênh";
      infoChannel.textContent = channelName;
      infoAvatar.textContent = (channelName.trim()[0] || "?").toUpperCase();
      const subs = Number(payload.subscriber_count) || 0;
      if (subs > 0) {
        infoSubs.textContent = `${formatCount(subs)} subscriber`;
        infoSubs.classList.remove("hidden");
        infoDot.classList.remove("hidden");
      } else {
        infoSubs.textContent = "";
        infoSubs.classList.add("hidden");
        infoDot.classList.add("hidden");
      }

      const duration = Number(payload.duration_seconds) || 0;
      infoMeta.textContent = "";
      const platform = String(payload.platform || "").trim();
      if (platform) {
        platformBadge.textContent = `🎬 ${platform}`;
        infoMeta.appendChild(platformBadge);
      }
      const views = Number(payload.view_count) || 0;
      if (views > 0) {
        viewsBadge.textContent = `👁 ${formatCount(views)} views`;
        infoMeta.appendChild(viewsBadge);
      }
      dateBadge.textContent = `📅 ${formatDateVi(payload.upload_date)}`;
      durBadge.textContent = `⏱ ${formatDuration(duration)}`;
      aspectBadge.textContent = payload.aspect_ratio || "16:9";
      audioBadge.textContent = "✓ Có sẵn âm thanh gốc";
      if (payload.upload_date) infoMeta.appendChild(dateBadge);
      infoMeta.appendChild(durBadge);
      infoMeta.appendChild(aspectBadge);
      if (((payload.audio_options || []).length) > 0) infoMeta.appendChild(audioBadge);

      thumbWrap.textContent = "";
      const thumbUrl = String(payload.thumbnail_url || "");
      if (/^https?:\/\//i.test(thumbUrl)) {
        const img = document.createElement("img");
        img.alt = payload.title || "thumbnail";
        img.referrerPolicy = "no-referrer";
        img.src = thumbUrl;
        img.addEventListener("error", () => {
          img.remove();
          const fallback = el("div", "thumb-fallback", "▶");
          thumbWrap.insertBefore(fallback, thumbWrap.firstChild);
        });
        thumbWrap.appendChild(img);
      } else {
        thumbWrap.appendChild(el("div", "thumb-fallback", "▶"));
      }
      thumbWrap.appendChild(el("span", "thumb-duration", formatDuration(duration)));
    }

    function syncSelection() {
      for (const item of videoList.querySelectorAll(".opt-item")) {
        const input = item.querySelector("input");
        item.classList.toggle("selected", Boolean(input && input.checked));
      }
      for (const item of audioList.querySelectorAll(".opt-item")) {
        const input = item.querySelector("input");
        item.classList.toggle("selected", Boolean(input && input.checked));
      }
      const vOpt = videoOpts.find((opt) => String(opt.height) === selectedVideo) || null;
      if (vOpt && ffmpegOk && !vOpt.too_large) {
        videoBtn.textContent = `⬇ Tải video ${vOpt.height}p · ~${formatSizeShort(vOpt.size_bytes, "video")}`;
        videoBtn.disabled = false;
      } else if (!ffmpegOk) {
        videoBtn.textContent = "⚠ Cần ffmpeg để tải video";
        videoBtn.disabled = true;
      } else {
        videoBtn.textContent = "⬇ Tải video";
        videoBtn.disabled = true;
      }
      const aOpt = audioOpts.find((opt) => opt.quality === selectedAudio) || null;
      if (aOpt) {
        if (aOpt.quality === "m4a") {
          audioBtn.textContent = `🎵 Tải M4A · ~${formatSizeShort(aOpt.size_bytes, "audio")}`;
        } else {
          audioBtn.textContent = `🎵 Tải MP3 ${aOpt.quality} kbps · ~${formatSizeShort(aOpt.size_bytes, "audio")}`;
        }
        audioBtn.disabled = Boolean(aOpt.too_large) || (!ffmpegOk && aOpt.quality !== "m4a");
      } else {
        audioBtn.textContent = "🎵 Tải âm thanh";
        audioBtn.disabled = true;
      }
    }

    function buildOptions() {
      videoList.textContent = "";
      audioList.textContent = "";
      videoOpts = ((info && info.video_options) || []).slice().sort((a, b) => a.height - b.height);
      const rawAudioOpts = (info && info.audio_options) || [];
      const byQuality = new Map(rawAudioOpts.map((opt) => [String(opt.quality), opt]));
      audioOpts = rawAudioOpts.length
        ? AUDIO_ORDER.map((quality) => byQuality.get(quality) || { quality, size_bytes: 0, too_large: false })
        : [];
      const hasAudio = audioOpts.length > 0;
      const hasVideo = videoOpts.length > 0;
      videoPanel.classList.toggle("hidden", !hasVideo);
      audioPanel.classList.toggle("hidden", !hasAudio);
      optGrid.classList.toggle("single", !(hasAudio && hasVideo));

      const enabledVideos = videoOpts.filter((opt) => !opt.too_large && ffmpegOk);
      const preferred = enabledVideos.find((opt) => Number(opt.height) === 720)
        || enabledVideos.filter((opt) => Number(opt.height) <= 1080).sort((a, b) => b.height - a.height)[0]
        || enabledVideos[0]
        || null;
      selectedVideo = preferred ? String(preferred.height) : null;

      for (const opt of videoOpts) {
        const height = Number(opt.height);
        const meta = videoMeta(height);
        const disabled = Boolean(opt.too_large) || !ffmpegOk;
        const item = el("label", "opt-item");
        if (disabled) item.classList.add("disabled");
        const input = document.createElement("input");
        input.type = "radio";
        input.name = "dlVideoQuality";
        input.value = String(height);
        input.checked = selectedVideo === String(height);
        input.disabled = disabled;
        input.addEventListener("change", () => {
          if (input.checked) {
            selectedVideo = input.value;
            syncSelection();
          }
        });
        item.appendChild(input);
        item.appendChild(el("span", "opt-radio", ""));
        const main = el("span", "opt-main");
        main.appendChild(el("span", "opt-name", meta.name));
        main.appendChild(el("span", "opt-desc", meta.desc));
        item.appendChild(main);
        const tag = opt.too_large ? { text: "Quá 2 GB" } : meta.tag;
        if (tag) item.appendChild(el("span", `opt-tag${tag.blue ? " blue" : ""}`, tag.text));
        const size = el("span", "opt-size");
        size.appendChild(el("b", null, `~${formatSizeShort(opt.size_bytes, "video")}`));
        item.appendChild(size);
        videoList.appendChild(item);
      }
      if (!videoOpts.length) {
        videoList.appendChild(el("div", "muted", "Video này không có định dạng hình ảnh để tải."));
      }

      const audioEnabled = (opt) => !opt.too_large && (ffmpegOk || opt.quality === "m4a");
      const preferredAudio = audioOpts.find((opt) => opt.quality === "192" && audioEnabled(opt))
        || audioOpts.find(audioEnabled)
        || null;
      selectedAudio = preferredAudio ? preferredAudio.quality : null;

      for (const opt of audioOpts) {
        const meta = AUDIO_META[opt.quality] || { name: opt.quality, desc: "" };
        const disabled = !audioEnabled(opt);
        const item = el("label", "opt-item");
        if (disabled) item.classList.add("disabled");
        const input = document.createElement("input");
        input.type = "radio";
        input.name = "dlAudioQuality";
        input.value = opt.quality;
        input.checked = selectedAudio === opt.quality;
        input.disabled = disabled;
        input.addEventListener("change", () => {
          if (input.checked) {
            selectedAudio = input.value;
            syncSelection();
          }
        });
        item.appendChild(input);
        item.appendChild(el("span", "opt-radio", ""));
        const main = el("span", "opt-main");
        main.appendChild(el("span", "opt-name", meta.name));
        main.appendChild(el("span", "opt-desc", meta.desc));
        item.appendChild(main);
        const tag = opt.too_large ? { text: "Quá 2 GB" } : meta.tag;
        if (tag) item.appendChild(el("span", `opt-tag${tag.blue ? " blue" : ""}`, tag.text));
        const size = el("span", "opt-size");
        size.appendChild(el("b", null, `~${formatSizeShort(opt.size_bytes, "audio")}`));
        item.appendChild(size);
        audioList.appendChild(item);
      }
      syncSelection();
    }

    function renderLog() {
      dlLog.textContent = "";
      const entries = (job && job.log) || [];
      if (!entries.length) {
        dlLog.appendChild(el("div", "muted", "Chuẩn bị tải…"));
        return;
      }
      for (const entry of entries) {
        const row = document.createElement("div");
        row.appendChild(el("span", "t", entry.time || ""));
        row.appendChild(document.createTextNode(" "));
        let tagText = "download";
        let cls = "ok";
        if (entry.level === "success") { tagText = "done"; cls = "ok"; }
        else if (entry.level === "warning") { tagText = "warn"; cls = "warn"; }
        else if (entry.level === "error") { tagText = "error"; cls = "err"; }
        row.appendChild(el("span", cls, `[${tagText}]`));
        row.appendChild(document.createTextNode(` ${entry.message || ""}`));
        dlLog.appendChild(row);
      }
      dlLog.scrollTop = dlLog.scrollHeight;
    }

    function setStageState(activeStage) {
      for (const node of stageNodes) {
        const idx = Number(node.dataset.stage);
        const doneAll = activeStage === 0;
        node.classList.toggle("done", doneAll || idx < activeStage);
        node.classList.toggle("active", !doneAll && idx === activeStage);
      }
    }

    function trackSpeed(current) {
      const now = performance.now();
      const totalBytes = Number(current.expected_bytes) || 0;
      if (speedState.jobId !== current.job_id) {
        speedState.jobId = current.job_id;
        speedState.lastTime = now;
        speedState.lastProgress = Number(current.progress) || 0;
        speedState.speedBps = 0;
        return;
      }
      const progress = Number(current.progress) || 0;
      if (progress < speedState.lastProgress) {
        speedState.lastTime = now;
        speedState.lastProgress = progress;
        speedState.speedBps = 0;
        return;
      }
      if (totalBytes > 0 && progress > speedState.lastProgress) {
        const dt = (now - speedState.lastTime) / 1000;
        if (dt >= 0.3) {
          const deltaBytes = totalBytes * (progress - speedState.lastProgress) / 100;
          const instant = deltaBytes / dt;
          speedState.speedBps = speedState.speedBps ? speedState.speedBps * 0.6 + instant * 0.4 : instant;
          speedState.lastTime = now;
          speedState.lastProgress = progress;
        }
      }
    }

    function renderProgress() {
      if (!job) return;
      const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
      const isDone = job.state === "done";
      const kind = job.kind === "video" ? "video" : "audio";
      const filename = job.filename
        || (job.title ? predictedFilename(job.title, job.kind, job.quality) : predictedFilename(info ? info.title : "Video", job.kind, job.quality));
      progIcon.textContent = kind === "video" ? "🎞" : "🎵";
      progIcon.className = `file-icon ${kind}`;
      progTitle.textContent = filename;
      progBar.style.width = `${isDone ? 100 : pct}%`;

      const expected = Number(job.expected_bytes) || 0;
      const actual = Number(job.size_bytes) || 0;
      const totalBytes = isDone ? (actual || expected) : expected;
      progLeft.textContent = "";
      if (totalBytes > 0) {
        const currentBytes = totalBytes * (isDone ? 100 : pct) / 100;
        progLeft.appendChild(el("b", null, `${isDone ? 100 : Math.round(pct)}%`));
        progLeft.appendChild(document.createTextNode(
          ` · ${(currentBytes / MB).toFixed(1)} / ${formatTotalSize(totalBytes, kind)}`,
        ));
      } else {
        progLeft.appendChild(el("b", null, `${isDone ? 100 : Math.round(pct)}%`));
      }

      progSub.textContent = "";
      if (isDone) {
        const chip = el("span", "done-chip");
        chip.appendChild(el("span", "badge good", "✓ Hoàn tất"));
        chip.appendChild(document.createTextNode(" File đã gửi về trình duyệt — server đã xoá bản tạm."));
        progSub.appendChild(chip);
        progRight.textContent = "Xong";
        setStageState(0);
        lastStage = 4;
      } else if (job.state === "cancelling") {
        progSub.textContent = "Đang hủy tải…";
        progRight.textContent = "Đang hủy…";
        setStageState(lastStage);
      } else {
        progSub.textContent = job.message || "Đang chuẩn bị tải…";
        const activeStage = job.phase === "process" ? 2 : 1;
        lastStage = activeStage;
        setStageState(activeStage);
        if (job.phase === "process") {
          progRight.textContent = "ffmpeg đang xử lý…";
        } else {
          trackSpeed(job);
          const remaining = Math.max(0, totalBytes * (100 - pct) / 100);
          if (speedState.speedBps > 0 && totalBytes > 0) {
            const eta = Math.max(1, Math.ceil(remaining / speedState.speedBps));
            progRight.textContent = `${formatSpeed(speedState.speedBps)} · còn ~${eta} giây`;
          } else {
            progRight.textContent = "Đang ước tính tốc độ…";
          }
        }
      }

      cancelBtn.textContent = "✕ Hủy tải";
      cancelBtn.className = "btn stop";
      cancelBtn.disabled = false;
      if (isDone) {
        cancelBtn.textContent = "↩ Tải file khác";
        cancelBtn.className = "btn";
      } else if (job.state === "cancelling") {
        cancelBtn.textContent = "⏳ Đang hủy…";
        cancelBtn.disabled = true;
      }
      renderLog();
    }

    function triggerFileDownload(current) {
      const anchor = document.createElement("a");
      anchor.href = `/api/download/${encodeURIComponent(current.job_id)}/file`;
      anchor.download = current.filename || "download";
      anchor.style.display = "none";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
    }

    function handleJobUpdate(dto) {
      if (!dto || !dto.job_id) return;
      job = dto;
      if (ACTIVE_STATES.has(dto.state)) {
        phase = "downloading";
        applyVisibility();
        renderProgress();
        return;
      }
      if (dto.state === "done") {
        phase = "done";
        applyVisibility();
        renderProgress();
        const key = `${dto.job_id}:done`;
        if (!finishedHandled.has(key)) {
          finishedHandled.add(key);
          triggerFileDownload(dto);
          ctx.toast(`Đã tải xong: ${dto.filename || dto.title || "file"}`, "success");
        }
        return;
      }
      if (dto.state === "cancelled") {
        const key = `${dto.job_id}:cancelled`;
        if (finishedHandled.has(key)) return;
        finishedHandled.add(key);
        ctx.toast("Đã hủy tải.", "warning");
        job = null;
        phase = info ? "loaded" : "empty";
        applyVisibility();
        return;
      }
      if (dto.state === "failed") {
        const key = `${dto.job_id}:failed`;
        if (finishedHandled.has(key)) return;
        finishedHandled.add(key);
        ctx.toast(dto.message || dto.error || "Tải thất bại. Vui lòng thử lại.", "error");
        job = null;
        phase = info ? "loaded" : "empty";
        applyVisibility();
      }
    }

    async function fetchInfo() {
      if (phase === "downloading" || loadingInfo) return;
      const raw = urlInput.value.trim();
      if (!raw) {
        ctx.toast("Hãy dán link video vào ô trên.", "warning");
        urlInput.focus();
        return;
      }
      setLoading(true);
      try {
        const payload = await ctx.fetchJson("/api/download/info", { method: "POST", body: { url: raw } });
        if (disposed) return;
        info = payload;
        job = null;
        populateInfo(payload);
        buildOptions();
        phase = "loaded";
        applyVisibility();
        ctx.toast("Đã lấy thông tin video.", "success");
      } catch (err) {
        if (disposed) return;
        ctx.toast(err.message || "Không lấy được thông tin video.", "error");
      } finally {
        if (!disposed) {
          setLoading(false);
          applyVisibility();
        }
      }
    }

    async function startJob(kind) {
      if (!info || phase === "downloading" || loadingInfo) return;
      const quality = kind === "video" ? selectedVideo : selectedAudio;
      if (!quality) {
        ctx.toast("Không có mức chất lượng khả dụng.", "warning");
        return;
      }
      if (!ffmpegOk && (kind === "video" || quality !== "m4a")) {
        ctx.toast("Server chưa có ffmpeg nên không thể ghép/chuyển file.", "error");
        return;
      }
      const option = kind === "video"
        ? videoOpts.find((opt) => String(opt.height) === String(quality))
        : audioOpts.find((opt) => opt.quality === String(quality));
      try {
        const response = await ctx.fetchJson("/api/download", {
          method: "POST",
          body: {
            url: info.url,
            kind,
            quality: String(quality),
            expected_bytes: option ? Number(option.size_bytes) || 0 : 0,
            title: info.title || "",
          },
        });
        if (disposed) return;
        const latest = ctx.state.session && ctx.state.session.download;
        const current = latest && latest.job_id === response.job_id ? latest : response;
        handleJobUpdate(current);
      } catch (err) {
        if (disposed) return;
        ctx.toast(err.message || "Không bắt đầu được tải.", "error");
      }
    }

    async function cancelCurrent() {
      if (!job || job.state === "cancelling" || job.state === "done") return;
      try {
        await ctx.fetchJson(`/api/download/${encodeURIComponent(job.job_id)}/cancel`, { method: "POST" });
        if (disposed) return;
        job = { ...job, state: "cancelling", message: "Đang hủy…" };
        renderProgress();
      } catch (err) {
        if (disposed) return;
        ctx.toast(err.message || "Không hủy được tải.", "error");
      }
    }

    // ── events ──
    fetchBtn.addEventListener("click", fetchInfo);
    urlInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        fetchInfo();
      }
    });
    changeLinkBtn.addEventListener("click", () => {
      if (phase === "downloading") return;
      phase = "empty";
      info = null;
      job = null;
      urlInput.value = "";
      applyVisibility();
      urlInput.focus();
    });
    videoBtn.addEventListener("click", () => startJob("video"));
    audioBtn.addEventListener("click", () => startJob("audio"));
    cancelBtn.addEventListener("click", () => {
      if (phase === "done") {
        job = null;
        phase = info ? "loaded" : "empty";
        applyVisibility();
        return;
      }
      cancelCurrent();
    });

    // ── live updates from SSE (and session refreshes) ──
    const unsubscribe = ctx.onStateChange(() => {
      if (disposed) return;
      const session = ctx.state.session;
      const dto = session && session.download;
      if (!dto) return;
      if (job && dto.job_id === job.job_id) {
        handleJobUpdate(dto);
      } else if (!job && ACTIVE_STATES.has(dto.state)) {
        handleJobUpdate(dto);
      }
    });

    // Initial paint + restore a job that survived a tab switch / reload.
    applyVisibility();
    const existing = ctx.state.session && ctx.state.session.download;
    if (existing && ACTIVE_STATES.has(existing.state)) {
      handleJobUpdate(existing);
    } else if (existing && existing.state === "done") {
      handleJobUpdate(existing);
    }

    return () => {
      disposed = true;
      unsubscribe();
    };
  },
};
