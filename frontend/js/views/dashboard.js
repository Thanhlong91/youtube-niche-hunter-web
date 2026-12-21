// Workspace home (approved concept 2026-12-21): hero, six research-tool
// cards, featured downloader, real workspace stats, and continue-work entries
// for saved Trend sessions and Outlier scans. All DOM is built with
// createElement/textContent — no innerHTML.

import { el, formatRatio } from "../util.js";
import { handoff } from "../handoff.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const ICONS = {
  trend: [
    ["circle", { cx: "10.8", cy: "10.8", r: "6.3" }],
    ["path", { d: "m16 16 4.3 4.3M8.5 10.8h4.6M10.8 8.5v4.6" }],
  ],
  outlier: [
    ["path", { d: "M12 3.5 14.2 8l5 .7-3.6 3.5.9 5-4.5-2.4-4.5 2.4.9-5-3.6-3.5 5-.7L12 3.5Z" }],
    ["path", { d: "M18.5 17.5 20 19m-1-5a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" }],
  ],
  xray: [
    ["circle", { cx: "10.5", cy: "10.5", r: "6.5" }],
    ["path", { d: "m15.5 15.5 4 4M8 10.5h5M10.5 8v5" }],
  ],
  saturation: [
    ["path", { d: "M4 5.5h16v13H4zM8 3v5m8-5v5M4 9h16M8 13h3m-3 3h6" }],
  ],
  monetization: [
    ["path", { d: "M5 4.5h14v15H5zM8 8h8M8 11.5h8M8 15h5" }],
    ["path", { d: "m15 16 1.5 1.5L20 14" }],
  ],
  transcript: [
    ["path", { d: "M6 3.5h8l4 4v13H6zM14 3.5v4h4M9 12h6m-6 3h6" }],
  ],
  download: [
    ["rect", { x: "3.5", y: "5", width: "17", height: "14", rx: "2" }],
    ["path", { d: "m10 9 5 3-5 3V9Z" }],
  ],
  clock: [
    ["circle", { cx: "12", cy: "12", r: "8.5" }],
    ["path", { d: "M12 7v5l3 2" }],
  ],
};

const ARROW_ICON = [["path", { d: "M3.5 10h12m-5-5 5 5-5 5" }]];

const TOOLS = [
  {
    id: "trend",
    title: "Trend Hunter",
    category: "Tìm kiếm",
    description: "Tìm video và kênh đang lên theo từ khóa, bộ lọc và khu vực.",
    icon: ICONS.trend,
  },
  {
    id: "outlier",
    title: "Outlier Hunter",
    category: "Phân tích",
    description: "Phát hiện video có lượt xem vượt xa mức trung bình của kênh.",
    icon: ICONS.outlier,
  },
  {
    id: "xray",
    title: "Keyword X-Ray",
    category: "Từ khóa",
    description: "Đào sâu nhu cầu tìm kiếm và gợi ý hướng nội dung tiềm năng.",
    icon: ICONS.xray,
  },
  {
    id: "saturation",
    title: "Standalone Saturation",
    category: "Cơ hội",
    description: "Đánh giá độ bão hòa và mức cạnh tranh của một chủ đề.",
    icon: ICONS.saturation,
  },
  {
    id: "monetization",
    title: "Kiểm Tra Kiếm Tiền",
    category: "Kênh",
    description: "Kiểm tra tín hiệu và trạng thái kiếm tiền của một kênh.",
    icon: ICONS.monetization,
  },
  {
    id: "transcript",
    title: "Transcript Export",
    category: "Tư liệu",
    description: "Thu thập và xuất transcript để nghiên cứu nội dung video.",
    icon: ICONS.transcript,
  },
];

const FEATURED = {
  id: "download",
  title: "Tải Video",
  category: "Media · công cụ tiện ích",
  description: "Tải video hoặc âm thanh từ YouTube và các nền tảng được hỗ trợ.",
  icon: ICONS.download,
};

