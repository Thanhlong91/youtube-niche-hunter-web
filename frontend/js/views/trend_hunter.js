// Trend Hunter view (spec §6.1–6.2 item 2): top bar, filter sidebar,
// results table, live logs, bottom bar, watchlist/restore/cookie modals.
//
// Re-render strategy: top bar, sidebar and the three main sections are built
// ONCE at activation (inputs keep focus/value); state changes update only the
// table (reference-compared), logs (seq-deduped), and the bottom/top bar
// button states.

import { fetchJson, uploadFile, downloadFile } from "../api.js";
import { el, formatCount, formatDate, formatRatio, isBusySession, activeJob } from "../util.js";
import { createChannelTable } from "../components/table.js";
import { createLogsPanel } from "../components/logs.js";
import { handoff } from "../handoff.js";

const FILTER_DEFAULTS = { max_subs: 500000, min_spike: 0, no_shorts: false, active_only: false };

function applyClientFilters(channels, filters) {
  return channels.filter((row) => {
    if (row.scan_status !== "done") return true; // pending/error rows always visible
    if (filters.max_subs && Number(row.subscriber_count) > Number(filters.max_subs)) return false;
    if (filters.min_spike && Number(row.spike_ratio) < Number(filters.min_spike)) return false;
    if (filters.no_shorts && row.has_shorts) return false;
    if (filters.active_only && !row.is_active) return false;
    return true;
  });
}

