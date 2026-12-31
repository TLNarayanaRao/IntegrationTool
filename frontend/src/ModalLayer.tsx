import { createPortal } from "react-dom";
import { useLayoutEffect, useRef, type HTMLAttributes, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { enableDialogDrag } from "./dialogDrag";
import { useFrontStyle } from "./workspaceFront";
import "./modal-layer.css";

const focusSelector = 'button, input:not([type="hidden"]), select, textarea, a[href], summary, [contenteditable="true"], [tabindex]';
const visible = (element: HTMLElement) => element.getClientRects().length > 0 && getComputedStyle(element).visibility === "visible";
const topLayer = () => {
  const layers = Array.from(document.querySelectorAll<HTMLElement>(".viewport-modal-layer")).filter(visible);
  return layers[layers.length - 1];
};

/** Keep full-screen dialogs outside panel clipping and stacking contexts.
 * `onEscape` closes the dialog when Escape reaches the topmost layer, so a
 * nested dialog never closes its parent. */
export default function ModalLayer({ className = "modal-backdrop", onEscape, onKeyDown, ...props }: HTMLAttributes<HTMLDivElement> & { onEscape?: () => void }) {
  const layer = useRef<HTMLDivElement>(null);
  const style = useFrontStyle(props.style);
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
    const stopDrag = enableDialogDrag(root);
    return () => {
      stopDrag();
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
  const keyDown = onEscape ? (event: ReactKeyboardEvent<HTMLDivElement>) => {
    onKeyDown?.(event);
    if (event.key !== "Escape" || event.defaultPrevented || event.isPropagationStopped() || event.nativeEvent.isComposing) return;
    if (topLayer() !== layer.current) return;
    event.stopPropagation();
    onEscape();
  } : onKeyDown;
  return createPortal(<div {...props} style={style} onKeyDown={keyDown} ref={layer} tabIndex={-1} className={`${className} viewport-modal-layer`}/>, document.body);
}