const STAT_DEFS = [
  { key: "sessions", label: "Phiên nghiên cứu đã lưu" },
  { key: "outlier_scans", label: "Lượt quét outlier" },
  { key: "blacklist", label: "Kênh trong blacklist" },
];

const GUIDE_ENTRIES = [
  {
    title: "Trend Hunter:",
    text: "nhập từ khóa, chọn bộ lọc ở cột trái rồi bấm Start Scan. Bấm Save Session để lưu kết quả vào lịch sử.",
  },
  {
    title: "Outlier Hunter:",
    text: "dán seed channel, đặt outlier ratio rồi bấm Bắt Đầu Quét. Kết quả được lưu vào Lịch sử Outlier.",
  },
  {
    title: "Công cụ phân tích:",
    text: "mở Keyword X-Ray, Standalone Saturation, Kiểm Tra Kiếm Tiền hoặc Transcript Export từ trang chủ; Trend Hunter và Outlier cũng có nút chuyển nhanh sang X-Ray/Saturation.",
  },
  {
    title: "Tải Video:",
    text: "dán liên kết video, chọn định dạng và chất lượng rồi bấm tải; tiến độ hiển thị ngay trong công cụ.",
  },
];

const HELP_ENTRIES = [
  {
    title: "Khôi phục phiên:",
    text: "bấm Khôi phục ở mục Tiếp tục công việc hoặc mở Trend Hunter → Restore Session. Không thể khôi phục khi đang có tác vụ chạy.",
  },
  {
    title: "Tác vụ chạy mãi:",
    text: "bấm Stop ở thanh công cụ tương ứng rồi thử lại; trạng thái phiên nằm ở góc phải tiêu đề.",
  },
  {
    title: "Cookie:",
    text: "bấm Cookie & phiên để tải lên cookie YouTube cho phiên hiện tại; cookie sẽ tự xóa khi tác vụ liên quan kết thúc.",
  },
  {
    title: "Tải Video:",
    text: "nếu công cụ báo thiếu ffmpeg, hãy thử lại sau khi máy chủ khởi động xong hoặc kiểm tra lại kết nối.",
  },
];

function icon(shapes, viewBox = "0 0 24 24") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", viewBox);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (const [tag, attrs] of shapes) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    svg.appendChild(node);
  }
  return svg;
}

function openButton() {
  const button = el("button", "open");
  button.type = "button";
  button.appendChild(document.createTextNode("Mở công cụ"));
  button.appendChild(icon(ARROW_ICON, "0 0 20 20"));
  return button;
}

function wireEntry(card, button, ctx, tabId) {
  const go = () => ctx.switchTab(tabId);
  button.addEventListener("click", go);
  // Clicking the card body (not its interactive controls) opens it too.
  card.addEventListener("click", (event) => {
    if (event.target && typeof event.target.closest === "function"
      && event.target.closest("button, a")) return;
    go();
  });
}

function buildWelcome() {
  const section = el("section", "home-welcome");
  const copy = el("div");
  const eyebrow = el("div", "home-eyebrow");
  eyebrow.appendChild(el("span"));
  eyebrow.appendChild(document.createTextNode("WORKSPACE"));
  copy.appendChild(eyebrow);
  copy.appendChild(el("h1", null, "Bắt đầu nghiên cứu kênh YouTube"));
  copy.appendChild(el("p", "home-lead", "Chọn công cụ phù hợp với việc bạn muốn làm hôm nay."));

  const note = el("div", "welcome-note");
  note.appendChild(el("b", null, "Mẹo nhanh"));
  note.appendChild(document.createTextNode(
    "Bắt đầu bằng Trend Hunter để tìm kênh theo chủ đề, rồi dùng Outlier Hunter để lọc video tăng trưởng bất thường.",
  ));
  section.appendChild(copy);
  section.appendChild(note);
  return section;
}

