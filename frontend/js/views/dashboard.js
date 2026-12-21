// Dashboard tab (spec §6.2 item 1): three stat cards + refresh button.

import { el } from "../util.js";

const CARDS = [
  { key: "sessions", label: "Trend Hunter (số phiên lưu)", color: "#f39c12" },
  { key: "outlier_scans", label: "Outlier Scans", color: "#e84118" },
  { key: "blacklist", label: "Kênh Blacklist", color: "#718093" },
];

export default {
  render(root, ctx) {
    root.appendChild(el("h2", "view-title", "📊 Dashboard & Thống Kê"));

    const grid = el("div", "stat-grid");
    const valueEls = {};
    for (const card of CARDS) {
      const box = el("div", "stat-card");
      box.appendChild(el("div", "label", card.label));
      const value = el("div", "value", "…");
      value.style.color = card.color;
      box.appendChild(value);
      grid.appendChild(box);
      valueEls[card.key] = value;
    }

    const refreshButton = el("button", "btn", "Cập nhật");
    refreshButton.type = "button";
    const statusEl = el("div", "muted");

    async function refresh() {
      refreshButton.disabled = true;
      try {
        const data = await ctx.fetchJson("/api/dashboard");
        for (const card of CARDS) {
          valueEls[card.key].textContent = String(data[card.key] ?? 0);
        }
        statusEl.textContent = "";
      } catch (err) {
        statusEl.textContent = err.message;
        statusEl.style.color = "var(--danger)";
      } finally {
        refreshButton.disabled = false;
      }
    }

    refreshButton.addEventListener("click", refresh);

    const panel = el("div", "panel");
    panel.appendChild(refreshButton);
    panel.appendChild(statusEl);
    root.appendChild(panel);
    root.appendChild(grid);
    refresh();
  },
};
