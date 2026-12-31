import { useEffect, useLayoutEffect, useRef, type HTMLAttributes } from "react";
import { createPortal } from "react-dom";
import { useFrontStyle } from "./workspaceFront";
import "./viewport-menu.css";

const margin = 8;

type Props = HTMLAttributes<HTMLDivElement> & {
  x: number;
  y: number;
  close: () => void;
  navigate?: boolean;
};

/** Keep point-anchored popups outside the workspace's clipping and stacking contexts. */
export default function ViewportMenu({ x, y, close, navigate = true, className, onKeyDown, ...props }: Props) {
  const panel = useRef<HTMLDivElement>(null);
  const style = useFrontStyle(props.style);
  const returnTo = useRef<HTMLElement | null>(null);
  const enabledButtons = () => Array.from(panel.current?.querySelectorAll<HTMLButtonElement>("button:enabled") ?? []);

  useLayoutEffect(() => {
    const element = panel.current;
    if (!element) return;
    const viewport = window.visualViewport;
    const hit = document.elementFromPoint(x, y)?.closest<HTMLElement>("button, [tabindex]");
    const active = document.activeElement;
    if (!element.contains(active)) {
      returnTo.current = hit && !element.contains(hit) ? hit : active instanceof HTMLElement ? active : null;
    }
    const place = () => {
      const minX = (viewport?.offsetLeft ?? 0) + margin;
      const minY = (viewport?.offsetTop ?? 0) + margin;
      const width = Math.max(0, (viewport?.width ?? window.innerWidth) - 2 * margin);
      const height = Math.max(0, (viewport?.height ?? window.innerHeight) - 2 * margin);
      element.style.setProperty("--popup-max-width", `${width}px`);
      element.style.setProperty("--popup-max-height", `${height}px`);
      const bounds = element.getBoundingClientRect();
      element.style.left = `${Math.max(minX, Math.min(x, minX + width - bounds.width))}px`;
      const scrolls = element.scrollHeight > element.clientHeight;
      element.style.top = `${scrolls ? minY : Math.max(minY, Math.min(y, minY + height - bounds.height))}px`;
    };
    place();
    element.style.visibility = "visible";
    if (!element.contains(active)) {
      const first = element.querySelector<HTMLElement>("[data-menu-focus], button:enabled");
      (first ?? element).focus({ preventScroll: true });
    }
    const observer = new ResizeObserver(place);
    observer.observe(element);
    window.addEventListener("resize", place);
    viewport?.addEventListener("resize", place);
    viewport?.addEventListener("scroll", place);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", place);
      viewport?.removeEventListener("resize", place);
      viewport?.removeEventListener("scroll", place);
    };
  }, [x, y]);

  useEffect(() => {
    const dismiss = (event: PointerEvent) => {
      if (!panel.current?.contains(event.target as Node)) close();
    };
    document.addEventListener("pointerdown", dismiss, true);
    return () => document.removeEventListener("pointerdown", dismiss, true);
  }, [close]);

  return createPortal(<div {...props} style={style} ref={panel} tabIndex={-1} className={`viewport-menu ${className ?? ""}`}
    onPointerDown={event => event.stopPropagation()}
    onClick={event => event.stopPropagation()}
    onBlur={event => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) close();
    }}
    onKeyDown={event => {
      event.stopPropagation();
      if (event.key === "Escape") {
        event.preventDefault();
        close();
        returnTo.current?.focus({ preventScroll: true });
        return;
      }
      onKeyDown?.(event);
      if (!navigate || event.defaultPrevented || !(event.target instanceof HTMLElement) ||
          event.target.closest("input, select, textarea, [contenteditable]")) return;
      if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
      const controls = enabledButtons();
      if (!controls.length) return;
      event.preventDefault();
      const index = controls.indexOf(document.activeElement as HTMLButtonElement);
      const next = event.key === "Home" ? 0 : event.key === "End" ? controls.length - 1
        : event.key === "ArrowDown" ? (index + 1) % controls.length
        : index <= 0 ? controls.length - 1 : index - 1;
      controls[next].focus();
    }}/>, document.body);
}
