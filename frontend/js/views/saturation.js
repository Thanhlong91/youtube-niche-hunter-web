// Standalone Saturation tab (spec §6.2 item 3): form, live status, report with
// category badge, competitor tables, inline CSS bar chart, JSON download.

import { el, formatCount } from "../util.js";
import { handoff } from "../handoff.js";
import { runTool, stopTool, toolJob, toolResult, statusText, downloadJson } from "../components/toolkit.js";

const KIND = "saturation";

const CATEGORY_BADGES = {
  BLUE_OCEAN: { text: "🌊 Đại dương xanh", cls: "good" },
  HIGH_DEMAND: { text: "📈 Nhu cầu cao", cls: "good" },
  NORMAL: { text: "⚖️ Trung bình", cls: "warn" },
  SATURATED: { text: "🔴 Bão hòa cao", cls: "bad" },
};

export default {
  render(root, ctx) {
    root.appendChild(el("h2", "view-title", "🎯 Thẩm Định Ngách Bão Hòa (Độc Lập)"));

    // ── form ──
    const form = el("div", "panel");
    const targetInput = el("input");
    targetInput.type = "text";
    targetInput.placeholder = "Channel hoặc URL video…";
    const targetField = el("div", "field");
    targetField.style.flex = "2";
    targetField.appendChild(el("label", null, "Link"));
    targetField.appendChild(targetInput);
    if (handoff.saturationTarget) {
      targetInput.value = handoff.saturationTarget;
      handoff.saturationTarget = null;
    }

    const countInput = el("input");
    countInput.type = "number";
    countInput.min = "1";
    countInput.max = "20";
    countInput.value = "5";
    const countField = el("div", "field");
    countField.appendChild(el("label", null, "VIDEO KT"));
    countField.appendChild(countInput);

    const thresholdInput = el("input");
    thresholdInput.type = "number";
    thresholdInput.min = "30";
    thresholdInput.max = "95";
    thresholdInput.value = "50";
    const thresholdField = el("div", "field");
    thresholdField.appendChild(el("label", null, "NGƯỠNG (%)"));
    thresholdField.appendChild(thresholdInput);

    const runButton = el("button", "btn primary", "Thẩm Định");
    const stopBtn = el("button", "btn stop", "Dừng");
    runButton.type = stopBtn.type = "button";

    const row = el("div", "form-row");
    row.appendChild(targetField);
    row.appendChild(countField);
    row.appendChild(thresholdField);
    row.appendChild(runButton);
    row.appendChild(stopBtn);
    form.appendChild(row);
    root.appendChild(form);

    // ── status + result ──
    const statusEl = el("div", "muted");
    statusEl.style.margin = "0 0 10px 0";
    root.appendChild(statusEl);
    const resultEl = el("div");
    root.appendChild(resultEl);

    runButton.addEventListener("click", () => runTool(ctx, "/api/tools/saturation", {
      target: targetInput.value.trim(),
      video_count: parseInt(countInput.value, 10) || 5,
      similarity: parseInt(thresholdInput.value, 10) || 50,
    }));
    stopBtn.addEventListener("click", () => stopTool(ctx, KIND));

    function renderResult(result) {
      resultEl.textContent = "";
      if (!result) return;

      const header = el("div", "panel");
      const badgeInfo = CATEGORY_BADGES[result.category] || { text: result.category || "—", cls: "" };
      const badge = el("span", `badge ${badgeInfo.cls}`, badgeInfo.text);
      header.appendChild(badge);
      header.appendChild(document.createTextNode(" "));
      const indexLabel = el("strong", null, `Chỉ số bão hòa: ${result.saturation_index ?? "—"}`);
      header.appendChild(indexLabel);
      if (result.description) {
        const desc = el("p", "muted");
        desc.textContent = result.description;
        header.appendChild(desc);
      }
      resultEl.appendChild(header);

      const videos = result.videos || [];
      for (const video of videos) {
        const panel = el("div", "panel");
        const title = el("div");
        title.appendChild(el("strong", null, video.original_title || "(không tiêu đề)"));
        title.appendChild(document.createTextNode(` — ${formatCount(video.original_views)} views`));
        panel.appendChild(title);

        const competitors = video.competitors || [];
        if (!competitors.length) {
          panel.appendChild(el("div", "muted", "Không tìm thấy đối thủ tương tự."));
        } else {
          const table = el("table", "data");
          table.style.minWidth = "0";
          const thead = el("thead");
          const headRow = el("tr");
          for (const label of ["Tiêu đề", "Kênh", "Views", "Tương đồng"]) {
            const th = el("th");
            th.textContent = label;
            headRow.appendChild(th);
          }
          thead.appendChild(headRow);
          const tbody = el("tbody");
          for (const comp of competitors) {
            const tr = el("tr");
            tr.appendChild(el("td", null, comp.title || ""));
            tr.appendChild(el("td", null, comp.channel_name || ""));
            tr.appendChild(el("td", null, formatCount(comp.views)));
            tr.appendChild(el("td", null, `${comp.similarity ?? "—"}%`));
            tbody.appendChild(tr);
          }
          table.appendChild(thead);
          table.appendChild(tbody);
          const wrap = el("div", "table-wrap");
          wrap.style.maxHeight = "260px";
          wrap.appendChild(table);
          panel.appendChild(wrap);
        }
        resultEl.appendChild(panel);
      }

      // Inline bar chart of competitor views (top 20), no chart library.
      const allCompetitors = videos.flatMap((video) => video.competitors || []);
      if (allCompetitors.length) {
        const chartPanel = el("div", "panel");
        chartPanel.appendChild(el("h3", null, "Views đối thủ (top 20)"));
        const top = allCompetitors.slice().sort((a, b) => (b.views || 0) - (a.views || 0)).slice(0, 20);
        const maxViews = Math.max(1, ...top.map((item) => item.views || 0));
        for (const item of top) {
          const rowEl = el("div", "form-row");
          rowEl.style.marginBottom = "4px";
          const label = el("div", "muted");
          label.style.width = "45%";
          label.style.overflow = "hidden";
          label.style.textOverflow = "ellipsis";
          label.textContent = item.title || "";
          const barTrack = el("div");
          barTrack.style.flex = "1";
          barTrack.style.background = "var(--input)";
          barTrack.style.borderRadius = "4px";
          barTrack.style.height = "14px";
          const barFill = el("div");
          barFill.style.width = `${Math.round(((item.views || 0) / maxViews) * 100)}%`;
          barFill.style.background = "var(--teal)";
          barFill.style.height = "100%";
          barFill.style.borderRadius = "4px";
          barTrack.appendChild(barFill);
          const viewsLabel = el("div", "muted");
          viewsLabel.style.width = "70px";
          viewsLabel.textContent = formatCount(item.views);
          rowEl.appendChild(label);
          rowEl.appendChild(barTrack);
          rowEl.appendChild(viewsLabel);
          chartPanel.appendChild(rowEl);
        }
        resultEl.appendChild(chartPanel);
      }

      const downloadButton = el("button", "btn", "Download JSON");
      downloadButton.type = "button";
      downloadButton.addEventListener("click", () => downloadJson(result, "saturation.json"));
      resultEl.appendChild(downloadButton);
    }

    let lastResultRef = null;
    const unsubscribe = ctx.onStateChange(() => {
      const job = toolJob(ctx, KIND);
      statusEl.textContent = statusText(ctx, KIND);
      runButton.disabled = Boolean(job);
      stopBtn.disabled = !job;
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

    return unsubscribe;
  },
};
