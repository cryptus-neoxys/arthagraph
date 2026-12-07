/**
 * One copy handler for every share control. Buttons are real buttons with
 * visible labels, so the page still works without this script; the handler just
 * turns the labels into one-click actions.
 */
const TOAST_MS = 2200;

function fallbackCopy(value: string): boolean {
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.append(textarea);
  textarea.select();
  const ok = document.execCommand("copy");
  textarea.remove();
  return ok;
}

function showStatus(message: string): void {
  const status = document.getElementById("copy-status");
  if (!status) return;
  status.textContent = message;
  status.dataset.visible = "true";
  window.clearTimeout(Number(status.dataset.timer ?? "0"));
  const timer = window.setTimeout(() => {
    status.dataset.visible = "false";
  }, TOAST_MS);
  status.dataset.timer = String(timer);
}

export function initCopyButtons(): void {
  if (document.documentElement.dataset.copyReady === "true") return;
  document.documentElement.dataset.copyReady = "true";

  document.addEventListener("click", async (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const button = target.closest<HTMLButtonElement>(
      "[data-copy], [data-copy-value], [data-copy-current]",
    );
    if (!button) return;

    const value = button.hasAttribute("data-copy-current")
      ? window.location.href
      : (button.dataset.copy ?? button.getAttribute("data-copy-value") ?? "");
    if (!value) return;

    let copied = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value);
        copied = true;
      } else {
        copied = fallbackCopy(value);
      }
    } catch {
      copied = fallbackCopy(value);
    }

    if (copied) {
      showStatus(button.dataset.copyMessage ?? "Copied to clipboard.");
      button.dataset.copied = "true";
      const label = button.querySelector<HTMLElement>("[data-copy-label]");
      if (label) {
        const original = label.textContent ?? "";
        label.textContent = "Copied";
        window.setTimeout(() => {
          label.textContent = original;
        }, 1400);
      }
      window.setTimeout(() => {
        delete button.dataset.copied;
      }, 1400);
    } else {
      showStatus("Copy failed. Use your browser’s copy command.");
    }
  });
}
