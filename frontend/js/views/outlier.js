// Outlier Hunter tab (spec §6.2 item 7): seed channels, ratio, limits, scan,
// results table with X-Ray handoff, repeated keywords, Excel export, history.

import { el, formatCount, formatRatio } from "../util.js";
import { downloadFile } from "../api.js";
import { runTool, stopTool, toolJob, toolResult, statusText } from "../components/toolkit.js";
import { handoff } from "../handoff.js";

const KIND = "outlier";

function safeHttpUrl(value) {
  const url = String(value || "");
  return url.startsWith("http://") || url.startsWith("https://") ? url : null;
}

export default {
  render(root, ctx) {
    root.appendChild(el("h2", "view-title", "🎯 Outlier Hunter — Săn Video Đột Biến"));

    // ── form ──
    const form = el("div", "panel");
    const seedsInput = el("textarea");
    seedsInput.placeholder = "Dán các seed channel — mỗi dòng một URL hoặc ID…";
    const seedsField = el("div", "field");
    seedsField.appendChild(el("label", null, "Seed channels"));
    seedsField.appendChild(seedsInput);
    form.appendChild(seedsField);

    const ratioInput = el("input");
    ratioInput.type = "number";
    ratioInput.min = "2";
    ratioInput.max = "20";
    ratioInput.step = "0.5";
    ratioInput.value = "3";
    const ratioField = el("div", "field");
    ratioField.appendChild(el("label", null, "Outlier ratio"));
    ratioField.appendChild(ratioInput);

    const subsSelect = el("select");
    subsSelect.style.width = "auto";
    const SUBS_OPTIONS = [
      ["100000", "100K"],
      ["500000", "500K"],
      ["1000000", "1M"],
      ["99999999", "No limit"],
    ];
    for (const [value, label] of SUBS_OPTIONS) {
      const option = el("option", null, label);
      option.value = value;
      if (value === "500000") option.selected = true;
      subsSelect.appendChild(option);
    }
    const subsField = el("div", "field");
    subsField.appendChild(el("label", null, "Max subscribers"));
    subsField.appendChild(subsSelect);

    const langSelect = el("select");
    langSelect.style.width = "auto";
    for (const value of ["all", "vi", "en", "ja", "ko"]) {
      const option = el("option", null, value);
      option.value = value;
      langSelect.appendChild(option);
    }
    const langField = el("div", "field");
    langField.appendChild(el("label", null, "Language"));
    langField.appendChild(langSelect);

    const runButton = el("button", "btn primary", "Bắt Đầu Quét");
    const stopBtn = el("button", "btn stop", "Dừng");
    const exportButton = el("button", "btn export", "📥 Export Excel");
    const historyButton = el("button", "btn", "🕒 Lịch sử");
    runButton.type = stopBtn.type = exportButton.type = historyButton.type = "button";

    const row = el("div", "form-row");
    row.appendChild(ratioField);
    row.appendChild(subsField);
    row.appendChild(langField);
    row.appendChild(runButton);
    row.appendChild(stopBtn);
    row.appendChild(exportButton);
    row.appendChild(historyButton);
    form.appendChild(row);
    root.appendChild(form);

    const statusEl = el("div", "muted");
    statusEl.style.margin = "0 0 10px 0";
    root.appendChild(statusEl);
    const resultEl = el("div");
    root.appendChild(resultEl);

    runButton.addEventListener("click", () => {
      const seeds = seedsInput.value.split("\n").map((line) => line.trim()).filter(Boolean);
      runTool(ctx, "/api/tools/outlier", {
        seeds,
        ratio: parseFloat(ratioInput.value) || 3,
        max_subscribers: parseInt(subsSelect.value, 10) || 500000,
        language: langSelect.value,
      });
    });
    stopBtn.addEventListener("click", () => stopTool(ctx, KIND));
    exportButton.addEventListener("click", () => downloadFile("/api/tools/outlier/export").catch((err) => ctx.toast(err.message, "error")));
    historyButton.addEventListener("click", () => openHistoryModal(ctx));

    function renderResult(result) {
      resultEl.textContent = "";
      if (!result) return;

      const rows = result.results || [];
      if (rows.length) {
        const panel = el("div", "panel");
        const table = el("table", "data");
        const thead = el("thead");
        const headRow = el("tr");
        for (const label of ["Thumb", "Video Title", "Channel", "Subs", "Views", "Channel Avg", "Outlier Ratio", "Upload Date", "Links", "⋯"]) {
          const th = el("th");
          th.textContent = label;
          headRow.appendChild(th);
        }
        thead.appendChild(headRow);
        const tbody = el("tbody");
        for (const row of rows) {
          const tr = el("tr");
          // Thumb
          const thumbTd = el("td");
          const thumbUrl = safeHttpUrl(row.thumbnail_url);
          if (thumbUrl) {
            const img = el("img", "thumb");
            img.loading = "lazy";
            img.alt = "";
            img.addEventListener("error", () => img.remove());
            img.src = thumbUrl;
            thumbTd.appendChild(img);
          }
          tr.appendChild(thumbTd);
          tr.appendChild(el("td", null, row.title || "—"));
          tr.appendChild(el("td", null, row.channel_name || "—"));
          tr.appendChild(el("td", null, formatCount(row.subscriber_count)));
          tr.appendChild(el("td", null, formatCount(row.video_views)));
          tr.appendChild(el("td", null, formatCount(row.channel_avg_views)));
          const ratioTd = el("td");
          ratioTd.appendChild(el("strong", null, `${formatRatio(row.outlier_ratio, 1)}x`));
          tr.appendChild(ratioTd);
          tr.appendChild(el("td", null, row.upload_date_text || "—"));
          const linksTd = el("td");
          const videoUrl = safeHttpUrl(row.video_url);
          const channelUrl = safeHttpUrl(row.channel_url);
          if (videoUrl) {
            const link = el("a", null, "Video");
            link.href = videoUrl;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            linksTd.appendChild(link);
          }
          if (channelUrl) {
            linksTd.appendChild(document.createTextNode(" · "));
            const link = el("a", null, "Kênh");
            link.href = channelUrl;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            linksTd.appendChild(link);
          }
          tr.appendChild(linksTd);
          const menuTd = el("td");
          const xrayButton = el("button", "btn small", "🔮 X-Ray");
          xrayButton.type = "button";
          xrayButton.addEventListener("click", () => {
            // Handoff: prepare the X-Ray target and switch tab (desktop behavior).
            handoff.xrayTarget = row.channel_url || row.channel_id;
            ctx.switchTab("xray");
          });
          menuTd.appendChild(xrayButton);
          tr.appendChild(menuTd);
          tbody.appendChild(tr);
        }
        table.appendChild(thead);
        table.appendChild(tbody);
        const wrap = el("div", "table-wrap");
        wrap.style.maxHeight = "420px";
        wrap.appendChild(table);
        panel.appendChild(wrap);
        resultEl.appendChild(panel);
      } else {
        resultEl.appendChild(el("div", "empty-note", "Không tìm thấy video đột biến nào."));
      }

      const repeated = result.repeated_keywords || [];
      if (repeated.length) {
        const panel = el("div", "panel");
        panel.appendChild(el("h3", null, "Từ khóa lặp lại"));
        const table = el("table", "data");
        table.style.minWidth = "0";
        const thead = el("thead");
        const headRow = el("tr");
        for (const label of ["Keyword / phrase", "Videos"]) {
          const th = el("th");
          th.textContent = label;
          headRow.appendChild(th);
        }
        thead.appendChild(headRow);
        const tbody = el("tbody");
        for (const row of repeated) {
          const tr = el("tr");
          tr.appendChild(el("td", null, row["Keyword / phrase"]));
          tr.appendChild(el("td", null, String(row["Videos"])));
          tbody.appendChild(tr);
        }
        table.appendChild(thead);
        table.appendChild(tbody);
        panel.appendChild(table);
        resultEl.appendChild(panel);
      }
    }

    let lastResultRef = null;
    const unsubscribe = ctx.onStateChange(() => {
      const job = toolJob(ctx, KIND);
      statusEl.textContent = statusText(ctx, KIND);
      runButton.disabled = Boolean(job);
      stopBtn.disabled = !job;
      exportButton.disabled = !toolResult(ctx, KIND);
      const result = toolResult(ctx, KIND);
      if (result !== lastResultRef) {
        lastResultRef = result;
        renderResult(result);
      }
    });

    const initialResult = toolResult(ctx, KIND);
    lastResultRef = initialResult;
    renderResult(initialResult);
    statusEl.textContent = statusText(ctx, KIND);
    runButton.disabled = Boolean(toolJob(ctx, KIND));
    stopBtn.disabled = !toolJob(ctx, KIND);
    exportButton.disabled = !initialResult;

    // Homepage recent scan shortcut: load that saved scan into the result area.
    const handoffScanId = handoff.outlierScanId;
    handoff.outlierScanId = null;
    if (handoffScanId) {
      loadSavedScan(ctx, handoffScanId).catch((err) => ctx.toast(err.message, "error"));
    }

    return unsubscribe;
  },
};

