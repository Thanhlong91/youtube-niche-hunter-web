// Channel results table: sortable headers, lazy thumbnails, spike-based row
// colors, status column, and a per-row ⋯ action menu. All dynamic text via
// textContent (XSS rule, spec §7).

import { el, formatCount, formatDate } from "../util.js";

const COLUMNS = [
  { key: "stt", label: "STT", numeric: true },
  { key: "thumb", label: "Thumb", numeric: false },
  { key: "channel_name", label: "Channel", numeric: false },
  { key: "trigger_video_title", label: "Video Title", numeric: false },
  { key: "channel_age_days", label: "Age (days)", numeric: true },
  { key: "subscriber_count", label: "Subscribers", numeric: true },
  { key: "total_view", label: "Total View", numeric: true },
  { key: "avg_view_long", label: "Avg View (Long)", numeric: true },
  { key: "spike_ratio", label: "Spike Ratio", numeric: true },
  { key: "niche_score", label: "Niche Score", numeric: true },
  { key: "has_shorts", label: "Has Shorts", numeric: false },
  { key: "last_video_date", label: "Last Upload", numeric: false },
  { key: "avg_video_length_min", label: "Avg Length (min)", numeric: true },
  { key: "view_per_sub", label: "View/Sub", numeric: true },
  { key: "channel_url", label: "Channel URL", numeric: false },
  { key: "scan_status", label: "Status", numeric: false },
];

function isNumericColumn(key) {
  const column = COLUMNS.find((item) => item.key === key);
  return Boolean(column && column.numeric);
}

function safeHttpUrl(value) {
  const url = String(value || "");
  return url.startsWith("http://") || url.startsWith("https://") ? url : null;
}

function rowClass(row) {
  if (row.scan_status !== "done") return "";
  if (!row.is_active) return "row-inactive";
  if (Number(row.spike_ratio) >= 1.5) return "row-high";
  if (Number(row.spike_ratio) >= 1.0) return "row-med";
  return "";
}

