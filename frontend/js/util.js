// Small DOM + formatting helpers. All dynamic text must go through
// textContent (XSS rule, spec §7) — these helpers never touch innerHTML.

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

// 1234567 → "1.2M", 50400 → "50.4K" (desktop-style compact counts).
export function formatCount(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  if (n >= 1e9) return trimZero((n / 1e9).toFixed(1)) + "B";
  if (n >= 1e6) return trimZero((n / 1e6).toFixed(1)) + "M";
  if (n >= 1e3) return trimZero((n / 1e3).toFixed(1)) + "K";
  return String(n);
}

function trimZero(text) {
  return text.replace(/\.0$/, "");
}

export function formatRatio(value, digits = 2) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return n.toFixed(digits);
}

// "20260131" → "2026-01-31"; anything else passes through ("N/A" fallback).
export function formatDate(value) {
  if (!value) return "N/A";
  const s = String(value);
  if (s.length === 8 && /^\d{8}$/.test(s)) {
    return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  }
  return s;
}

export function isBusySession(session) {
  const job = session && session.active_job;
  return Boolean(job && !["done", "failed", "cancelled"].includes(job.state));
}

export function activeJob(session) {
  const job = session && session.active_job;
  if (!job) return null;
  return ["done", "failed", "cancelled"].includes(job.state) ? null : job;
}
