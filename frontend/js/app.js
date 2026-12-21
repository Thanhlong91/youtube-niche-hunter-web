// App shell: tab bar, public warning strip, top bar / sidebar slots,
// hash routing, SSE wiring. Views render into the main column and may fill
// the top bar / sidebar slots; render() may return a cleanup function.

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
  { id: "dashboard", label: "📊 Dashboard", view: dashboardView },
  { id: "trend", label: "Trend Hunter", view: trendHunterView },
  { id: "saturation", label: "Standalone Saturation", view: saturationView },
  { id: "xray", label: "Keyword X-Ray", view: xrayView },
  { id: "monetization", label: "Kiểm Tra Kiếm Tiền", view: monetizationView },
  { id: "transcript", label: "Top Transcript Export", view: transcriptView },
  { id: "outlier", label: "🎯 Outlier Hunter", view: outlierView },
  { id: "download", label: "🎬 Tải Video", view: downloadView },
];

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

function renderShell(root) {
  root.textContent = "";

  const tabbar = document.createElement("div");
  tabbar.className = "tabbar";
  for (const tab of TABS) {
    const button = document.createElement("button");
    button.className = "tab-button";
    button.type = "button";
    button.textContent = tab.label;
    button.addEventListener("click", () => ctx.switchTab(tab.id));
    tabbar.appendChild(button);
    tab.button = button;
  }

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

  root.appendChild(tabbar);
  root.appendChild(warn);
  root.appendChild(topbar);
  root.appendChild(body);

  elements.tabbar = tabbar;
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
  for (const item of TABS) {
    item.button.classList.toggle("active", item.id === tab.id);
  }
  ctx.setTopbar(null);
  ctx.setSidebar(null);
  ctx.setBottombar(null);
  elements.mainScroll.textContent = "";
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
  openEvents({
    onHello: (payload) => applyHello(payload),
    onStatus: (dto) => pushStatus(dto),
    onLog: (entry) => pushLog(entry),
    onDownload: (dto) => pushDownload(dto),
  });
  // Trend Hunter tab label shows the live channel count.
  subscribe(() => {
    const tab = TABS.find((item) => item.id === "trend");
    if (!tab || !tab.button) return;
    const count = state.session ? state.session.channels.length : 0;
    tab.button.textContent = count > 0 ? `Trend Hunter (${count})` : "Trend Hunter";
  });
  window.addEventListener("hashchange", () => activate(tabFromHash()));
  activate(tabFromHash());
}

boot();
