import React, { useEffect, useMemo, useRef, useState } from "react";
import ViewportMenu from "./ViewportMenu";
import { connectedMappings, dataPanelPath, impreciseMappingCount, preciseMappings, traceExpression, type MappingLink, type TraceSource } from "./mappingSourceTrace";

/** The row that was right-clicked last; the mapping menu opens for it. */
let clicked: { links: () => MappingLink[]; show: (links: MappingLink[]) => void } | undefined;

export function ConnectedMappingItem({ close }: { close: () => void }) {
  const row = clicked, links = row?.links() || [];
  return <button type="button" disabled={!links.length} title={links.length ? "Highlight this mapping in the Data panel and the target fields" : "This field has no mapped source"}
    onClick={() => { close(); row?.show(links); }}>Connected Mapping{links.length > 1 && ` (${links.length})`}</button>;
}

/** Let React show the result of a click before the panel is read again. */
const rendered = () => new Promise<void>(resolve => setTimeout(resolve, 0));
const onScreen = (node?: Element | null) => node instanceof HTMLElement && node.offsetParent !== null ? node : undefined;

/** Bring a Data panel field on screen, opening whatever hides it. */
async function revealSource(container: HTMLElement, expression: string): Promise<HTMLElement | undefined> {
  const pane = container.querySelector<HTMLElement>(".source-pane");
  if (!pane) return undefined;
  const dataTab = pane.querySelector<HTMLElement>(".source-tabs button");
  if (dataTab && !dataTab.classList.contains("active")) { dataTab.click(); await rendered(); }
  const search = pane.querySelector<HTMLInputElement>(".source-search");
  if (search?.value) {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(search, "");
    search.dispatchEvent(new Event("input", { bubbles: true })); await rendered();
  }
  const wanted = dataPanelPath(expression);
  for (let step = 0; step < 40; step++) {
    const nodes = new Map(Array.from(pane.querySelectorAll<HTMLElement>("[data-expression]")).map(node => [node.dataset.expression, node]));
    let path = wanted, node = nodes.get(`\${${path}}`);
    while (!node && path.includes(".")) { path = path.slice(0, path.lastIndexOf(".")); node = nodes.get(`\${${path}}`); }
    const section = node?.closest<HTMLDetailsElement>("details:not([open])");
    if (section) section.open = true;
    else if (path === wanted) return onScreen(node);
    else {
      const toggle = node?.querySelector<HTMLElement>('[aria-expanded="false"]');
      if (!toggle) return undefined;
      toggle.click();
    }
    await rendered();
  }
  return undefined;
}

