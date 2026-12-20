import { useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

export default function StudioMenu({ label, open, toggle, close, children, file = false }: {
  label: string;
  open: boolean;
  toggle: () => void;
  close: () => void;
  children: ReactNode;
  file?: boolean;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const items = () => Array.from(popup.current?.querySelectorAll<HTMLButtonElement>("button:enabled") || []);
  useLayoutEffect(() => {
    const anchor = trigger.current;
    const panel = popup.current;
    if (!open || !anchor || !panel) return;
    const place = () => {
      const bounds = anchor.getBoundingClientRect();
      const margin = 8;
      const below = window.innerHeight - bounds.bottom - margin;
      const above = bounds.top - margin;
      const aboveTrigger = panel.scrollHeight > below && above > below;
      // "important" so the legacy `.project-menu { top: 31px !important }` rule cannot pin the File
      // menu over its own menu bar when the workspace tab strip pushes the bar down.
      const set = (property: string, value: string) => panel.style.setProperty(property, value, "important");
      set("left", `${Math.max(margin, Math.min(bounds.left, window.innerWidth - panel.offsetWidth - margin))}px`);
      set("top", aboveTrigger ? "auto" : `${bounds.bottom}px`);
      set("bottom", aboveTrigger ? `${window.innerHeight - bounds.top}px` : "auto");
      set("max-height", `${Math.max(0, aboveTrigger ? above : below)}px`);
    };
    place();
    (items()[0] ?? panel).focus({preventScroll: true});
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  return <div className="menu-root">
    <button ref={trigger} type="button" className={open ? "active" : ""} aria-expanded={open}
      aria-controls={open ? id : undefined} onClick={event => { event.stopPropagation(); toggle(); }}
      onKeyDown={event => {
        if (event.key === "ArrowDown" && !open) { event.preventDefault(); toggle(); }
      }}>{label}</button>
    {open && createPortal(<div ref={popup} id={id} role="group" aria-label={`${label} commands`} tabIndex={-1}
      className={`menu-dropdown glossy-menu studio-top-menu ${file ? "project-menu" : "command-menu"}`}
      onClickCapture={event => {
        if (event.target instanceof Element && event.target.closest("button:enabled")) {
          trigger.current?.focus({preventScroll: true});
        }
      }}
      onClick={event => event.stopPropagation()}
      onBlur={event => {
        if (event.relatedTarget && event.relatedTarget !== trigger.current && !event.currentTarget.contains(event.relatedTarget)) close();
      }}
      onKeyDown={event => {
        if (event.key === "Escape") {
          event.preventDefault(); event.stopPropagation();
          close();
          trigger.current?.focus({preventScroll: true});
          return;
        }
        if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
        const controls = items();
        if (!controls.length) return;
        event.preventDefault(); event.stopPropagation();
        const current = controls.indexOf(document.activeElement as HTMLButtonElement);
        const next = event.key === "Home" ? 0 : event.key === "End" ? controls.length - 1
          : event.key === "ArrowDown" ? (current + 1) % controls.length
          : current <= 0 ? controls.length - 1 : current - 1;
        controls[next].focus();
      }}>
      {children}
    </div>, document.body)}
  </div>;
}