export default {
  render(root, ctx) {
    const bootstrap = ctx.state.bootstrap || { keyword_options: {}, defaults: {} };
    const options = bootstrap.keyword_options || {};
    const defaults = bootstrap.defaults || {};

    // ── top bar ────────────────────────────────────────────────────────────
    const topbar = el("div");
    const titles = el("div", "titles");
    titles.appendChild(el("h1", null, "YouTube Niche Hunter"));
    titles.appendChild(el("p", null, "Tìm kênh YouTube ngách và kiểm tra động lực tăng trưởng."));

    const keywordInput = el("input");
    keywordInput.type = "text";
    keywordInput.placeholder = "VD: AI finance, faceless history";
    keywordInput.style.maxWidth = "340px";
    const datalist = el("datalist");
    datalist.id = "ynh-keyword-history";
    keywordInput.setAttribute("list", "ynh-keyword-history");

    const watchButton = el("button", "btn", "⭐ Watch List");
    const restoreButton = el("button", "btn restore", "Restore Session");
    const cookieButton = el("button", "btn", "Cookie");
    const stopButton = el("button", "btn stop", "Stop");
    const startButton = el("button", "btn primary", "Start Scan");
    watchButton.type = restoreButton.type = cookieButton.type = stopButton.type = startButton.type = "button";

    // Sidebar toggle — visible only below 1200px (theme.css media query);
    // overlays the sidebar as .mobile-open (spec §6.1).
    const sidebarToggle = el("button", "btn sidebar-toggle", "☰ Bộ lọc");
    sidebarToggle.type = "button";
    sidebarToggle.addEventListener("click", () => {
      const sidebarElement = document.querySelector(".sidebar");
      if (sidebarElement) sidebarElement.classList.toggle("mobile-open");
    });

    topbar.appendChild(titles);
    topbar.appendChild(sidebarToggle);
    topbar.appendChild(keywordInput);
    topbar.appendChild(datalist);
    topbar.appendChild(watchButton);
    topbar.appendChild(restoreButton);
    topbar.appendChild(cookieButton);
    topbar.appendChild(stopButton);
    topbar.appendChild(startButton);
    ctx.setTopbar(topbar);

    // ── sidebar (built once) ───────────────────────────────────────────────
    const sidebar = el("div");

    function selectField(labelText, values, defaultValue) {
      const field = el("div", "field");
      field.appendChild(el("label", null, labelText));
      const select = el("select");
      for (const value of values) {
        const option = el("option", null, value);
        option.value = value;
        if (value === defaultValue) option.selected = true;
        select.appendChild(option);
      }
      field.appendChild(select);
      return { field, select };
    }

    const searchGroup = el("div", "sidebar-group");
    searchGroup.appendChild(el("h3", null, "Search Filters"));
    const duration = selectField(
      "Duration",
      options.duration || [],
      defaults.duration || (options.duration || [])[0],
    );
    const uploadDate = selectField(
      "Upload Date",
      options.upload_date || [],
      defaults.upload_date || (options.upload_date || [])[0],
    );
    searchGroup.appendChild(duration.field);
    searchGroup.appendChild(uploadDate.field);

    const regionGroup = el("div", "sidebar-group");
    regionGroup.appendChild(el("h3", null, "Region and Language"));
    const locale = selectField(
      "Location",
      options.locales || [],
      defaults.locale || (options.locales || [])[0],
    );
    regionGroup.appendChild(locale.field);

    const sortGroup = el("div", "sidebar-group");
    sortGroup.appendChild(el("h3", null, "Sort and Priority"));
    const sortBy = selectField(
      "Sort By",
      options.sort_by || ["Relevance"],
      defaults.sort_by || "Relevance",
    );
    sortGroup.appendChild(sortBy.field);

    sidebar.appendChild(searchGroup);
    sidebar.appendChild(regionGroup);
    sidebar.appendChild(sortGroup);

    const channelGroup = el("div", "sidebar-group");
    channelGroup.appendChild(el("h3", null, "Channel Filters"));
    const filterState = { ...FILTER_DEFAULTS };

    const maxSubsField = el("div", "field");
    maxSubsField.appendChild(el("label", null, "Max Subscribers (0 = No limit)"));
    const maxSubsInput = el("input");
    maxSubsInput.type = "number";
    maxSubsInput.min = "0";
    maxSubsInput.value = String(FILTER_DEFAULTS.max_subs);
    maxSubsField.appendChild(maxSubsInput);

    const minSpikeField = el("div", "field");
    minSpikeField.appendChild(el("label", null, "Min Spike Ratio (0 = No filter)"));
    const minSpikeInput = el("input");
    minSpikeInput.type = "number";
    minSpikeInput.min = "0";
    minSpikeInput.max = "20";
    minSpikeInput.step = "0.1";
    minSpikeInput.value = String(FILTER_DEFAULTS.min_spike);
    minSpikeField.appendChild(minSpikeInput);

    const noShortsField = el("div", "field");
    const noShortsCheck = el("input");
    noShortsCheck.type = "checkbox";
    noShortsField.appendChild(noShortsCheck);
    noShortsField.appendChild(el("label", null, "Exclude channels with Shorts"));
    noShortsField.insertBefore(noShortsCheck, noShortsField.firstChild);

    const activeOnlyField = el("div", "field");
    const activeOnlyCheck = el("input");
    activeOnlyCheck.type = "checkbox";
    activeOnlyField.appendChild(activeOnlyCheck);
    activeOnlyField.appendChild(el("label", null, "Active only (< 30 days)"));
    activeOnlyField.insertBefore(activeOnlyCheck, activeOnlyField.firstChild);

    const applyButton = el("button", "btn small", "Apply Filters");
    const clearFiltersButton = el("button", "btn small", "Clear");
    applyButton.type = clearFiltersButton.type = "button";
    const filterButtons = el("div", "form-row");
    filterButtons.appendChild(applyButton);
    filterButtons.appendChild(clearFiltersButton);

    channelGroup.appendChild(maxSubsField);
    channelGroup.appendChild(minSpikeField);
    channelGroup.appendChild(noShortsField);
    channelGroup.appendChild(activeOnlyField);
    channelGroup.appendChild(filterButtons);
    sidebar.appendChild(channelGroup);
    ctx.setSidebar(sidebar);

    // ── row action menu (right-click + ⋯ button), desktop parity ───────────
    let rowMenu = null;
    let menuAnchorRow = null;

    function closeRowMenu() {
      if (rowMenu) {
        rowMenu.remove();
        rowMenu = null;
      }
      if (menuAnchorRow) {
        menuAnchorRow.classList.remove("context-target");
        menuAnchorRow = null;
      }
    }

    function menuItem(label, onClick, { bold = false } = {}) {
      const button = el("button", bold ? "bold" : null, label);
      button.type = "button";
      button.addEventListener("click", () => {
        closeRowMenu();
        onClick();
      });
      return button;
    }

    function filtersActive() {
      return filterState.max_subs !== FILTER_DEFAULTS.max_subs
        || filterState.min_spike !== FILTER_DEFAULTS.min_spike
        || filterState.no_shorts !== FILTER_DEFAULTS.no_shorts
        || filterState.active_only !== FILTER_DEFAULTS.active_only;
    }

    function openRowMenu(row, anchor, tr) {
      closeRowMenu();
      menuAnchorRow = tr || null;
      rowMenu = el("div", "row-menu");

      if (filtersActive()) {
        rowMenu.appendChild(menuItem("🧹 Xóa toàn bộ lọc", () => clearFiltersButton.click(), { bold: true }));
        rowMenu.appendChild(el("div", "sep"));
      }

      rowMenu.appendChild(menuItem("🔎 Thẩm định độ bão hòa ngách", () => {
        handoff.saturationTarget = row.channel_url || row.channel_id;
        ctx.switchTab("saturation");
      }, { bold: true }));

      rowMenu.appendChild(menuItem("🔮 Phân Tích Keyword (X-Ray)", () => {
        handoff.xrayTarget = row.channel_url || row.channel_id;
        ctx.switchTab("xray");
      }, { bold: true }));

      const views = Array.isArray(row.recent_views) ? row.recent_views : [];
      if (views.length) {
        rowMenu.appendChild(menuItem("📈 Xem Biểu đồ Phong độ", () => openChannelGraph(ctx, row)));
      }
      rowMenu.appendChild(menuItem("⚖ So sánh với kênh khác…", () => openCompareModal(ctx, row)));

      rowMenu.appendChild(el("div", "sep"));
      const channelUrl = row.channel_url
        || (row.channel_id ? `https://www.youtube.com/channel/${row.channel_id}` : "");
      rowMenu.appendChild(menuItem("🔗 Mở kênh trên YouTube", () => {
        if (!channelUrl) {
          ctx.toast("Không có URL kênh.", "warning");
          return;
        }
        window.open(channelUrl, "_blank", "noopener,noreferrer");
      }));
      rowMenu.appendChild(menuItem("📋 Copy tên kênh", () => copyWithToast(ctx, row.channel_name, "Đã copy tên kênh.")));
      rowMenu.appendChild(menuItem("📋 Copy Channel ID", () => copyWithToast(ctx, row.channel_id, "Đã copy Channel ID.")));
      rowMenu.appendChild(menuItem("📋 Copy Channel URL", () => copyWithToast(ctx, channelUrl, "Đã copy Channel URL.")));

      rowMenu.appendChild(el("div", "sep"));
      rowMenu.appendChild(menuItem("⭐ Thêm vào Watchlist", () => runAction(async () => {
        const data = await fetchJson("/api/watchlist", {
          method: "POST",
          body: { channel_id: row.channel_id },
        });
        const name = data.channel_name || row.channel_name || "kênh";
        ctx.toast(`Đã thêm ${name} vào Watchlist.`, "success");
      })));

      rowMenu.appendChild(el("div", "hint", "Chuột phải vào hàng kênh để mở menu này"));
      document.body.appendChild(rowMenu);

      const width = rowMenu.offsetWidth || 264;
      const height = rowMenu.offsetHeight || 360;
      const x = anchor && anchor.x !== undefined ? anchor.x : (anchor ? anchor.left : 0);
      const y = anchor && anchor.y !== undefined ? anchor.y : (anchor ? anchor.bottom + 4 : 0);
      rowMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - width - 8))}px`;
      rowMenu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - height - 8))}px`;
    }

    function onDocumentClick(event) {
      if (rowMenu && rowMenu.contains(event.target)) return;
      closeRowMenu();
    }

    function onDocumentContextMenu(event) {
      if (!rowMenu) return;
      if (rowMenu.contains(event.target)) return;
      if (event.target.closest && event.target.closest("tbody tr")) return; // another row opens its own
      closeRowMenu();
    }

    document.addEventListener("click", onDocumentClick);
    document.addEventListener("contextmenu", onDocumentContextMenu);

    const table = createChannelTable({ onRowMenu: openRowMenu, onRowContextMenu: openRowMenu });
    const logs = createLogsPanel();
    root.appendChild(table.element);
    root.appendChild(logs.element);

    // ── bottom bar ─────────────────────────────────────────────────────────
    const bottombar = el("div");
    const progressWrap = el("div", "progress-wrap");
    const progressOuter = el("div", "progress-outer");
    const progressInner = el("div", "progress-inner");
    progressOuter.appendChild(progressInner);
    const progressText = el("div", "progress-text", "Sẵn sàng.");
    progressWrap.appendChild(progressOuter);
    progressWrap.appendChild(progressText);

    const loadMoreButton = el("button", "btn", "Load More");
    const workersSelect = el("select");
    workersSelect.style.width = "auto";
    for (const value of [1, 2, 3, 4]) {
      const option = el("option", null, String(value));
      option.value = String(value);
      if (value === 2) option.selected = true;
      workersSelect.appendChild(option);
    }
    const deepScanButton = el("button", "btn orange", "Deep Scan");
    const saveButton = el("button", "btn", "Save Session");
    const resetSortButton = el("button", "btn", "Reset Sort");
    const exportCsvButton = el("button", "btn export", "Export CSV");
    const exportXlsxButton = el("button", "btn export", "Export Excel");
    const exportHtmlButton = el("button", "btn report", "Export Report (HTML)");
    for (const button of [loadMoreButton, deepScanButton, saveButton, resetSortButton, exportCsvButton, exportXlsxButton, exportHtmlButton]) {
      button.type = "button";
    }

    bottombar.appendChild(progressWrap);
    bottombar.appendChild(loadMoreButton);
    bottombar.appendChild(workersSelect);
    bottombar.appendChild(deepScanButton);
    bottombar.appendChild(saveButton);
    bottombar.appendChild(resetSortButton);
    bottombar.appendChild(exportCsvButton);
    bottombar.appendChild(exportXlsxButton);
    bottombar.appendChild(exportHtmlButton);
    ctx.setBottombar(bottombar);

    // ── actions ────────────────────────────────────────────────────────────
    function session() {
      return ctx.state.session;
    }

    async function runAction(fn) {
      try {
        await fn();
      } catch (err) {
        ctx.toast(err.message || "Lỗi không xác định.", "error");
      }
    }

    startButton.addEventListener("click", () => runAction(async () => {
      const keywords = keywordInput.value.trim();
      if (!keywords) {
        ctx.toast("Nhập ít nhất một keyword.", "warning");
        return;
      }
      await fetchJson("/api/keyword/search", {
        method: "POST",
        body: {
          keywords,
          duration: duration.select.value,
          upload_date: uploadDate.select.value,
          sort_by: sortBy.select.value,
          locale: locale.select.value,
        },
      });
      await ctx.refreshSession();
    }));

    stopButton.addEventListener("click", () => runAction(async () => {
      const job = activeJob(session());
      if (!job) return;
      await fetchJson(`/api/jobs/${job.job_id}/cancel`, { method: "POST", body: {} });
      await ctx.refreshSession();
    }));

    loadMoreButton.addEventListener("click", () => runAction(async () => {
      await fetchJson("/api/keyword/load-more", { method: "POST", body: {} });
      await ctx.refreshSession();
    }));

    deepScanButton.addEventListener("click", () => runAction(async () => {
      await fetchJson("/api/deep-scan", {
        method: "POST",
        body: { workers: parseInt(workersSelect.value, 10) || 2 },
      });
      await ctx.refreshSession();
    }));

    saveButton.addEventListener("click", () => runAction(async () => {
      await fetchJson("/api/sessions/save", { method: "POST", body: {} });
      ctx.toast("Đã lưu session.", "success");
      await ctx.refreshSession();
    }));

    resetSortButton.addEventListener("click", () => table.resetSort());

    exportCsvButton.addEventListener("click", () => runAction(() => downloadFile("/api/export/csv")));
    exportXlsxButton.addEventListener("click", () => runAction(() => downloadFile("/api/export/xlsx")));
    exportHtmlButton.addEventListener("click", () => runAction(() => downloadFile("/api/export/html")));

    applyButton.addEventListener("click", () => {
      filterState.max_subs = parseInt(maxSubsInput.value, 10) || 0;
      filterState.min_spike = parseFloat(minSpikeInput.value) || 0;
      filterState.no_shorts = noShortsCheck.checked;
      filterState.active_only = activeOnlyCheck.checked;
      refreshTable();
    });

    clearFiltersButton.addEventListener("click", () => {
      Object.assign(filterState, FILTER_DEFAULTS);
      maxSubsInput.value = String(FILTER_DEFAULTS.max_subs);
      minSpikeInput.value = String(FILTER_DEFAULTS.min_spike);
      noShortsCheck.checked = false;
      activeOnlyCheck.checked = false;
      refreshTable();
    });

    // ── modals ─────────────────────────────────────────────────────────────
    watchButton.addEventListener("click", () => openWatchlistModal(ctx));
    restoreButton.addEventListener("click", () => openRestoreModal(ctx));
    cookieButton.addEventListener("click", () => openCookieModal(ctx));

    // ── live updates ───────────────────────────────────────────────────────
    let lastChannelsRef = null;
    let lastLogsRef = null;

    function refreshTable() {
      const current = session();
      if (!current) return;
      table.update(applyClientFilters(current.channels, filterState));
    }

    function updateBars() {
      const current = session();
      if (!current) return;
      const busy = isBusySession(current);
      const job = activeJob(current);
      const pendingCount = current.channels.filter((row) => row.scan_status !== "done").length;
      const doneCount = current.channels.filter((row) => row.scan_status === "done").length;

      startButton.disabled = busy;
      stopButton.disabled = !job;
      loadMoreButton.disabled = busy || !current.has_more;
      deepScanButton.disabled = busy || pendingCount === 0;
      deepScanButton.textContent = pendingCount > 0 ? `Deep Scan (${pendingCount})` : "Deep Scan";
      saveButton.disabled = busy || current.channels.length === 0;
      exportCsvButton.disabled = doneCount === 0;
      exportXlsxButton.disabled = doneCount === 0;
      exportHtmlButton.disabled = doneCount === 0;

      if (job) {
        progressInner.style.width = `${job.progress || 0}%`;
        progressText.textContent = `${job.progress || 0}% — ${job.message || ""}`;
      } else {
        progressInner.style.width = "0%";
        const last = current.last_job;
        progressText.textContent = last && last.state === "done"
          ? "Hoàn tất."
          : last && last.state === "failed"
            ? (last.error || "Job thất bại.")
            : "Sẵn sàng.";
      }
    }

    function updateDatalist() {
      const current = session();
      if (!current) return;
      datalist.textContent = "";
      for (const keyword of current.keyword_history || []) {
        const option = el("option");
        option.value = keyword;
        datalist.appendChild(option);
      }
    }

    const unsubscribe = ctx.onStateChange((state) => {
      const current = state.session;
      if (!current) return;
      if (state.logs !== lastLogsRef) {
        lastLogsRef = state.logs;
        logs.sync(state.logs);
      } else {
        logs.appendNew(state.logs);
      }
      if (current.channels !== lastChannelsRef) {
        lastChannelsRef = current.channels;
        refreshTable();
        updateDatalist();
      }
      updateBars();
    });

    // Initial paint + prefill from restored session.
    const initial = session();
    if (initial) {
      if (!keywordInput.value && initial.current_keyword) {
        keywordInput.value = initial.current_keyword;
      }
      lastChannelsRef = initial.channels;
      lastLogsRef = ctx.state.logs;
      logs.sync(ctx.state.logs);
      refreshTable();
      updateDatalist();
    }
    updateBars();

    // Homepage shortcuts open the existing dialogs once the view is mounted.
    if (handoff.trendHistory) {
      handoff.trendHistory = false;
      openRestoreModal(ctx);
    }
    if (handoff.trendCookie) {
      handoff.trendCookie = false;
      openCookieModal(ctx);
    }

    return () => {
      unsubscribe();
      closeRowMenu();
      document.removeEventListener("click", onDocumentClick);
      document.removeEventListener("contextmenu", onDocumentContextMenu);
    };
  },
};

