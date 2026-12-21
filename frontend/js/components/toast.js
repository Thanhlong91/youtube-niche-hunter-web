// Bottom-right toasts (replacement for QMessageBox). Text is set via
// textContent only — never innerHTML (XSS rule, spec §7).

export function toast(message, kind = "info", timeoutMs = 4000) {
  const container = document.getElementById("toasts");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast toast-${kind}`;
  el.textContent = String(message);
  container.appendChild(el);
  setTimeout(() => el.remove(), timeoutMs);
}
