// Monetization checker tab (spec §6.2 item 5): profile header, status badge,
// stat cards for known fields, collapsible raw JSON, error alert.

import { el, formatCount } from "../util.js";
import { runTool, stopTool, toolJob, toolResult, statusText } from "../components/toolkit.js";

const KIND = "monetization";

const CARD_FIELDS = [
  ["subscribers", "Subscribers"],
  ["totalViews", "Total Views"],
  ["videoCount", "Video Count"],
  ["monthlyRevenue", "Monthly Revenue"],
  ["annualRevenue", "Annual Revenue"],
  ["viewsPerDay", "Views/Day"],
  ["viewsPerMonth", "Views/Month"],
  ["uploadFrequency", "Upload Frequency"],
  ["category", "Category"],
  ["joinDate", "Join Date"],
  ["country", "Country"],
  ["language", "Language"],
];

function isImageUrl(value) {
  const text = String(value || "");
  return text.startsWith("http://") || text.startsWith("https://")
    && (text.includes("avatar") || text.includes("banner") || text.includes("image") || text.includes("thumb") || text.includes(".jpg") || text.includes(".png") || text.includes(".webp"));
}

export default {
  render(root, ctx) {
    root.appendChild(el("h2", "view-title", "Kiểm Tra Kiếm Tiền"));

    const form = el("div", "panel");
    const targetInput = el("input");
    targetInput.type = "text";
    targetInput.placeholder = "Channel ID, handle, hoặc URL…";
    const targetField = el("div", "field");
    targetField.style.flex = "2";
    targetField.appendChild(el("label", null, "Channel"));
    targetField.appendChild(targetInput);

    const runButton = el("button", "btn primary", "Kiểm Tra");
    const stopBtn = el("button", "btn stop", "Dừng");
    runButton.type = stopBtn.type = "button";

    const row = el("div", "form-row");
    row.appendChild(targetField);
    row.appendChild(runButton);
    row.appendChild(stopBtn);
    form.appendChild(row);
    root.appendChild(form);

    const statusEl = el("div", "muted");
    statusEl.style.margin = "0 0 10px 0";
    root.appendChild(statusEl);
    const resultEl = el("div");
    root.appendChild(resultEl);

    runButton.addEventListener("click", () => runTool(ctx, "/api/tools/monetization", {
      target: targetInput.value.trim(),
    }));
    stopBtn.addEventListener("click", () => stopTool(ctx, KIND));

    function renderResult(result) {
      resultEl.textContent = "";
      if (!result) return;

      if (result.error) {
        const box = el("div", "error-box");
        box.textContent = String(result.error);
        resultEl.appendChild(box);
        return;
      }

      const header = el("div", "panel");
      const headerRow = el("div", "form-row");
      // Avatar/banner when the payload carries image URLs.
      for (const [key, value] of Object.entries(result)) {
        if (typeof value === "string" && isImageUrl(value)) {
          const img = el("img");
          img.loading = "lazy";
          img.alt = "";
          img.style.maxWidth = key.toLowerCase().includes("banner") ? "220px" : "72px";
          img.style.borderRadius = "8px";
          img.addEventListener("error", () => img.remove());
          img.src = value;
          headerRow.appendChild(img);
          break; // one image is enough for the header
        }
      }
      const nameBox = el("div");
      nameBox.style.flex = "1";
      const name = result.channelName || result.channel_name || result.title || "Kênh";
      nameBox.appendChild(el("div", null, String(name)));
      const monetized = result.isMonetized ?? result.is_monetized;
      if (monetized !== undefined) {
        nameBox.appendChild(el("span", `badge ${monetized ? "good" : "bad"}`, monetized ? "✅ Có kiếm tiền" : "❌ Chưa kiếm tiền"));
      }
      headerRow.appendChild(nameBox);
      header.appendChild(headerRow);
      resultEl.appendChild(header);

      const grid = el("div", "stat-grid");
      for (const [key, label] of CARD_FIELDS) {
        const value = result[key];
        if (value === undefined || value === null || value === "") continue;
        const card = el("div", "stat-card");
        card.appendChild(el("div", "label", label));
        const display = typeof value === "number" && !Number.isInteger(value)
          ? formatCount(value)
          : (typeof value === "number" ? formatCount(value) : String(value));
        card.appendChild(el("div", "value", display));
        grid.appendChild(card);
      }
      if (grid.children.length) {
        const panel = el("div", "panel");
        panel.appendChild(grid);
        resultEl.appendChild(panel);
      }

      const extras = [];
      for (const key of ["tags", "restrictions", "coprightStrikes", "copyrightStrikes"]) {
        if (result[key] !== undefined && result[key] !== null) {
          extras.push([key, result[key]]);
        }
      }
      if (extras.length) {
        const panel = el("div", "panel");
        for (const [key, value] of extras) {
          panel.appendChild(el("div", null, `${key}: ${Array.isArray(value) ? value.join(", ") : String(value)}`));
        }
        resultEl.appendChild(panel);
      }

      const details = el("details");
      details.appendChild(el("summary", "muted", "Raw JSON"));
      const pre = el("pre");
      pre.style.whiteSpace = "pre-wrap";
      pre.textContent = JSON.stringify(result, null, 2);
      details.appendChild(pre);
      resultEl.appendChild(details);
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