export function createChannelTable({ onRowMenu, onRowContextMenu } = {}) {
  const wrap = el("div", "table-wrap");
  const table = el("table", "data");
  const thead = el("thead");
  const tbody = el("tbody");
  table.appendChild(thead);
  table.appendChild(tbody);
  wrap.appendChild(table);

  let rows = [];
  let sortKey = null;
  let sortDir = "asc";

  function buildHeader() {
    thead.textContent = "";
    const headRow = el("tr");
    for (const column of COLUMNS) {
      const th = el("th");
      th.textContent = column.label + (sortKey === column.key ? (sortDir === "asc" ? " ▲" : " ▼") : "");
      if (sortKey === column.key) th.classList.add("sorted");
      th.addEventListener("click", () => {
        if (sortKey === column.key) {
          sortDir = sortDir === "asc" ? "desc" : "asc";
        } else {
          sortKey = column.key;
          sortDir = "asc";
        }
        renderRows();
      });
      headRow.appendChild(th);
    }
    headRow.appendChild(el("th")); // ⋯ menu column
    thead.appendChild(headRow);
  }

  function cellContent(row, key, index) {
    const pending = row.scan_status !== "done";
    switch (key) {
      case "stt":
        return el("td", null, index + 1);
      case "thumb": {
        const td = el("td");
        const url = safeHttpUrl(row.trigger_video_thumb);
        if (url) {
          const img = el("img", "thumb");
          img.loading = "lazy";
          img.alt = "";
          img.addEventListener("error", () => img.remove());
          img.src = url;
          td.appendChild(img);
        }
        return td;
      }
      case "channel_name":
        return el("td", null, row.channel_name || "—");
      case "trigger_video_title":
        return el("td", null, row.trigger_video_title || "—");
      case "channel_age_days":
        return el("td", null, pending ? "—" : formatCount(row.channel_age_days));
      case "subscriber_count":
        return el("td", null, pending ? "—" : formatCount(row.subscriber_count));
      case "total_view":
        return el("td", null, pending ? "—" : formatCount(row.total_view));
      case "avg_view_long":
        return el("td", null, pending ? "—" : formatCount(row.avg_view_long));
      case "spike_ratio":
        return el("td", null, pending ? "—" : formatRatioSafe(row.spike_ratio));
      case "niche_score": {
        const td = el("td");
        if (pending || row.niche_score === null || row.niche_score === undefined) {
          td.textContent = "—";
          return td;
        }
        const box = el("div", "score-cell");
        const bar = el("div", "score-bar");
        const fill = el("div");
        fill.style.width = `${Math.max(0, Math.min(100, Number(row.niche_score)))}%`;
        bar.appendChild(fill);
        box.appendChild(bar);
        box.appendChild(el("span", null, Math.round(Number(row.niche_score))));
        td.appendChild(box);
        return td;
      }
      case "has_shorts":
        return el("td", null, pending ? "—" : (row.has_shorts ? "Yes" : "No"));
      case "last_video_date":
        return el("td", null, pending ? "—" : formatDate(row.last_video_date));
      case "avg_video_length_min":
        return el("td", null, pending ? "—" : formatRatioSafe(row.avg_video_length_min, 1));
      case "view_per_sub":
        return el("td", null, pending ? "—" : formatRatioSafe(row.view_per_sub, 2));
      case "channel_url": {
        const td = el("td");
        const url = safeHttpUrl(row.channel_url);
        if (url) {
          const link = el("a", null, "Mở kênh");
          link.href = url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          td.appendChild(link);
        } else {
          td.textContent = "—";
        }
        return td;
      }
      case "scan_status": {
        if (row.scan_status === "done") return el("td", null, "Xong");
        if (row.scan_status === "error") {
          const td = el("td", null, row.error_message || "Lỗi");
          td.style.color = "var(--danger)";
          return td;
        }
        const td = el("td", "muted", "Chờ quét");
        return td;
      }
      default:
        return el("td");
    }
  }

  function formatRatioSafe(value, digits = 2) {
    if (value === null || value === undefined || value === "") return "—";
    const n = Number(value);
    return Number.isFinite(n) ? n.toFixed(digits) : "—";
  }

  function sortRows(list) {
    if (!sortKey) return list.slice();
    const numeric = isNumericColumn(sortKey);
    const direction = sortDir === "asc" ? 1 : -1;
    return list
      .map((row, index) => ({ row, index }))
      .sort((a, b) => {
        const av = a.row[sortKey];
        const bv = b.row[sortKey];
        const aNull = av === null || av === undefined || av === "";
        const bNull = bv === null || bv === undefined || bv === "";
        if (aNull && bNull) return a.index - b.index;
        if (aNull) return 1;
        if (bNull) return -1;
        let result;
        if (numeric) {
          result = Number(av) - Number(bv);
        } else {
          result = String(av).localeCompare(String(bv), "vi");
        }
        if (result === 0) return a.index - b.index;
        return result * direction;
      })
      .map((item) => item.row);
  }

  function renderRows() {
    buildHeader();
    tbody.textContent = "";
    const sorted = sortRows(rows);
    sorted.forEach((row, index) => {
      const tr = el("tr", rowClass(row));
      for (const column of COLUMNS) {
        tr.appendChild(cellContent(row, column.key, index));
      }
      const menuTd = el("td");
      const menuButton = el("button", "row-menu-button", "⋯");
      menuButton.type = "button";
      menuButton.setAttribute("aria-label", "Hành động");
      menuButton.addEventListener("click", (event) => {
        event.stopPropagation();
        if (onRowMenu) onRowMenu(row, menuButton.getBoundingClientRect(), tr);
      });
      menuTd.appendChild(menuButton);
      tr.appendChild(menuTd);
      // Desktop parity: right-clicking a row opens the same action menu.
      tr.addEventListener("contextmenu", (event) => {
        if (!onRowContextMenu) return;
        event.preventDefault();
        tbody.querySelectorAll("tr.context-target").forEach((node) => node.classList.remove("context-target"));
        tr.classList.add("context-target");
        onRowContextMenu(row, { x: event.clientX, y: event.clientY }, tr);
      });
      tbody.appendChild(tr);
    });
    if (!sorted.length) {
      const tr = el("tr");
      const td = el("td", "empty-note", "Chưa có kết quả.");
      td.colSpan = COLUMNS.length + 1;
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
  }

  renderRows();

  return {
    element: wrap,
    update(newRows) {
      rows = newRows || [];
      renderRows();
    },
    resetSort() {
      sortKey = null;
      sortDir = "asc";
      renderRows();
    },
  };
}