function buildToolCard(tool, ctx) {
  const card = el("article", "tool");
  card.dataset.tool = tool.id;
  const top = el("div", "tool-top");
  const iconBox = el("span", "icon");
  iconBox.appendChild(icon(tool.icon));
  top.appendChild(iconBox);
  top.appendChild(el("span", "category", tool.category));
  const title = el("h3", null, tool.title);
  title.id = `home-tool-title-${tool.id}`;
  card.setAttribute("aria-labelledby", title.id);
  const button = openButton();
  wireEntry(card, button, ctx, tool.id);
  card.appendChild(top);
  card.appendChild(title);
  card.appendChild(el("p", null, tool.description));
  card.appendChild(button);
  return { card, button };
}

function buildToolsSection(ctx) {
  const section = el("section");
  section.setAttribute("aria-labelledby", "home-tools-title");
  const head = el("div", "section-head");
  const headCopy = el("div");
  const title = el("h2", null, "Công cụ nghiên cứu");
  title.id = "home-tools-title";
  headCopy.appendChild(title);
  headCopy.appendChild(el("p", null, "Chọn một công cụ để bắt đầu làm việc."));
  const allButton = el("button", "shortcut", "Tất cả công cụ →");
  allButton.type = "button";
  head.appendChild(headCopy);
  head.appendChild(allButton);

  const grid = el("div", "home-grid");
  let firstButton = null;
  for (const tool of TOOLS) {
    const entry = buildToolCard(tool, ctx);
    if (!firstButton) firstButton = entry.button;
    grid.appendChild(entry.card);
  }
  allButton.addEventListener("click", () => {
    if (firstButton) firstButton.focus();
  });

  const featured = el("article", "featured");
  featured.dataset.tool = FEATURED.id;
  const featuredIcon = el("span", "icon");
  featuredIcon.appendChild(icon(FEATURED.icon));
  const featuredCopy = el("div", "featured-copy");
  featuredCopy.appendChild(el("span", "category", FEATURED.category));
  featuredCopy.appendChild(el("h3", null, FEATURED.title));
  featuredCopy.appendChild(el("p", null, FEATURED.description));
  const featuredButton = openButton();
  wireEntry(featured, featuredButton, ctx, FEATURED.id);
  featured.appendChild(featuredIcon);
  featured.appendChild(featuredCopy);
  featured.appendChild(featuredButton);

  section.appendChild(head);
  section.appendChild(grid);
  section.appendChild(featured);
  return section;
}

function buildStatsCard() {
  const card = el("div", "lower-card");
  const titleRow = el("div", "lower-title");
  titleRow.appendChild(el("h3", null, "Tổng quan workspace"));
  const refreshButton = el("button", null, "Cập nhật ↻");
  refreshButton.type = "button";
  refreshButton.setAttribute("aria-label", "Cập nhật số liệu workspace");
  titleRow.appendChild(refreshButton);

  const stats = el("div", "stats");
  const values = {};
  for (const def of STAT_DEFS) {
    const stat = el("div", "stat");
    const strong = el("strong", null, "…");
    values[def.key] = strong;
    stat.appendChild(strong);
    stat.appendChild(el("span", null, def.label));
    stats.appendChild(stat);
  }
  const errorEl = el("div", "home-error");
  errorEl.hidden = true;

  card.appendChild(titleRow);
  card.appendChild(stats);
  card.appendChild(errorEl);
  return { card, refreshButton, values, errorEl };
}

function buildRecentCard(ctx) {
  const card = el("div", "lower-card");
  const titleRow = el("div", "lower-title");
  titleRow.appendChild(el("h3", null, "Tiếp tục công việc"));
  const historyButton = el("button", null, "Mở lịch sử →");
  historyButton.type = "button";
  historyButton.addEventListener("click", () => {
    handoff.trendHistory = true;
    ctx.switchTab("trend");
  });
  titleRow.appendChild(historyButton);
  const body = el("div", "recent-body");
  card.appendChild(titleRow);
  card.appendChild(body);
  return { card, body };
}

function formatHomeTime(value) {
  const raw = String(value || "").trim();
  return raw ? raw.slice(0, 16) : "—";
}