const NO_CONNECTIONS = {};
export function MappingConnections({ root, mappings, inherited = NO_CONNECTIONS, sources, targetRows, collapsed }: { root: React.RefObject<HTMLDivElement | null>; mappings: Record<string, string[]>; inherited?: Record<string, string>; sources: TraceSource[]; targetRows: unknown[]; collapsed: Set<string> }) {
  const [paths, setPaths] = useState<Array<{ key: string; d: string; inherited: boolean }>>([]);
  const [focus, setFocus] = useState<{ keys: Set<string>; note: string } | null>(null);
  const [sourceMenu, setSourceMenu] = useState<{ x: number; y: number; label: string } | null>(null);
  const latest = useRef({ mappings, inherited, sources });
  latest.current = { mappings, inherited, sources };
  useEffect(() => {
    const container = root.current as HTMLElement | null;
    if (!container) return;
    let request = 0;
    const clear = () => { request++; container.querySelectorAll("[data-connected-mapping]").forEach(node => node.removeAttribute("data-connected-mapping")); setFocus(null); };
    const show = async (links: MappingLink[]) => {
      clear();
      const current = request;
      const targets = new Map(Array.from(container.querySelectorAll<HTMLElement>("[data-target]")).map(node => [node.dataset.target, node]));
      const targetNodes = [...new Set(links.map(link => link.target))].map(target => onScreen(targets.get(target))).filter((node): node is HTMLElement => !!node);
      const missing: string[] = [], sourceNodes: HTMLElement[] = [];
      for (const source of new Set(links.map(link => link.source))) {
        const node = await revealSource(container, source);
        if (node) sourceNodes.push(node); else missing.push(dataPanelPath(source));
      }
      if (current !== request) return;
      targetNodes.forEach(node => { node.dataset.connectedMapping = "target"; });
      sourceNodes.forEach(node => { node.dataset.connectedMapping = "source"; });
      targetNodes[0]?.scrollIntoView({ block: "center", inline: "nearest" });
      sourceNodes[0]?.scrollIntoView({ block: "center", inline: "nearest" });
      setFocus({ keys: new Set(links.map(link => `${link.target}:${link.source}`)),
        note: missing.length ? `${missing.join(", ")} is not listed in the Data panel.` : "" });
    };
    const onContextMenu = (event: MouseEvent) => {
      const at = event.target instanceof Element ? event.target : null;
      const source = at?.closest<HTMLElement>(".source-pane [data-expression]"), row = at?.closest<HTMLElement>("[data-input-row]");
      if (!source && !row) return;
      clear();
      const key = source ? { expression: source.dataset.expression } : { target: row!.dataset.target || "" };
      clicked = { show: links => void show(links), links: () => connectedMappings(key, latest.current.mappings, latest.current.inherited, latest.current.sources) };
      if (source?.dataset.expression?.startsWith("${")) {
        event.preventDefault();
        setSourceMenu({ x: event.clientX, y: event.clientY, label: source.querySelector("b")?.textContent || "" });
      }
    };
    const onPointer = (event: Event) => { if (!(event.target instanceof Element && event.target.closest(".mapping-context-menu"))) clear(); };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") clear(); };
    container.addEventListener("contextmenu", onContextMenu, true);
    document.addEventListener("pointerdown", onPointer, true); document.addEventListener("keydown", onKey, true);
    return () => { clicked = undefined; container.removeEventListener("contextmenu", onContextMenu, true); document.removeEventListener("pointerdown", onPointer, true); document.removeEventListener("keydown", onKey, true); };
  }, [root]);
  useEffect(() => {
    const container = root.current as HTMLElement | null;
    if (!container) return;
    let frame = 0;
    const draw = () => {
      cancelAnimationFrame(frame); frame = requestAnimationFrame(() => {
        const box = container.getBoundingClientRect(), sourceNodes = new Map(Array.from(container.querySelectorAll<HTMLElement>("[data-expression]")).map(item => [item.dataset.expression, item])), targetNodes = new Map(Array.from(container.querySelectorAll<HTMLElement>("[data-target]")).map(item => [item.dataset.target, item]));
        // A collapsed source still shows its arrow, from the closest visible parent.
        const sourceNode = (expression: string, exact: boolean) => {
          let path = dataPanelPath(expression);
          for (;;) {
            const node = sourceNodes.get(`\${${path}}`);
            const shown = onScreen(node) || (exact ? undefined : onScreen(node?.closest("details:not([open])")?.querySelector("summary")));
            if (shown || exact || !path.includes(".")) return shown;
            path = path.slice(0, path.lastIndexOf("."));
          }
        };
        const next: Array<{ key: string; d: string; inherited: boolean }> = [];
        const drawn = new Set<string>();
        const connect = (target: string, expression: string, copied: boolean) => {
          const destination = onScreen(targetNodes.get(target));
          if (!destination) return;
          for (const candidate of traceExpression(expression, sources)) {
            // ${last.id} and ${Fetch.id} can be the same field: one line is enough.
            const key = `${target}:${candidate}`, source = drawn.has(key) ? undefined : sourceNode(candidate, copied);
            if (!source) continue;
            drawn.add(key);
            const a = source.getBoundingClientRect(), b = destination.getBoundingClientRect(), x1 = a.right - box.left, y1 = a.top + a.height / 2 - box.top, x2 = b.left - box.left + 8, y2 = b.top + b.height / 2 - box.top, bend = Math.max(35, (x2 - x1) * .42);
            next.push({ key, inherited: copied, d: `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}` });
          }
        };
        for (const [target, expressions] of Object.entries(mappings || {})) for (const expression of expressions) connect(target, expression, false);
        for (const [target, expression] of Object.entries(inherited)) connect(target, expression, true);
        setPaths(previous => previous.length === next.length && previous.every((path, index) => path.key === next[index].key && path.d === next[index].d) ? previous : next);
      });
    };
    draw(); const observer = new ResizeObserver(draw); observer.observe(container); container.addEventListener("scroll", draw, true); container.addEventListener("toggle", draw, true); window.addEventListener("resize", draw);
    return () => { cancelAnimationFrame(frame); observer.disconnect(); container.removeEventListener("scroll", draw, true); container.removeEventListener("toggle", draw, true); window.removeEventListener("resize", draw); };
  }, [root, mappings, inherited, sources, targetRows, collapsed]);
  return <><svg className={`field-mapping-lines${focus ? " has-connected-mapping" : ""}`} aria-hidden="true">{paths.map((path) => <g key={path.key} className={[path.inherited && "inherited-mapping-line", focus?.keys.has(path.key) && "connected-mapping-line"].filter(Boolean).join(" ") || undefined}><path className="mapping-line-glow" d={path.d}/><path d={path.d}/></g>)}</svg>
    {focus?.note && <p className="connected-mapping-note" role="status">{focus.note}</p>}
    {sourceMenu && <ViewportMenu className="mapping-context-menu" aria-label="Data field commands" role="group" x={sourceMenu.x} y={sourceMenu.y} close={() => setSourceMenu(null)}>
      <header><span><b>{sourceMenu.label}</b></span></header><ConnectedMappingItem close={() => setSourceMenu(null)}/>
    </ViewportMenu>}</>;
}

/** Drops name the exact source activity; typed expressions stay as typed. */
export function usePreciseDrops(commit: (value: any) => void, sources: TraceSource[]) {
  const dropping = useRef(false);
  const set = (value: any) => commit(dropping.current ? preciseMappings(value, sources) : value);
  const onDropCapture = () => { dropping.current = true; setTimeout(() => { dropping.current = false; }, 0); };
  return { set, setPrecise: (value: any) => commit(preciseMappings(value, sources)), onDropCapture };
}

export function ExactSourceButton({ mappings, sources, apply }: { mappings: any; sources: TraceSource[]; apply: (value: any) => void }) {
  const count = useMemo(() => impreciseMappingCount(mappings, sources), [mappings, sources]);
  return count ? <button type="button" className="edit-input-mapping" title="Replace last and task input with the name of the activity that supplies the value. Results stay the same."
    onClick={() => apply(mappings)}>Name exact sources ({count})</button> : null;
}
