// JSON + SSE client for the Niche Hunter API.

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export async function fetchJson(path, options = {}) {
  const response = await fetch(path, {
    method: options.method || "GET",
    headers: options.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    credentials: "same-origin",
  });
  let data = null;
  try {
    data = await response.json();
  } catch (err) {
    data = null;
  }
  if (!response.ok) {
    const info = (data && data.error) || {};
    throw new ApiError(
      response.status,
      info.code || String(response.status),
      info.message || "Lỗi không xác định.",
    );
  }
  return data;
}

// Opens the SSE stream and returns a closer. EventSource reconnects after
// errors on its own; a watchdog also replaces a stream that died silently
// (for example when a redeploy kills the upstream without closing the browser
// connection). The server sends an `event: ping` frame every ~15s.
export function openEvents({ onHello, onStatus, onLog, onDownload }) {
  let source = null;
  let closed = false;
  let lastActivity = 0;

  const touch = () => {
    lastActivity = Date.now();
  };
  const listener = (handler) => (event) => {
    touch();
    if (!handler) return;
    try {
      handler(JSON.parse(event.data));
    } catch (err) {
      console.error("invalid SSE frame", err);
    }
  };

  const connect = () => {
    if (closed) return;
    if (source) {
      try {
        source.close();
      } catch (err) {
        // ignore teardown errors; a fresh source is opened below
      }
    }
    lastActivity = Date.now();
    source = new EventSource("/api/events");
    source.addEventListener("hello", listener(onHello));
    source.addEventListener("ping", () => touch());
    source.addEventListener("status", listener(onStatus));
    source.addEventListener("log", listener(onLog));
    source.addEventListener("download", listener(onDownload));
  };

  connect();
  const watchdog = window.setInterval(() => {
    if (!closed && Date.now() - lastActivity > 40000) connect();
  }, 5000);
  const onVisible = () => {
    if (!document.hidden && Date.now() - lastActivity > 40000) connect();
  };
  document.addEventListener("visibilitychange", onVisible);

  return () => {
    closed = true;
    window.clearInterval(watchdog);
    document.removeEventListener("visibilitychange", onVisible);
    if (source) source.close();
  };
}

// Multipart upload (cookie file). No Content-Type header: the browser sets it
// with the boundary.
export async function uploadFile(path, file, field = "file") {
  const form = new FormData();
  form.append(field, file);
  const response = await fetch(path, { method: "POST", body: form, credentials: "same-origin" });
  let data = null;
  try {
    data = await response.json();
  } catch (err) {
    data = null;
  }
  if (!response.ok) {
    const info = (data && data.error) || {};
    throw new ApiError(
      response.status,
      info.code || String(response.status),
      info.message || "Tải lên thất bại.",
    );
  }
  return data;
}

// Downloads a file endpoint without navigating away.
export async function downloadFile(path) {
  const response = await fetch(path, { credentials: "same-origin" });
  if (!response.ok) {
    throw new ApiError(response.status, String(response.status), "Tải xuống thất bại.");
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/);
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = match ? match[1] : "download";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