// ── row menu helpers (desktop parity) ──────────────────────────────────────

// Clipboard works on HTTPS/localhost; over plain HTTP (the current deploy)
// navigator.clipboard is undefined, so fall back to a hidden textarea +
// execCommand("copy"). Both paths report success to the caller.
async function copyText(text) {
  const value = String(text || "");
  if (!value) return false;
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch (err) {
      // fall through to the legacy path
    }
  }
  const area = el("textarea");
  area.value = value;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.top = "-1000px";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch (err) {
    copied = false;
  }
  area.remove();
  return copied;
}

async function copyWithToast(ctx, text, okMessage) {
  if (!text) {
    ctx.toast("Không có dữ liệu để copy.", "warning");
    return;
  }
  const ok = await copyText(text);
  if (ok) ctx.toast(okMessage, "success");
  else ctx.toast("Trình duyệt chặn copy tự động. Hãy bôi đen và copy thủ công.", "warning");
}

// Inline SVG chart of the recent-videos view series (oldest → newest),
// mirroring the desktop ChannelGraphDialog.
function openChannelGraph(ctx, row) {
  const views = (Array.isArray(row.recent_views) ? row.recent_views : [])
    .map((v) => Number(v))
    .filter((v) => Number.isFinite(v));
  if (!views.length) {
    ctx.toast("Chưa có dữ liệu lượt xem gần đây.", "warning");
    return;
  }
  const NS = "http://www.w3.org/2000/svg";
  const W = 720;
  const H = 260;
  const padL = 62;
  const padR = 18;
  const padT = 18;
  const padB = 34;
  const max = Math.max(...views);
  const min = Math.min(...views);
  const span = max - min || 1;
  const xAt = (i) => padL + (views.length === 1 ? 0 : (i * (W - padL - padR)) / (views.length - 1));
  const yAt = (v) => padT + (1 - (v - min) / span) * (H - padT - padB);

  function svg(tag, attrs) {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, String(value));
    return node;
  }

  const chart = svg("svg", {
    viewBox: `0 0 ${W} ${H}`,
    width: "100%",
    height: H,
    role: "img",
    "aria-label": "Biểu đồ lượt xem các video gần nhất",
  });

  // Grid + y labels (max / mid / min).
  for (const [ratio, value] of [[0, max], [0.5, (max + min) / 2], [1, min]]) {
    const y = padT + ratio * (H - padT - padB);
    const line = svg("line", { x1: padL, y1: y, x2: W - padR, y2: y, "stroke-width": 1 });
    line.style.stroke = "var(--border)";
    chart.appendChild(line);
    const label = svg("text", { x: padL - 8, y: y + 4, "text-anchor": "end", "font-size": 11 });
    label.style.fill = "var(--muted)";
    label.textContent = formatCount(value);
    chart.appendChild(label);
  }
  const capLeft = svg("text", { x: padL, y: H - 10, "font-size": 11 });
  const capRight = svg("text", { x: W - padR, y: H - 10, "text-anchor": "end", "font-size": 11 });
  capLeft.style.fill = "var(--muted)";
  capRight.style.fill = "var(--muted)";
  capLeft.textContent = "Video cũ hơn";
  capRight.textContent = `Mới nhất (${views.length} video)`;
  chart.appendChild(capLeft);
  chart.appendChild(capRight);

  const points = views.map((v, i) => `${xAt(i)},${yAt(v)}`).join(" ");
  const polyline = svg("polyline", { points, fill: "none", "stroke-width": 2 });
  polyline.style.stroke = "var(--teal)";
  chart.appendChild(polyline);

  views.forEach((v, i) => {
    const dot = svg("circle", { cx: xAt(i), cy: yAt(v), r: views.length > 30 ? 2 : 3.2 });
    dot.style.fill = "var(--teal-bright)";
    const title = svg("title");
    title.textContent = `Video #${i + 1}: ${formatCount(v)} views`;
    dot.appendChild(title);
    chart.appendChild(dot);
  });

  const body = el("div");
  const sub = el("div", "muted", `${formatCount(row.avg_view_recent10)} view trung bình 10 video gần nhất · ${views.length} video`);
  sub.style.marginBottom = "8px";
  body.appendChild(sub);
  body.appendChild(chart);

  const closeButton = el("button", "btn", "Đóng");
  closeButton.type = "button";
  let modal;
  closeButton.addEventListener("click", () => modal.close());
  modal = ctx.openModal({
    title: `📈 Biểu đồ phong độ — ${row.channel_name || row.channel_id}`,
    body,
    footer: closeButton,
  });
}