async function loadSavedScan(ctx, scanId) {
  const detail = await ctx.fetchJson(`/api/outlier/history/${scanId}`);
  applySavedScan(ctx, detail.videos || []);
}

function applySavedScan(ctx, videos) {
  // Display a saved scan in the main result area (client-side shape matching
  // the live result). The next server refresh replaces it with live state.
  const repeated = computeRepeated(videos.map((video) => video.title || ""));
  const result = {
    results: videos.map((video) => ({
      video_id: video.video_id || "",
      title: video.title || "",
      channel_id: video.channel_id || "",
      channel_name: video.channel_name || "",
      subscriber_count: video.subscriber_count || 0,
      video_views: video.video_views || 0,
      channel_avg_views: video.channel_avg_views || 0,
      outlier_ratio: video.outlier_ratio || 0,
      upload_date_text: video.upload_date_text || "",
      video_url: video.video_url || "",
      channel_url: video.channel_url || "",
      thumbnail_url: video.thumbnail_url || "",
    })),
    count: videos.length,
    repeated_keywords: repeated,
  };
  ctx.state.session.tools = ctx.state.session.tools || {};
  ctx.state.session.tools.outlier = { job: null, result };
  // Re-render through the store emitter (the view re-renders on ref change).
  import("../store.js").then(({ emit }) => emit());
}