function ratioLabel(value) {
  if (value === null || value === undefined || value === "") return "—";
  return `${formatRatio(value, 1)}x`;
}

function buildRecentItems(data, limit = 3) {
  const sessions = data && Array.isArray(data.recent_sessions) ? data.recent_sessions : [];
  const scans = data && Array.isArray(data.recent_outlier_scans) ? data.recent_outlier_scans : [];
  const items = [
    ...sessions.map((row) => ({
      type: "session",
      id: row.id,
      title: row.keyword || "(không có từ khóa)",
      meta: `${Number(row.row_count) || 0} kênh · ${formatHomeTime(row.scanned_at)}`,
      sortKey: String(row.scanned_at || ""),
    })),
    ...scans.map((scan) => ({
      type: "outlier",
      id: scan.id,
      title: `Quét Outlier #${scan.id}`,
      meta: `${Number(scan.row_count) || 0} video · ratio ${ratioLabel(scan.min_ratio)} · ${formatHomeTime(scan.scanned_at)}`,
      sortKey: String(scan.scanned_at || ""),
    })),
  ];
  items.sort((a, b) => {
    if (a.sortKey !== b.sortKey) return a.sortKey < b.sortKey ? 1 : -1;
    const idDiff = (Number(b.id) || 0) - (Number(a.id) || 0);
    if (idDiff !== 0) return idDiff;
    if (a.type === b.type) return 0;
    return a.type === "session" ? -1 : 1;
  });
  return items.slice(0, limit);
}

function renderRecentEmpty(body, text) {
  body.textContent = "";
  const box = el("div", "recent-empty");
  const iconBox = el("span", "recent-icon");
  iconBox.appendChild(icon(ICONS.clock));
  box.appendChild(iconBox);
  box.appendChild(el("span", null, text));
  body.appendChild(box);
}

function buildRecentRow(ctx, item) {
  const row = el("div", "recent-item");
  const iconBox = el("span", "recent-item-icon");
  iconBox.appendChild(icon(item.type === "outlier" ? ICONS.outlier : ICONS.trend));
  const copy = el("div", "recent-item-copy");
  copy.appendChild(el("div", "recent-item-title", item.title));
  copy.appendChild(el("div", "recent-item-meta", item.meta));
  row.appendChild(iconBox);
  row.appendChild(copy);

  if (item.type === "session") {
    const action = el("button", "btn small restore recent-action", "Khôi phục");
    action.type = "button";
    action.addEventListener("click", async () => {
      if (action.disabled) return;
      action.disabled = true;
      action.textContent = "Đang khôi phục…";
      try {
        await ctx.fetchJson("/api/sessions/restore", {
          method: "POST",
          body: { session_id: item.id },
        });
        await ctx.refreshSession();
        ctx.toast("Đã phục hồi phiên nghiên cứu.", "success");
        ctx.switchTab("trend");
      } catch (err) {
        ctx.toast(err.message, "error");
        action.disabled = false;
        action.textContent = "Khôi phục";
      }
    });
    row.appendChild(action);
  } else {
    const action = el("button", "btn small restore recent-action", "Mở");
    action.type = "button";
    action.addEventListener("click", () => {
      handoff.outlierScanId = item.id;
      ctx.switchTab("outlier");
    });
    row.appendChild(action);
  }
  return row;
}

function renderRecent(body, items, ctx) {
  body.textContent = "";
  const list = el("div", "recent-list");
  for (const item of items) list.appendChild(buildRecentRow(ctx, item));
  body.appendChild(list);
}

