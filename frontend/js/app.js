// App shell: global header (home navigation + live session status), public
// warning strip, top bar / sidebar slots, hash routing, SSE wiring. Views
// render into the main column and may fill the top bar / sidebar slots;
// render() may return a cleanup function.

import { fetchJson, openEvents } from "./api.js";
import { state, subscribe, refreshSession, applyHello, pushLog, pushStatus, pushDownload } from "./store.js";
import { toast } from "./components/toast.js";
import { openModal } from "./components/modal.js";
import dashboardView from "./views/dashboard.js";
import trendHunterView from "./views/trend_hunter.js";
import saturationView from "./views/saturation.js";
import xrayView from "./views/xray.js";
import monetizationView from "./views/monetization.js";
import transcriptView from "./views/transcript.js";
import outlierView from "./views/outlier.js";
import downloadView from "./views/download.js";

const TABS = [
  { id: "dashboard", label: "Trang chủ", view: dashboardView },
  { id: "trend", label: "Trend Hunter", view: trendHunterView },
  { id: "saturation", label: "Standalone Saturation", view: saturationView },
  { id: "xray", label: "Keyword X-Ray", view: xrayView },
  { id: "monetization", label: "Kiểm Tra Kiếm Tiền", view: monetizationView },
  { id: "transcript", label: "Top Transcript Export", view: transcriptView },
  { id: "outlier", label: "Outlier Hunter", view: outlierView },
  { id: "download", label: "Tải Video", view: downloadView },
];

const TERMINAL_STATES = new Set(["done", "failed", "cancelled"]);
const SVG_NS = "http://www.w3.org/2000/svg";

// Header shown on every view. The homepage is the main entry point; tools are
// opened from its cards or from cross-tool handoffs, and "Trang chủ" returns.
const elements = {};
let currentCleanup = null;

export const ctx = {
  state,
  fetchJson,
  toast,
  openModal,
  refreshSession,
  tabId: null,
  switchTab(id) {
    window.location.hash = `#${id}`;
  },
  onStateChange(fn) {
    return subscribe(fn);
  },
  setTopbar(node) {
    elements.topbar.textContent = "";
    if (node) {
      elements.topbar.appendChild(node);
      elements.topbar.classList.remove("hidden");
    } else {
      elements.topbar.classList.add("hidden");
    }
  },
  setSidebar(node) {
    elements.sidebar.textContent = "";
    if (node) {
      elements.sidebar.appendChild(node);
      elements.sidebar.classList.remove("hidden");
    } else {
      elements.sidebar.classList.add("hidden");
    }
  },
  setBottombar(node) {
    elements.bottombar.textContent = "";
    if (node) {
      elements.bottombar.appendChild(node);
      elements.bottombar.classList.remove("hidden");
    } else {
      elements.bottombar.classList.add("hidden");
    }
  },
};

function createBrandMark() {
  const mark = document.createElement("span");
  mark.className = "brand-mark";
  mark.setAttribute("aria-hidden", "true");
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("fill", "currentColor");
  path.setAttribute(
    "d",
    "M21.6 7.2a2.7 2.7 0 0 0-1.9-1.9C18 4.8 12 4.8 12 4.8s-6 0-7.7.5a2.7 2.7 0 0 0-1.9 1.9A28 28 0 0 0 2 12a28 28 0 0 0 .4 4.8 2.7 2.7 0 0 0 1.9 1.9c1.7.5 7.7.5 7.7.5s6 0 7.7-.5a2.7 2.7 0 0 0 1.9-1.9A28 28 0 0 0 22 12a28 28 0 0 0-.4-4.8ZM10 15.2V8.8l5.5 3.2-5.5 3.2Z",
  );
  svg.appendChild(path);
  mark.appendChild(svg);
  return mark;
}

function hasActiveWork(session) {
  if (!session) return false;
  const jobs = [session.active_job, session.download];
  for (const tool of Object.values(session.tools || {})) {
    if (tool && tool.job) jobs.push(tool.job);
  }
  return jobs.some((job) => job && job.state && !TERMINAL_STATES.has(job.state));
}

function updateHeaderStatus() {
  if (!elements.sessionStatus || !elements.statusLabel) return;
  const busy = hasActiveWork(state.session);
  elements.sessionStatus.classList.toggle("busy", busy);
  elements.statusLabel.textContent = busy
    ? "Đang xử lý tác vụ…"
    : "Phiên làm việc đang hoạt động";
}

