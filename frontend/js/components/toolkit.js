// Shared helpers for the five analysis-tool views: tool job/result access,
// status text, run/stop wiring. Tool jobs run with generation 0 and are tracked
// per session under tools[kind].

import { fetchJson } from "../api.js";

const TERMINAL = new Set(["done", "failed", "cancelled"]);

export function toolJob(ctx, kind) {
  const session = ctx.state.session;
  const tool = session && session.tools && session.tools[kind];
  if (!tool || !tool.job) return null;
  return TERMINAL.has(tool.job.state) ? null : tool.job;
}

export function toolResult(ctx, kind) {
  const session = ctx.state.session;
  const tool = session && session.tools && session.tools[kind];
  return tool && tool.result ? tool.result : null;
}

export function statusText(ctx, kind) {
  const session = ctx.state.session;
  const tool = session && session.tools && session.tools[kind];
  const job = toolJob(ctx, kind);
  if (job) return `${job.progress || 0}% — ${job.message || ""}`;
  if (tool && tool.job) {
    if (tool.job.state === "failed") return `Thất bại: ${tool.job.error || "lỗi không xác định"}`;
    if (tool.job.state === "cancelled") return "Đã dừng.";
    if (tool.job.state === "done") return "Hoàn tất.";
  }
  return "Sẵn sàng.";
}

export async function stopTool(ctx, kind) {
  const job = toolJob(ctx, kind);
  if (!job) return;
  try {
    await fetchJson(`/api/jobs/${job.job_id}/cancel`, { method: "POST", body: {} });
    await ctx.refreshSession();
  } catch (err) {
    ctx.toast(err.message, "error");
  }
}

export async function runTool(ctx, path, body) {
  try {
    await fetchJson(path, { method: "POST", body });
    await ctx.refreshSession();
    return true;
  } catch (err) {
    ctx.toast(err.message, "error");
    return false;
  }
}

// Safe text rendering for AI reports (spec §6.1): escape everything, then apply
// minimal formatting — paragraphs, line breaks, **bold**, "- " lists. Never
// innerHTML with data.
export function appendSafeText(parent, text) {
  const paragraphs = String(text || "").split(/\n{2,}/);
  for (const para of paragraphs) {
    if (!para.trim()) continue;
    const lines = para.split("\n");
    const isList = lines.every((line) => /^\s*[-*]\s+/.test(line));
    if (isList) {
      const ul = document.createElement("ul");
      for (const line of lines) {
        const li = document.createElement("li");
        appendBoldText(li, line.replace(/^\s*[-*]\s+/, ""));
        ul.appendChild(li);
      }
      parent.appendChild(ul);
    } else {
      const p = document.createElement("p");
      lines.forEach((line, index) => {
        if (index > 0) p.appendChild(document.createElement("br"));
        appendBoldText(p, line);
      });
      parent.appendChild(p);
    }
  }
}

function appendBoldText(parent, text) {
  const parts = String(text).split(/(\*\*[^*]+\*\*)/g);
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      const strong = document.createElement("strong");
      strong.textContent = part.slice(2, -2);
      parent.appendChild(strong);
    } else {
      parent.appendChild(document.createTextNode(part));
    }
  }
}

// Client-side JSON download (no server round trip).
export function downloadJson(obj, filename) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
