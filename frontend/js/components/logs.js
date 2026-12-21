// Logs panel: monospace lines colored by level, client-side filter, Clear
// (client view only), auto-scroll when already at the bottom.

import { el } from "../util.js";

export function createLogsPanel() {
  const panel = el("div", "logs-panel");
  const header = el("div", "logs-header");
  const title = el("h3", null, "LOGS");
  const filterInput = el("input");
  filterInput.type = "text";
  filterInput.placeholder = "Lọc log…";
  const clearButton = el("button", "btn small", "Clear");
  clearButton.type = "button";
  header.appendChild(title);
  header.appendChild(filterInput);
  header.appendChild(clearButton);

  const body = el("div", "logs-body");
  panel.appendChild(header);
  panel.appendChild(body);

  let entries = [];
  let renderedSeq = 0;
  let filterText = "";

  function lineMatches(entry) {
    if (!filterText) return true;
    const text = `${entry.timestamp} [${entry.level}] ${entry.message}`.toLowerCase();
    return text.includes(filterText);
  }

  function renderLine(entry) {
    const line = el("div", `log-line ${entry.level || "INFO"}`);
    line.textContent = `${entry.timestamp} [${entry.level}] ${entry.message}`;
    if (!lineMatches(entry)) line.style.display = "none";
    return line;
  }

  function refreshVisibility() {
    const children = body.children;
    for (let index = 0; index < children.length; index += 1) {
      const entry = entries[index];
      if (!entry) continue;
      children[index].style.display = lineMatches(entry) ? "" : "none";
    }
  }

  filterInput.addEventListener("input", () => {
    filterText = filterInput.value.trim().toLowerCase();
    refreshVisibility();
  });

  clearButton.addEventListener("click", () => {
    // Clear the client view only; keep the seq watermark so SSE de-dup stays correct.
    entries = [];
    body.textContent = "";
  });

  function appendEntry(entry) {
    entries.push(entry);
    renderedSeq = Math.max(renderedSeq, entry.seq || 0);
    const atBottom = body.scrollTop + body.clientHeight >= body.scrollHeight - 24;
    body.appendChild(renderLine(entry));
    if (atBottom) body.scrollTop = body.scrollHeight;
  }

  return {
    element: panel,
    // Full replacement (SSE hello).
    sync(newEntries) {
      entries = (newEntries || []).slice();
      body.textContent = "";
      for (const entry of entries) {
        body.appendChild(renderLine(entry));
        renderedSeq = Math.max(renderedSeq, entry.seq || 0);
      }
      body.scrollTop = body.scrollHeight;
    },
    // Incremental (SSE log events); de-duplicates by seq watermark.
    appendNew(newEntries) {
      for (const entry of newEntries || []) {
        if ((entry.seq || 0) <= renderedSeq) continue;
        appendEntry(entry);
      }
    },
  };
}