function metricRow(label, valueA, valueB, scoreA, scoreB, better = "high") {
  const tr = el("tr");
  tr.appendChild(el("td", null, label));
  const wrap = (value, score, win) => {
    const td = el("td");
    td.textContent = value;
    if (win) {
      td.style.fontWeight = "700";
      td.style.color = better === "low" ? "var(--accent)" : "var(--success)";
    }
    return td;
  };
  const textA = scoreA === null || scoreA === undefined;
  const textB = scoreB === null || scoreB === undefined;
  tr.appendChild(wrap(valueA, scoreA, !textA && !textB && scoreA !== scoreB && (better === "low" ? scoreA < scoreB : scoreA > scoreB)));
  tr.appendChild(wrap(valueB, scoreB, !textA && !textB && scoreA !== scoreB && (better === "low" ? scoreB < scoreA : scoreB > scoreA)));
  return tr;
}

// Pick another scanned channel and compare key metrics side by side
// (adapts the desktop ChannelCompareDialog, which needs 2 selected rows).
function openCompareModal(ctx, row) {
  const session = ctx.state.session;
  const others = ((session && session.channels) || []).filter(
    (item) => item.scan_status === "done" && item.channel_id !== row.channel_id,
  );
  if (!others.length) {
    ctx.toast("Cần ít nhất một kênh khác đã quét xong để so sánh.", "warning");
    return;
  }
  const body = el("div");
  const picker = el("div", "form-row");
  const pickerLabel = el("label", "muted", "So sánh với:");
  const select = el("select");
  for (const item of others) {
    const option = el("option", null, item.channel_name || item.channel_id);
    option.value = item.channel_id;
    select.appendChild(option);
  }
  picker.appendChild(pickerLabel);
  picker.appendChild(select);
  body.appendChild(picker);

  const heading = el("div");
  heading.style.fontWeight = "700";
  heading.style.marginBottom = "8px";
  const table = el("table", "data compare-table");
  const thead = el("thead");
  const headRow = el("tr");
  headRow.appendChild(el("th", null, "Chỉ số"));
  const headA = el("th", null, row.channel_name || row.channel_id);
  const headB = el("th");
  headRow.appendChild(headA);
  headRow.appendChild(headB);
  thead.appendChild(headRow);
  const tbody = el("tbody");
  table.appendChild(thead);
  table.appendChild(tbody);
  body.appendChild(heading);
  body.appendChild(table);

  const ratio = (value, digits) => formatRatio(value, digits);

  function render() {
    const other = others.find((item) => item.channel_id === select.value) || others[0];
    headA.textContent = row.channel_name || row.channel_id;
    headB.textContent = other.channel_name || other.channel_id;
    heading.textContent = `📊 ${row.channel_name || row.channel_id}  vs  ${other.channel_name || other.channel_id}`;
    tbody.textContent = "";
    const rows = [
      ["Subscribers", formatCount(row.subscriber_count), formatCount(other.subscriber_count), Number(row.subscriber_count) || 0, Number(other.subscriber_count) || 0, "high"],
      ["Total View", formatCount(row.total_view), formatCount(other.total_view), Number(row.total_view) || 0, Number(other.total_view) || 0, "high"],
      ["🔥 Spike Ratio", ratio(row.spike_ratio, 2), ratio(other.spike_ratio, 2), Number(row.spike_ratio) || 0, Number(other.spike_ratio) || 0, "high"],
      ["View / Sub", ratio(row.view_per_sub, 3), ratio(other.view_per_sub, 3), Number(row.view_per_sub) || 0, Number(other.view_per_sub) || 0, "high"],
      ["Tuổi kênh (ngày)", formatCount(row.channel_age_days), formatCount(other.channel_age_days), Number(row.channel_age_days) || 0, Number(other.channel_age_days) || 0, "low"],
      ["Tổng video", formatCount(row.total_videos), formatCount(other.total_videos), Number(row.total_videos) || 0, Number(other.total_videos) || 0, "high"],
      ["Avg Length (phút)", ratio(row.avg_video_length_min, 1), ratio(other.avg_video_length_min, 1), Number(row.avg_video_length_min) || 0, Number(other.avg_video_length_min) || 0, "high"],
      ["Có Shorts", row.has_shorts ? "Yes" : "No", other.has_shorts ? "Yes" : "No", null, null, "high"],
      ["Upload cuối", formatDate(row.last_video_date), formatDate(other.last_video_date), null, null, "low"],
      ["🏆 Niche Score", row.niche_score === null || row.niche_score === undefined ? "—" : String(Math.round(row.niche_score)), other.niche_score === null || other.niche_score === undefined ? "—" : String(Math.round(other.niche_score)), row.niche_score === null || row.niche_score === undefined ? null : Number(row.niche_score), other.niche_score === null || other.niche_score === undefined ? null : Number(other.niche_score), "high"],
    ];
    for (const [label, va, vb, sa, sb, better] of rows) {
      tbody.appendChild(metricRow(label, va, vb, sa, sb, better));
    }
  }

  select.addEventListener("change", render);
  render();

  const closeButton = el("button", "btn", "Đóng");
  closeButton.type = "button";
  let modal;
  closeButton.addEventListener("click", () => modal.close());
  modal = ctx.openModal({ title: "⚖ So sánh kênh", body, footer: closeButton });
}

