// Modal overlay styled like the desktop dialogs (#0D1728, border #1C2940,
// radius 14px). Closes on Esc and backdrop click. Body content is supplied
// as DOM nodes by callers (views build with createElement/textContent).

export function openModal({ title, body, footer, onClose }) {
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";

  const modal = document.createElement("div");
  modal.className = "modal";

  const header = document.createElement("div");
  header.className = "modal-header";
  const heading = document.createElement("h2");
  heading.textContent = String(title || "");
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.textContent = "✕";
  closeButton.setAttribute("aria-label", "Đóng");
  header.appendChild(heading);
  header.appendChild(closeButton);

  const content = document.createElement("div");
  content.className = "modal-body";
  if (typeof body === "string") {
    content.textContent = body;
  } else if (body) {
    content.appendChild(body);
  }

  modal.appendChild(header);
  modal.appendChild(content);
  if (footer) {
    const footerEl = document.createElement("div");
    footerEl.className = "modal-footer";
    footerEl.appendChild(footer);
    modal.appendChild(footerEl);
  }

  overlay.appendChild(modal);

  function close() {
    overlay.remove();
    document.removeEventListener("keydown", onKeydown);
    if (onClose) onClose();
  }

  function onKeydown(event) {
    if (event.key === "Escape") close();
  }

  closeButton.addEventListener("click", close);
  overlay.addEventListener("click", (event) => {
    if (event.target === overlay) close();
  });
  document.addEventListener("keydown", onKeydown);
  document.body.appendChild(overlay);

  return { close, body: content };
}
