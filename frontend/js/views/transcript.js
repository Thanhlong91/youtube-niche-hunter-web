// Top Transcript Export tab (spec §6.2 item 6): form with count presets,
// ZIP download, files table.

import { el } from "../util.js";
import { downloadFile } from "../api.js";
import { runTool, stopTool, toolJob, toolResult, statusText } from "../components/toolkit.js";

const KIND = "transcript";
const LANGUAGES = ["orig", "en", "vi", "ja", "ko", "zh", "fr", "es", "de", "ru"];

export default {
  render(root, ctx) {
    root.appendChild(el("h2", "view-title", "Top Transcript Export"));

    const form = el("div", "panel");
    const urlInput = el("input");
    urlInput.type = "text";
    urlInput.placeholder = "URL video hoặc kênh…";
    const urlField = el("div", "field");
    urlField.style.flex = "2";
    urlField.appendChild(el("label", null, "URL"));
    urlField.appendChild(urlInput);

    const modeSelect = el("select");
    modeSelect.style.width = "auto";
    for (const value of ["popular", "latest", "single"]) {
      const option = el("option", null, value);
      option.value = value;
      modeSelect.appendChild(option);
    }
    const modeField = el("div", "field");
    modeField.appendChild(el("label", null, "Mode"));
    modeField.appendChild(modeSelect);

    const contentSelect = el("select");
    contentSelect.style.width = "auto";
    for (const value of ["all", "long", "shorts"]) {
      const option = el("option", null, value);
      option.value = value;
      contentSelect.appendChild(option);
    }
    const contentField = el("div", "field");
    contentField.appendChild(el("label", null, "Content"));
    contentField.appendChild(contentSelect);

    const presetSelect = el("select");
    presetSelect.style.width = "auto";
    for (const value of ["10", "20", "50", "Custom"]) {
      const option = el("option", null, value);
      option.value = value;
      presetSelect.appendChild(option);
    }
    const presetField = el("div", "field");
    presetField.appendChild(el("label", null, "Count"));
    presetField.appendChild(presetSelect);

    const customInput = el("input");
    customInput.type = "number";
    customInput.min = "1";
    customInput.max = "500";
    customInput.value = "10";
    customInput.disabled = true;
    const customField = el("div", "field");
    customField.appendChild(el("label", null, "Custom count"));
    customField.appendChild(customInput);
    presetSelect.addEventListener("change", () => {
      customInput.disabled = presetSelect.value !== "Custom";
    });

    const langSelect = el("select");
    langSelect.style.width = "auto";
    for (const value of LANGUAGES) {
      const option = el("option", null, value);
      option.value = value;
      langSelect.appendChild(option);
    }
    const langField = el("div", "field");
    langField.appendChild(el("label", null, "Language"));
    langField.appendChild(langSelect);

    const runButton = el("button", "btn primary", "Export Transcript");
    const stopBtn = el("button", "btn stop", "Dừng");
    runButton.type = stopBtn.type = "button";

    const row = el("div", "form-row");
    row.appendChild(urlField);
    row.appendChild(modeField);
    row.appendChild(contentField);
    row.appendChild(presetField);
    row.appendChild(customField);
    row.appendChild(langField);
    row.appendChild(runButton);
    row.appendChild(stopBtn);
    form.appendChild(row);
    root.appendChild(form);

    const statusEl = el("div", "muted");
    statusEl.style.margin = "0 0 10px 0";
    root.appendChild(statusEl);
    const resultEl = el("div");
    root.appendChild(resultEl);

    runButton.addEventListener("click", () => {
      const count = presetSelect.value === "Custom"
        ? parseInt(customInput.value, 10) || 10
        : parseInt(presetSelect.value, 10);
      runTool(ctx, "/api/tools/transcript", {
        url: urlInput.value.trim(),
        mode: modeSelect.value,
        content: contentSelect.value,
        top_n: count,
        target_lang: langSelect.value,
      });
    });
    stopBtn.addEventListener("click", () => stopTool(ctx, KIND));

    function renderResult(result) {
      resultEl.textContent = "";
      if (!result) return;

      const panel = el("div", "panel");
      const downloadButton = el("button", "btn export", "Download ZIP");
      downloadButton.type = "button";
      downloadButton.addEventListener("click", () => downloadFile("/api/tools/transcript/download"));
      panel.appendChild(downloadButton);
      if (result.filename) {
        const name = el("span", "muted");
        name.textContent = ` ${result.filename}`;
        panel.appendChild(name);
      }
      resultEl.appendChild(panel);

      const files = result.files || [];
      if (files.length) {
        const tablePanel = el("div", "panel");
        const keys = [...new Set(files.flatMap((file) => Object.keys(file || {})))];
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
        for (const file of files) {
          const tr = el("tr");
          for (const key of keys) {
            const value = file ? file[key] : undefined;
            tr.appendChild(el("td", null, value !== undefined && value !== null ? String(value) : "—"));
          }
          tbody.appendChild(tr);
        }
        table.appendChild(thead);
        table.appendChild(tbody);
        const wrap = el("div", "table-wrap");
        wrap.style.maxHeight = "320px";
        wrap.appendChild(table);
        tablePanel.appendChild(wrap);
        resultEl.appendChild(tablePanel);
      }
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