function buildFooter(ctx) {
  const footer = el("footer", "home-footer");
  footer.appendChild(el("span", null, "YouTube Niche Hunter · Công cụ nghiên cứu nội dung"));
  const nav = el("nav", "home-footer-links");
  nav.setAttribute("aria-label", "Liên kết");

  const guide = el("button", null, "Hướng dẫn");
  guide.type = "button";
  guide.addEventListener("click", () => openGuideModal(ctx, "guide"));
  const cookie = el("button", null, "Cookie & phiên");
  cookie.type = "button";
  cookie.addEventListener("click", () => {
    handoff.trendCookie = true;
    ctx.switchTab("trend");
  });
  const help = el("button", null, "Trợ giúp");
  help.type = "button";
  help.addEventListener("click", () => openGuideModal(ctx, "help"));
  nav.appendChild(guide);
  nav.appendChild(cookie);
  nav.appendChild(help);

  footer.appendChild(nav);
  return footer;
}

function openGuideModal(ctx, mode) {
  const isGuide = mode === "guide";
  const entries = isGuide ? GUIDE_ENTRIES : HELP_ENTRIES;
  const body = el("div", "guide-modal");
  body.appendChild(el(
    "p",
    "muted",
    isGuide
      ? "Bốn bước để bắt đầu nhanh với từng nhóm công cụ."
      : "Một vài xử lý nhanh khi gặp sự cố.",
  ));
  const list = el("ul", "guide-list");
  for (const entry of entries) {
    const item = el("li");
    item.appendChild(el("b", null, entry.title));
    item.appendChild(document.createTextNode(` ${entry.text}`));
    list.appendChild(item);
  }
  body.appendChild(list);

  const close = el("button", "btn", "Đóng");
  close.type = "button";
  const modal = ctx.openModal({
    title: isGuide ? "Hướng dẫn nhanh" : "Trợ giúp",
    body,
    footer: close,
  });
  close.addEventListener("click", () => modal.close());
}

export default {
  render(root, ctx) {
    let active = true;
    let loadedOnce = false;

    const view = el("div", "home-view");
    const inner = el("div", "home-inner");
    inner.appendChild(buildWelcome());
    inner.appendChild(buildToolsSection(ctx));

    const lower = el("section", "home-lower");
    lower.setAttribute("aria-label", "Tổng quan workspace");
    const statsCard = buildStatsCard();
    const recentCard = buildRecentCard(ctx);
    lower.appendChild(statsCard.card);
    lower.appendChild(recentCard.card);
    inner.appendChild(lower);
    inner.appendChild(buildFooter(ctx));
    view.appendChild(inner);
    root.appendChild(view);

    renderRecentEmpty(recentCard.body, "Đang tải hoạt động gần đây…");

    function applyStats(data) {
      for (const def of STAT_DEFS) {
        const value = Number(data && data[def.key]);
        statsCard.values[def.key].textContent = Number.isFinite(value)
          ? String(Math.max(0, value)).padStart(2, "0")
          : "—";
      }
    }

    function setRefreshLoading(loading) {
      statsCard.refreshButton.disabled = loading;
      statsCard.refreshButton.textContent = loading ? "Đang tải…" : "Cập nhật ↻";
    }

    async function loadWorkspace() {
      setRefreshLoading(true);
      statsCard.errorEl.hidden = true;
      if (!loadedOnce) renderRecentEmpty(recentCard.body, "Đang tải hoạt động gần đây…");
      try {
        const data = await ctx.fetchJson("/api/dashboard");
        if (!active) return;
        loadedOnce = true;
        applyStats(data);
        const items = buildRecentItems(data, 3);
        if (items.length) renderRecent(recentCard.body, items, ctx);
        else renderRecentEmpty(recentCard.body, "Chọn một công cụ để bắt đầu phiên nghiên cứu mới.");
      } catch (err) {
        if (!active) return;
        statsCard.errorEl.textContent = `Không tải được số liệu workspace: ${err.message}`;
        statsCard.errorEl.hidden = false;
        if (!loadedOnce) {
          renderRecentEmpty(recentCard.body, "Chưa tải được dữ liệu workspace. Thử lại bằng nút Cập nhật.");
        }
      } finally {
        if (active) setRefreshLoading(false);
      }
    }

    statsCard.refreshButton.addEventListener("click", () => {
      loadWorkspace();
    });
    loadWorkspace();

    return () => {
      active = false;
    };
  },
};