function computeRepeated(titles) {
  const stopWords = new Set(["the", "and", "to", "of", "in", "for", "is", "on", "that", "by", "this", "with", "i", "you", "it", "not", "or", "be", "are", "from", "at", "as", "your", "all", "have", "new", "how", "what", "we", "my", "so", "up", "out", "if", "about", "who", "get", "which", "các", "và", "của", "cho", "với", "là", "trong", "để", "có", "không", "một", "những", "được", "này", "cũng", "đến", "khi", "người", "như", "ra", "về", "từ", "làm", "rằng"]);
  const counter = new Map();
  for (const title of titles) {
    const words = (title.toLowerCase().match(/\b\w+\b/g) || []).filter((word) => !/^\d+$/.test(word) && word.length > 2 && !stopWords.has(word));
    const seen = new Set();
    for (const word of words) {
      if (!seen.has(word)) {
        seen.add(word);
        counter.set(word, (counter.get(word) || 0) + 1);
      }
    }
    for (let index = 0; index < words.length - 1; index += 1) {
      const phrase = `${words[index]} ${words[index + 1]}`;
      counter.set(phrase, (counter.get(phrase) || 0) + 1);
    }
  }
  return [...counter.entries()]
    .filter(([, count]) => count > 1)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 100)
    .map(([word, count]) => ({ "Keyword / phrase": word, Videos: count }));
}

function openHistoryModal(ctx) {
  const container = document.createElement("div");
  const listContainer = document.createElement("div");
  container.appendChild(listContainer);
  let modal = null;

  async function refresh() {
    listContainer.textContent = "";
    let data;
    try {
      data = await ctx.fetchJson("/api/outlier/history");
    } catch (err) {
      ctx.toast(err.message, "error");
      return;
    }
    const scans = data.scans || [];
    if (!scans.length) {
      const empty = document.createElement("div");
      empty.className = "empty-note";
      empty.textContent = "Chưa có lịch sử Outlier.";
      listContainer.appendChild(empty);
      return;
    }
    for (const scan of scans) {
      const row = document.createElement("div");
      row.className = "form-row";
      const info = document.createElement("div");
      info.style.flex = "1";
      info.textContent = `#${scan.id} — ${scan.scanned_at || ""} — ${scan.row_count || 0} videos (ratio ${scan.min_ratio ?? "—"})`;
      const loadButton = document.createElement("button");
      loadButton.className = "btn small restore";
      loadButton.type = "button";
      loadButton.textContent = "Load";
      loadButton.addEventListener("click", async () => {
        try {
          const detail = await ctx.fetchJson(`/api/outlier/history/${scan.id}`);
          applySavedScan(ctx, detail.videos || []);
          modal.close();
        } catch (err) {
          ctx.toast(err.message, "error");
        }
      });
      row.appendChild(info);
      row.appendChild(loadButton);
      listContainer.appendChild(row);
    }
  }

  const closeButton = document.createElement("button");
  closeButton.className = "btn";
  closeButton.type = "button";
  closeButton.textContent = "Đóng";
  closeButton.addEventListener("click", () => modal.close());
  modal = ctx.openModal({ title: "🕒 Lịch sử Outlier", body: container, footer: closeButton });
  refresh().catch((err) => ctx.toast(err.message, "error"));
}