function normalizeChannelId(input) {
  const text = String(input || "").trim();
  if (!text) return "";
  // Accept a raw ID or a pasted URL containing /channel/<id>.
  const match = text.match(/UC[\w-]{22}/);
  return match ? match[0] : text;
}

// ── modals ──────────────────────────────────────────────────────────────────

function openWatchlistModal(ctx) {
  const container = el("div");
  const searchInput = el("input");
  searchInput.type = "text";
  searchInput.placeholder = "Tìm kênh…";
  const countLabel = el("div", "muted");
  const listContainer = el("div");

  const addRow = el("div", "form-row");
  const addInput = el("input");
  addInput.type = "text";
  addInput.placeholder = "Channel ID (UC…) hoặc URL /channel/…";
  const addButton = el("button", "btn small primary", "Thêm");
  addButton.type = "button";
  addRow.appendChild(addInput);
  addRow.appendChild(addButton);
  const addHint = el("div", "muted", "Thêm được kênh bất kỳ chưa có trong kết quả — app tự lấy tên và số liệu từ trang kênh. Hoặc chuột phải một hàng kênh → ⭐ Thêm vào Watchlist.");
  addHint.style.fontSize = "11px";
  addHint.style.marginBottom = "8px";

  container.appendChild(searchInput);
  container.appendChild(countLabel);
  container.appendChild(listContainer);
  container.appendChild(addHint);
  container.appendChild(addRow);

  let channels = [];

  function renderList() {
    listContainer.textContent = "";
    const needle = searchInput.value.trim().toLowerCase();
    const visible = channels.filter((row) =>
      !needle || `${row.channel_name} ${row.channel_id} ${row.channel_url}`.toLowerCase().includes(needle),
    );
    countLabel.textContent = `${channels.length} kênh trong watchlist`;
    if (!visible.length) {
      listContainer.appendChild(el("div", "empty-note", "Watchlist đang trống."));
      return;
    }
    for (const row of visible) {
      const item = el("div", "form-row");
      const info = el("div");
      info.style.flex = "1";
      info.appendChild(el("div", null, row.channel_name || row.channel_id));
      const url = el("div", "muted");
      url.textContent = row.channel_url || "";
      info.appendChild(url);
      const removeButton = el("button", "btn small danger", "Xóa");
      removeButton.type = "button";
      removeButton.addEventListener("click", async () => {
        try {
          await ctx.fetchJson(`/api/watchlist/${encodeURIComponent(row.channel_id)}`, { method: "DELETE" });
          await refresh();
        } catch (err) {
          ctx.toast(err.message, "error");
        }
      });
      item.appendChild(info);
      item.appendChild(removeButton);
      listContainer.appendChild(item);
    }
  }

  async function refresh() {
    const data = await ctx.fetchJson("/api/watchlist");
    channels = data.channels || [];
    renderList();
  }

  searchInput.addEventListener("input", renderList);
  async function addChannel() {
    const channelId = normalizeChannelId(addInput.value);
    if (!channelId) {
      ctx.toast("Nhập Channel ID hoặc URL kênh trước đã.", "warning");
      return;
    }
    addButton.disabled = true;
    const originalLabel = addButton.textContent;
    addButton.textContent = "Đang lấy thông tin…";
    try {
      const data = await ctx.fetchJson("/api/watchlist", { method: "POST", body: { channel_id: channelId } });
      addInput.value = "";
      const name = data.channel_name || channelId;
      ctx.toast(`Đã thêm ${name} vào watchlist.`, "success");
      await refresh();
    } catch (err) {
      ctx.toast(err.message, "error");
    } finally {
      addButton.disabled = false;
      addButton.textContent = originalLabel;
    }
  }

  addButton.addEventListener("click", addChannel);
  addInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addChannel();
    }
  });

  const closeButton = el("button", "btn", "Đóng");
  closeButton.type = "button";
  let modal;
  closeButton.addEventListener("click", () => modal.close());
  modal = ctx.openModal({ title: "⭐ Watch List", body: container, footer: closeButton });
  refresh().catch((err) => ctx.toast(err.message, "error"));
}

