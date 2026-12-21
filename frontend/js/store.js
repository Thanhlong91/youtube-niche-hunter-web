// Client-side state: bootstrap, session snapshot, live log buffer.

import { fetchJson } from "./api.js";

export const state = {
  bootstrap: null,
  session: null,
  logs: [],
  lastSeq: 0,
};

const listeners = new Set();

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function emit() {
  for (const fn of [...listeners]) {
    try {
      fn(state);
    } catch (err) {
      console.error("store listener failed", err);
    }
  }
}

export async function refreshSession() {
  state.session = await fetchJson("/api/session");
  emit();
}

export function applyHello(payload) {
  state.logs = payload.logs || [];
  state.lastSeq = payload.last_seq || 0;
  if (payload.active_job && state.session) {
    state.session.active_job = payload.active_job;
  }
  if (payload.tool_jobs && state.session) {
    for (const [kind, dto] of Object.entries(payload.tool_jobs)) {
      if (state.session.tools && state.session.tools[kind]) {
        state.session.tools[kind].job = dto;
      }
    }
  }
  if (state.session && Object.prototype.hasOwnProperty.call(payload, "download")) {
    state.session.download = payload.download || null;
  }
  emit();
}

export function pushLog(entry) {
  if (!entry || entry.seq <= state.lastSeq) return; // de-duplicate by seq
  state.lastSeq = entry.seq;
  state.logs.push(entry);
  if (state.logs.length > 500) {
    state.logs.splice(0, state.logs.length - 500);
  }
  emit();
}

const TERMINAL_STATES = new Set(["done", "failed", "cancelled"]);

export function pushStatus(dto) {
  if (!state.session || !dto) return;
  const active = state.session.active_job;
  if (active && dto.job_id === active.job_id) {
    state.session.active_job = dto;
  }
  for (const tool of Object.values(state.session.tools || {})) {
    if (tool.job && dto.job_id === tool.job.job_id) {
      tool.job = dto;
    }
  }
  emit();
  if (TERMINAL_STATES.has(dto.state)) {
    // Terminal: pull the fresh server state (merged results, tool results, …).
    refreshSession().catch((err) => console.error("refresh after terminal failed", err));
  }
}

export function pushDownload(dto) {
  if (!state.session || !dto) return;
  state.session.download = dto;
  emit();
}

export function isBusy() {
  const job = state.session && state.session.active_job;
  return Boolean(job && !TERMINAL_STATES.has(job.state));
}

export function activeToolJob(kind) {
  const tool = state.session && state.session.tools && state.session.tools[kind];
  if (!tool || !tool.job) return null;
  return TERMINAL_STATES.has(tool.job.state) ? null : tool.job;
}
