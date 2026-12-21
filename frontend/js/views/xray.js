// Keyword X-Ray tab (spec §6.2 item 4): target, video count, request-only
// Gemini key (cleared on terminal state), safe-rendered AI report, keyword
// stats table.

import { el } from "../util.js";
import { handoff } from "../handoff.js";
import { runTool, stopTool, toolJob, toolResult, statusText, appendSafeText } from "../components/toolkit.js";

const KIND = "xray";

export default {
  render(root, ctx) {
    root.appendChild(el("h2", "view-title", "Keyword X-Ray"));

    // ── form ──
    const form = el("div", "panel");
    const targetInput = el("input");
    targetInput.type = "text";
    targetInput.placeholder = "Channel URL hoặc ID…";
    const targetField = el("div", "field");
    targetField.style.flex = "2";
    targetField.appendChild(el("label", null, "Channel"));
    targetField.appendChild(targetInput);
    if (handoff.xrayTarget) {
      targetInput.value = handoff.xrayTarget;
      handoff.xrayTarget = null;
    }

    const countSelect = el("select");
    countSelect.style.width = "auto";
    for (const value of [50, 100, 200]) {
      const option = el("option", null, String(value));
      option.value = String(value);
      countSelect.appendChild(option);
    }
    const countField = el("div", "field");
    countField.appendChild(el("label", null, "Videos"));
    countField.appendChild(countSelect);

    const keyInput = el("input");
    keyInput.type = "password";
    keyInput.placeholder = "Gemini API key (tùy chọn)";
    const keyField = el("div", "field");
    keyField.appendChild(el("label", null, "Gemini API key"));
    keyField.appendChild(keyInput);

    const clearKeyButton = el("button", "btn small", "Clear key");
    clearKeyButton.type = "button";
    clearKeyButton.addEventListener("click", () => {
      keyInput.value = "";
    });

    const runButton = el("button", "btn primary", "Run X-Ray");
    const stopBtn = el("button", "btn stop", "Dừng");
    runButton.type = stopBtn.type = "button";

    const row = el("div", "form-row");
    row.appendChild(targetField);
    row.appendChild(countField);
    row.appendChild(keyField);
    row.appendChild(clearKeyButton);
    row.appendChild(runButton);
    row.appendChild(stopBtn);
    form.appendChild(row);
    const keyNote = el("div", "muted");
    keyNote.textContent = "Key chỉ dùng cho request này, không lưu trên server hay trong trình duyệt sau khi job kết thúc.";
    form.appendChild(keyNote);
    root.appendChild(form);

    // ── status + result ──
    const statusEl = el("div", "muted");
    statusEl.style.margin = "0 0 10px 0";
    root.appendChild(statusEl);
    const resultEl = el("div");
    root.appendChild(resultEl);

    let keyClearedForJob = null;

    runButton.addEventListener("click", () => runTool(ctx, "/api/tools/xray", {
      target: targetInput.value.trim(),
      video_count: parseInt(countSelect.value, 10) || 50,
      api_key: keyInput.value,
    }));
    stopBtn.addEventListener("click", () => stopTool(ctx, KIND));

    function renderResult(result) {
      resultEl.textContent = "";
      if (!result) return;
      const ai = result.ai || {};

      const summary = el("div", "panel");
      summary.appendChild(el("div", null, `Niche: ${ai.niche || "Không xác định"}`));
      if (ai.niche_potential) {
        const potential = el("div", "muted");
        potential.textContent = ai.niche_potential;
        summary.appendChild(potential);
      }
      resultEl.appendChild(summary);

      if (ai.deep_report) {
        const reportPanel = el("div", "panel");
        reportPanel.appendChild(el("h3", null, "Báo cáo chi tiết"));
        const reportBody = el("div");
        appendSafeText(reportBody, ai.deep_report);
        reportPanel.appendChild(reportBody);
        resultEl.appendChild(reportPanel);
      }

      const stats = result.keyword_stats || [];
      if (stats.length) {
        const panel = el("div", "panel");
        panel.appendChild(el("h3", null, "Thống kê keyword"));
        const keys = [...new Set(stats.flatMap((row) => Object.keys(row || {})))];
        const table = el("table", "data");
        table.style.minWidth = "0";
        const thead = el("thead");
        const headRow = el("tr");
        for (const key of keys) {
          const th = el("th");
          th.textContent = key;
          headRow.appendChild(th);
        }
        thead.appendChild(headRow);
        const tbody = el("tbody");
        for (const row of stats) {
          const tr = el("tr");
          for (const key of keys) {
            tr.appendChild(el("td", null, row && row[key] !== undefined && row[key] !== null ? String(row[key]) : "—"));
          }
          tbody.appendChild(tr);
        }
        table.appendChild(thead);
        table.appendChild(tbody);
        const wrap = el("div", "table-wrap");
        wrap.style.maxHeight = "320px";
        wrap.appendChild(table);
        panel.appendChild(wrap);
        resultEl.appendChild(panel);
      }
    }

    let lastResultRef = null;
    const unsubscribe = ctx.onStateChange(() => {
      const job = toolJob(ctx, KIND);
      statusEl.textContent = statusText(ctx, KIND);
      runButton.disabled = Boolean(job);
      stopBtn.disabled = !job;
      // Clear the key input when the job reaches a terminal state (spec §6.2).
      const tool = ctx.state.session && ctx.state.session.tools && ctx.state.session.tools[KIND];
      if (tool && tool.job && ["done", "failed", "cancelled"].includes(tool.job.state) && keyClearedForJob !== tool.job.job_id) {
        keyClearedForJob = tool.job.job_id;
        keyInput.value = "";
      }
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
