import { createPortal } from "react-dom";
import { useLayoutEffect, useRef, type HTMLAttributes } from "react";
import "./modal-layer.css";

const focusSelector = 'button, input:not([type="hidden"]), select, textarea, a[href], summary, [contenteditable="true"], [tabindex]';
const visible = (element: HTMLElement) => element.getClientRects().length > 0 && getComputedStyle(element).visibility === "visible";
const topLayer = () => {
  const layers = Array.from(document.querySelectorAll<HTMLElement>(".viewport-modal-layer")).filter(visible);
  return layers[layers.length - 1];
};

/** Keep full-screen dialogs outside panel clipping and stacking contexts. */
export default function ModalLayer({ className = "modal-backdrop", ...props }: HTMLAttributes<HTMLDivElement>) {
  const layer = useRef<HTMLDivElement>(null);
  const returnTo = useRef(document.activeElement instanceof HTMLElement ? document.activeElement : null);
  useLayoutEffect(() => {
    const root = layer.current;
    if (!root) return;
    // The element that opened the dialog is captured once, on first render.
    const opener = returnTo.current;
    const stops = () => [...root.querySelectorAll<HTMLElement>(focusSelector)].filter(control =>
      control.tabIndex >= 0 && !control.matches(":disabled") && !control.closest("[inert]") && visible(control));
    const focus = (control?: HTMLElement, preventScroll = true) => (control ?? root).focus({preventScroll});
    const frame = requestAnimationFrame(() => {
      if (topLayer() === root && !root.contains(document.activeElement)) focus(stops()[0]);
    });
    const keepTabInside = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || topLayer() !== root) return;
      const controls = stops();
      const active = document.activeElement;
      const last = controls[controls.length - 1];
      if (controls.length && controls.includes(active as HTMLElement) &&
        active !== (event.shiftKey ? controls[0] : last)) return;
      event.preventDefault();
      event.stopPropagation();
      focus(event.shiftKey ? last : controls[0], false);
    };
    document.addEventListener("keydown", keepTabInside, true);
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("keydown", keepTabInside, true);
      if (!root.contains(document.activeElement) && document.activeElement !== document.body) return;
      requestAnimationFrame(() => {
        const trigger = opener, top = topLayer();
        if (trigger && trigger.isConnected && visible(trigger) && (!top || top.contains(trigger)) &&
          (document.activeElement === document.body || root.contains(document.activeElement))) focus(trigger);
      });
    };
  }, []);
  return createPortal(<div {...props} ref={layer} tabIndex={-1} className={`${className} viewport-modal-layer`}/>, document.body);
}