function openRestoreModal(ctx) {
  const container = el("div");
  const listContainer = el("div");
  container.appendChild(listContainer);
  let modal;

  async function refresh() {
    listContainer.textContent = "";
    let data;
    try {
      data = await ctx.fetchJson("/api/sessions");
    } catch (err) {
      ctx.toast(err.message, "error");
      return;
    }
    const sessions = data.sessions || [];
    if (!sessions.length) {
      listContainer.appendChild(el("div", "empty-note", "Chưa có session đã lưu."));
      return;
    }
    for (const item of sessions) {
      const row = el("div", "form-row");
      const info = el("div");
      info.style.flex = "1";
      info.textContent = `#${item.id} — ${item.keyword || ""} — ${item.scanned_at || ""} (${item.row_count || 0} kênh)`;
      const restoreBtn = el("button", "btn small restore", "Restore");
      const deleteBtn = el("button", "btn small danger", "Delete");
      restoreBtn.type = deleteBtn.type = "button";
      restoreBtn.addEventListener("click", async () => {
        try {
          await ctx.fetchJson("/api/sessions/restore", { method: "POST", body: { session_id: item.id } });
          ctx.toast("Đã phục hồi session.", "success");
          await ctx.refreshSession();
          modal.close();
        } catch (err) {
          ctx.toast(err.message, "error");
        }
      });
      deleteBtn.addEventListener("click", async () => {
        try {
          await ctx.fetchJson(`/api/sessions/${item.id}`, { method: "DELETE" });
          await refresh();
        } catch (err) {
          ctx.toast(err.message, "error");
        }
      });
      row.appendChild(info);
      row.appendChild(restoreBtn);
      row.appendChild(deleteBtn);
      listContainer.appendChild(row);
    }
  }

  const closeButton = el("button", "btn", "Đóng");
  closeButton.type = "button";
  closeButton.addEventListener("click", () => modal.close());
  modal = ctx.openModal({ title: "Restore Session", body: container, footer: closeButton });
  refresh().catch((err) => ctx.toast(err.message, "error"));
}

