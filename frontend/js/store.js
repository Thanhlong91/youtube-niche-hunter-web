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

let refreshSeq = 0;
let refreshRetryTimer = null;

export async function refreshSession() {
  const seq = ++refreshSeq;
  const session = await fetchJson("/api/session");
  // A slow, older response must not overwrite a newer snapshot.
  if (seq === refreshSeq) {
    state.session = session;
    emit();
  }
  return session;
}

function refreshWithRetry(attempts = 3, delayMs = 1500) {
  refreshSession().catch((err) => {
    console.error("session refresh failed", err);
    if (attempts > 1) {
      if (refreshRetryTimer !== null) clearTimeout(refreshRetryTimer);
      refreshRetryTimer = setTimeout(() => {
        refreshRetryTimer = null;
        refreshWithRetry(attempts - 1, delayMs);
      }, delayMs);
    }
  });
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
  // hello is also sent on every EventSource reconnect. Its active_job can be
  // null when the job finished while the stream was dead, so never trust the
  // partial hello fields alone: reconcile the full session snapshot.
  refreshWithRetry(2, 1000);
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
  let matched = false;
  const active = state.session.active_job;
  if (active && dto.job_id === active.job_id) {
    state.session.active_job = dto;
    matched = true;
  }
  for (const tool of Object.values(state.session.tools || {})) {
    if (tool.job && dto.job_id === tool.job.job_id) {
      tool.job = dto;
      matched = true;
    }
  }
  emit();
  if (TERMINAL_STATES.has(dto.state)) {
    // Terminal: pull the fresh server state (merged results, tool results, …).
    // Retry a transient failure; otherwise results would be missing until reload.
    refreshWithRetry(5, 2000);
  } else if (!matched) {
    // A status frame can arrive before the POST handler's refreshSession has
    // captured the new job id. Pull the snapshot instead of dropping it.
    refreshWithRetry(1);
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