function renderShell(root) {
  root.textContent = "";

  const header = document.createElement("header");
  header.className = "app-header";

  const brand = document.createElement("button");
  brand.className = "app-brand";
  brand.type = "button";
  brand.setAttribute("aria-label", "YouTube Niche Hunter — về trang chủ");
  brand.appendChild(createBrandMark());
  brand.appendChild(document.createTextNode("YouTube Niche Hunter"));
  brand.addEventListener("click", () => ctx.switchTab("dashboard"));
  header.appendChild(brand);

  const headerRight = document.createElement("div");
  headerRight.className = "app-header-right";

  const homeButton = document.createElement("button");
  homeButton.className = "home-button";
  homeButton.type = "button";
  homeButton.textContent = "🏠 Trang chủ";
  homeButton.addEventListener("click", () => ctx.switchTab("dashboard"));
  headerRight.appendChild(homeButton);

  const sessionStatus = document.createElement("span");
  sessionStatus.className = "session-status";
  const statusDot = document.createElement("span");
  statusDot.className = "status-dot";
  statusDot.setAttribute("aria-hidden", "true");
  const statusLabel = document.createElement("span");
  statusLabel.className = "status-label";
  sessionStatus.appendChild(statusDot);
  sessionStatus.appendChild(statusLabel);
  headerRight.appendChild(sessionStatus);
  header.appendChild(headerRight);

  const warn = document.createElement("div");
  warn.className = "warn-strip";
  const warnText = document.createElement("span");
  warnText.className = "warn-text";
  warnText.textContent = (state.bootstrap && state.bootstrap.public_warning) || "";
  const warnClose = document.createElement("button");
  warnClose.type = "button";
  warnClose.textContent = "✕";
  warnClose.setAttribute("aria-label", "Đóng cảnh báo");
  warnClose.addEventListener("click", () => {
    warn.classList.add("hidden");
    try {
      sessionStorage.setItem("ynh-warn-dismissed", "1");
    } catch (err) {
      console.warn("sessionStorage unavailable", err);
    }
  });
  warn.appendChild(warnText);
  warn.appendChild(warnClose);
  try {
    if (sessionStorage.getItem("ynh-warn-dismissed") === "1") warn.classList.add("hidden");
  } catch (err) {
    console.warn("sessionStorage unavailable", err);
  }

  const topbar = document.createElement("div");
  topbar.className = "topbar hidden";

  const body = document.createElement("div");
  body.className = "body";
  const sidebar = document.createElement("aside");
  sidebar.className = "sidebar hidden";
  const main = document.createElement("main");
  main.className = "main";
  const mainScroll = document.createElement("div");
  mainScroll.className = "main-scroll";
  const bottombar = document.createElement("div");
  bottombar.className = "bottombar hidden";
  main.appendChild(mainScroll);
  main.appendChild(bottombar);
  body.appendChild(sidebar);
  body.appendChild(main);

  root.appendChild(header);
  root.appendChild(warn);
  root.appendChild(topbar);
  root.appendChild(body);

  elements.header = header;
  elements.homeButton = homeButton;
  elements.sessionStatus = sessionStatus;
  elements.statusLabel = statusLabel;
  elements.topbar = topbar;
  elements.sidebar = sidebar;
  elements.mainScroll = mainScroll;
  elements.bottombar = bottombar;
}

function tabFromHash() {
  const id = (window.location.hash || "").replace(/^#/, "");
  return TABS.some((tab) => tab.id === id) ? id : "dashboard";
}

function activate(tabId) {
  const tab = TABS.find((item) => item.id === tabId) || TABS[0];
  if (currentCleanup) {
    try {
      currentCleanup();
    } catch (err) {
      console.error("view cleanup failed", err);
    }
    currentCleanup = null;
  }
  const isHome = tab.id === "dashboard";
  elements.homeButton.classList.toggle("active", isHome);
  if (isHome) elements.homeButton.setAttribute("aria-current", "page");
  else elements.homeButton.removeAttribute("aria-current");
  ctx.setTopbar(null);
  ctx.setSidebar(null);
  ctx.setBottombar(null);
  elements.mainScroll.textContent = "";
  elements.mainScroll.scrollTop = 0;
  elements.mainScroll.classList.toggle("home-active", isHome);
  ctx.tabId = tab.id;
  const cleanup = tab.view.render(elements.mainScroll, ctx);
  currentCleanup = typeof cleanup === "function" ? cleanup : null;
}

async function boot() {
  const root = document.getElementById("app");
  try {
    state.bootstrap = await fetchJson("/api/bootstrap");
    await refreshSession();
  } catch (err) {
    root.textContent = "";
    const box = document.createElement("div");
    box.className = "boot-error";
    box.textContent = `Không tải được dữ liệu khởi tạo: ${err.message}`;
    root.appendChild(box);
    return;
  }
  renderShell(root);
  updateHeaderStatus();
  subscribe(updateHeaderStatus);
  openEvents({
    onHello: (payload) => applyHello(payload),
    onStatus: (dto) => pushStatus(dto),
    onLog: (entry) => pushLog(entry),
    onDownload: (dto) => pushDownload(dto),
  });
  // Safety net for missed SSE frames: while a job is active, reconcile the
  // snapshot periodically so the UI can never stay stuck on a stale progress.
  const revalidate = () => {
    if (!state.session) return;
    refreshSession().catch((err) => console.error("session revalidate failed", err));
  };
  window.setInterval(() => {
    if (state.session && hasActiveWork(state.session)) revalidate();
  }, 3000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) revalidate();
  });
  window.addEventListener("focus", revalidate);
  window.addEventListener("pageshow", revalidate);
  window.addEventListener("hashchange", () => activate(tabFromHash()));
  activate(tabFromHash());
}

boot();