function openCookieModal(ctx) {
  const container = el("div");
  const statusLabel = el("div", "muted");
  const fileInput = el("input");
  fileInput.type = "file";
  fileInput.accept = ".txt";
  const uploadButton = el("button", "btn small primary", "Upload cookie");
  const removeButton = el("button", "btn small danger", "Remove cookie");
  uploadButton.type = removeButton.type = "button";
  const row = el("div", "form-row");
  row.appendChild(uploadButton);
  row.appendChild(removeButton);
  container.appendChild(statusLabel);
  container.appendChild(fileInput);
  container.appendChild(row);

  function updateStatus() {
    const current = ctx.state.session;
    statusLabel.textContent = current && current.cookie_uploaded
      ? "Đã upload cookie cho phiên này (sẽ tự xóa khi job liên quan kết thúc)."
      : "Chưa upload cookie. Cookie chỉ dùng trong phiên hiện tại.";
  }

  uploadButton.addEventListener("click", async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      ctx.toast("Chọn file cookie (.txt) trước đã.", "warning");
      return;
    }
    try {
      await uploadFile("/api/cookies", file);
      fileInput.value = "";
      ctx.toast("Đã upload cookie.", "success");
      await ctx.refreshSession();
    } catch (err) {
      ctx.toast(err.message, "error");
    }
    updateStatus();
  });

  removeButton.addEventListener("click", async () => {
    try {
      await ctx.fetchJson("/api/cookies", { method: "DELETE" });
      ctx.toast("Đã xóa cookie.", "success");
      await ctx.refreshSession();
    } catch (err) {
      ctx.toast(err.message, "error");
    }
    updateStatus();
  });

  const closeButton = el("button", "btn", "Đóng");
  closeButton.type = "button";
  let modal;
  closeButton.addEventListener("click", () => modal.close());
  modal = ctx.openModal({ title: "Cookie YouTube", body: container, footer: closeButton });
  updateStatus();
}
