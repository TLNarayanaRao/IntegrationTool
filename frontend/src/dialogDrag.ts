/** Move a pop-up window with the mouse, so the Studio behind it can be seen. */
const CONTROL = 'button, input, select, textarea, a[href], summary, label, [role="button"], [role="tab"], [contenteditable="true"], [draggable="true"]';
/** Height that can be dragged in a window without a title bar. */
const STRIP = 44;
/** How much of the title bar always stays on screen. */
const GRIP = 96;

type Box = { left: number; top: number; width: number; height: number };

/** The nearest offset that keeps the title bar within reach. `box` is the window without an offset.
 * `whole` keeps all of the window in view where it fits. */
export function reachableOffset(x: number, y: number, box: Box, titleHeight: number, width: number, height: number, whole = false) {
  const grip = whole && box.width <= width ? box.width : Math.min(GRIP, box.width);
  if (whole && box.height <= height) titleHeight = box.height;
  const between = (value: number, low: number, high: number) => Math.max(low, Math.min(Math.max(low, high), value));
  return {
    x: between(x, grip - box.left - box.width, width - grip - box.left),
    y: between(y, -box.top, height - titleHeight - box.top),
  };
}

const dialogOf = (layer: HTMLElement) =>
  layer.querySelector<HTMLElement>('dialog, [role="dialog"], [role="alertdialog"]') ?? layer.firstElementChild as HTMLElement | null;

/** The dragged element's title bar when `target` is a free spot on it. */
function titleAt(dialog: HTMLElement, target: Element, clientY: number): HTMLElement | null {
  if (!dialog.contains(target)) return null;
  const control = target.closest(CONTROL);
  if (control && dialog.contains(control)) return null;
  const header = dialog.querySelector<HTMLElement>("header");
  // Only a header at the very top is the title bar; others belong to sections of the window.
  if (header && header.getBoundingClientRect().top - dialog.getBoundingClientRect().top < STRIP) return header.contains(target) ? header : null;
  return clientY - dialog.getBoundingClientRect().top <= STRIP ? dialog : null;
}

/** Listens on the layer itself: a window opened from this one has its own layer. */
export function enableDialogDrag(layer: HTMLElement): () => void {
  let moved: { dialog: HTMLElement; x: number; y: number; title: number } | undefined;
  let drag: { pointer: number; startX: number; startY: number; x: number; y: number } | undefined;
  const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(() => { if (!drag) place(); });

  function place(whole = false) {
    if (!moved?.dialog.isConnected) return;
    const { dialog } = moved, now = dialog.getBoundingClientRect();
    const shownX = Number(dialog.dataset.moveX || 0), shownY = Number(dialog.dataset.moveY || 0);
    const next = reachableOffset(moved.x, moved.y, { left: now.left - shownX, top: now.top - shownY, width: now.width, height: now.height },
      moved.title, window.innerWidth, window.innerHeight, whole);
    moved.x = next.x; moved.y = next.y;
    dialog.dataset.moveX = String(next.x); dialog.dataset.moveY = String(next.y);
    // left/top, not transform: a transform would misplace the menus inside the window.
    if (/fixed|absolute/.test(getComputedStyle(dialog).position)) dialog.style.translate = `${next.x}px ${next.y}px`;
    else Object.assign(dialog.style, { position: "relative", left: `${next.x}px`, top: `${next.y}px` });
  }
  /** A smaller Studio window must not leave the window's buttons outside. */
  const resized = () => place(true);
  const hover = (event: PointerEvent) => {
    const dialog = dialogOf(layer), title = dialog && event.target instanceof Element ? titleAt(dialog, event.target, event.clientY) : null;
    layer.toggleAttribute("data-over-title", !!title);
  };
  const down = (event: PointerEvent) => {
    if (event.button !== 0 || !(event.target instanceof Element)) return;
    const dialog = dialogOf(layer), title = dialog && titleAt(dialog, event.target, event.clientY);
    if (!dialog || !title) return;
    if (moved?.dialog !== dialog) {
      observer?.disconnect();
      moved = { dialog, x: 0, y: 0, title: title === dialog ? STRIP : title.offsetHeight };
      observer?.observe(dialog);
    }
    drag = { pointer: event.pointerId, startX: event.clientX, startY: event.clientY, x: moved.x, y: moved.y };
  };
  const move = (event: PointerEvent) => {
    if (!drag || !moved || event.pointerId !== drag.pointer) return;
    if (!(event.buttons & 1)) { end(); return; }
    const x = event.clientX - drag.startX, y = event.clientY - drag.startY;
    if (!layer.hasAttribute("data-moving")) {
      if (Math.hypot(x, y) < 4) return;
      layer.setAttribute("data-moving", ""); layer.setAttribute("data-moved", "");
    }
    event.preventDefault();
    moved.x = drag.x + x; moved.y = drag.y + y;
    place();
  };
  const end = () => { drag = undefined; layer.removeAttribute("data-moving"); };
  const center = (event: MouseEvent) => {
    const dialog = dialogOf(layer);
    if (!moved || !dialog || !(event.target instanceof Element) || !titleAt(dialog, event.target, event.clientY)) return;
    moved.x = moved.y = 0; place(); layer.removeAttribute("data-moved");
  };
  layer.addEventListener("pointerover", hover);
  layer.addEventListener("pointerdown", down);
  layer.addEventListener("dblclick", center);
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", end);
  window.addEventListener("pointercancel", end);
  window.addEventListener("resize", resized);
  return () => {
    observer?.disconnect();
    layer.removeEventListener("pointerover", hover);
    layer.removeEventListener("pointerdown", down);
    layer.removeEventListener("dblclick", center);
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", end);
    window.removeEventListener("pointercancel", end);
    window.removeEventListener("resize", resized);
  };
}
