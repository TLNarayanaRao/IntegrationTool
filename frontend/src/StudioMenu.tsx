import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ChevronRight, type LucideIcon } from "lucide-react";
import type { StudioCommand } from "./StudioCommands";
import { menuColumns } from "./menuColumns";

const moveFocus = (key: string, controls: HTMLButtonElement[]) => {
  const current = controls.indexOf(document.activeElement as HTMLButtonElement);
  const next = key === "Home" ? 0 : key === "End" ? controls.length - 1
    : key === "ArrowDown" ? (current + 1) % controls.length
    : current <= 0 ? controls.length - 1 : current - 1;
  controls[next]?.focus();
};

/** A menu's commands, side by side in two columns when one would run off a laptop screen. */
export function MenuCommands({ commands, dismiss }: { commands: readonly StudioCommand[]; dismiss: () => void }) {
  const list = (items: readonly StudioCommand[]) => items.map(command => <Fragment key={command.label}>
    {command.section && <b>{command.section}</b>}
    <button type="button" disabled={!!command.disabled} title={typeof command.disabled === "string" ? command.detail : undefined} onClick={() => { dismiss(); command.action(); }}>
      <command.icon/><span><b>{command.label}</b><small>{typeof command.disabled === "string" ? command.disabled : command.detail}</small></span>{command.shortcut && <kbd>{command.shortcut}</kbd>}
    </button></Fragment>);
  const columns = menuColumns(commands);
  return columns.length === 1 ? <>{list(commands)}</>
    : <>{columns.map(items => <div key={items[0].label} className="menu-column">{list(items)}</div>)}</>;
}

/** One menu entry whose arrow opens a second panel beside the menu. */
export function StudioSubMenu({ label, detail, icon: Icon, children }: {
  label: string;
  detail: string;
  icon: LucideIcon;
  children: ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const items = () => Array.from(popup.current?.querySelectorAll<HTMLButtonElement>("button:enabled") || []);
  useLayoutEffect(() => {
    const anchor = trigger.current, panel = popup.current, menu = anchor?.closest<HTMLElement>(".studio-top-menu");
    if (!open || !anchor || !panel || !menu) return;
    const place = () => {
      const margin = 8, parent = menu.getBoundingClientRect(), row = anchor.getBoundingClientRect();
      const set = (property: string, value: string) => panel.style.setProperty(property, value, "important");
      set("bottom", "auto");
      set("max-height", `${window.innerHeight - margin * 2}px`);
      const width = panel.offsetWidth, right = parent.right + 4, left = parent.left - width - 4;
      // Right of the menu; left of it, or against the window edge, when the right side has no room.
      set("left", `${right + width + margin <= window.innerWidth ? right : left >= margin ? left : Math.max(margin, window.innerWidth - width - margin)}px`);
      set("top", `${Math.max(margin, Math.min(row.top, window.innerHeight - panel.offsetHeight - margin))}px`);
    };
    place();
    (panel.querySelector<HTMLButtonElement>('button[aria-pressed="true"]') ?? items()[0] ?? panel).focus({ preventScroll: false });
    window.addEventListener("resize", place);
    menu.addEventListener("scroll", place);
    return () => { window.removeEventListener("resize", place); menu.removeEventListener("scroll", place); };
  }, [open]);
  const collapse = () => { setOpen(false); trigger.current?.focus({ preventScroll: true }); };
  return <>
    <button ref={trigger} type="button" aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen(value => !value)}
      onKeyDown={event => { if (event.key === "ArrowRight" && !open) { event.preventDefault(); event.stopPropagation(); setOpen(true); } }}>
      <Icon/><span><b>{label}</b><small>{detail}</small></span><ChevronRight className="studio-sub-menu-arrow" aria-hidden="true"/>
    </button>
    {open && createPortal(<div ref={popup} id={id} role="group" aria-label={label} tabIndex={-1}
      className="menu-dropdown glossy-menu studio-top-menu command-menu studio-sub-menu"
      onKeyDown={event => {
        if (event.key === "Escape" || event.key === "ArrowLeft") { event.preventDefault(); event.stopPropagation(); collapse(); return; }
        if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
        event.preventDefault(); event.stopPropagation();
        moveFocus(event.key, items());
      }}>{children}</div>, document.body)}
  </>;
}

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

  const dismiss = useRef(close);
  dismiss.current = close;
  useEffect(() => {
    if (!open) return;
    // Captured on the way down, so a click closes the menu even where the canvas or a
    // panel handles the click itself or cannot take the focus.
    const outside = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Element) || popup.current?.contains(target) || trigger.current?.contains(target) || target.closest(".studio-sub-menu")) return;
      dismiss.current();
    };
    const leave = () => dismiss.current();
    document.addEventListener("pointerdown", outside, true);
    window.addEventListener("blur", leave);
    return () => { document.removeEventListener("pointerdown", outside, true); window.removeEventListener("blur", leave); };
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
        if (event.relatedTarget && event.relatedTarget !== trigger.current && !event.currentTarget.contains(event.relatedTarget)
          && !event.relatedTarget.closest(".studio-sub-menu")) close();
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
        moveFocus(event.key, controls);
      }}>
      {children}
    </div>, document.body)}
  </div>;
}
