import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ChevronRight, ShieldCheck, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { attentionForLaunch, attentionMatches, scanAttention, type AttentionItem, type AttentionProject, type AttentionRules } from "./attention";
import type { TaskLaunch } from "./executionSetup";
import type { ValidationIssue } from "./ValidationReview";
import "./attention.css";

const PREFERENCE = "mina-attention-on-open";
/** A long list opens at once: the first items are drawn, the rest on request. */
const SHOWN = 200;
/** Set while the window is asking about a Run or Debug that would fail. */
export type AttentionLaunch = { launches: TaskLaunch[]; start: () => void };

export default function AttentionCenter<P extends AttentionProject & { id: string; name: string }>({ project, rules, open, setOpen, launch, setLaunch, locate, onFix, onTestConnections }: {
  project: P;
  rules: AttentionRules<P>;
  open: boolean;
  setOpen: (open: boolean) => void;
  launch: AttentionLaunch | null;
  setLaunch: (launch: AttentionLaunch | null) => void;
  locate: (issue: ValidationIssue) => string | undefined;
  onFix: (issue: ValidationIssue) => void;
  onTestConnections: () => void;
}) {
  const [items, setItems] = useState<AttentionItem[]>([]);
  const [showOnOpen, setShowOnOpen] = useState(() => localStorage.getItem(PREFERENCE) !== "off");
  const [filter, setFilter] = useState("");
  const [whole, setWhole] = useState(false);
  const scanned = useRef(false), started = useRef<AttentionLaunch | null>(null);

  // Projects in the background have their effects paused, so only the one in front is scanned.
  useEffect(() => {
    // Wait for a pause in editing, so typing stays quick in large projects.
    const timer = window.setTimeout(() => {
      const found = scanAttention(project, project.active_environment, rules);
      setItems(found);
      if (scanned.current) return;
      scanned.current = true;
      if (showOnOpen && found.some(item => item.blocking) && ![...document.querySelectorAll('[aria-modal="true"]')].some(item => item.getClientRects().length)) setOpen(true);
    }, scanned.current ? 700 : 300);
    return () => window.clearTimeout(timer);
  // The rules are module functions; only the project changes what is found.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project]);

  // A launch can use another environment than the active one, so it gets its own scan.
  const launchItems = useMemo(() => {
    if (!launch) return null;
    const { environment } = launch.launches[0].options;
    // Mocks stand in for connections, so a mocked run may start without them.
    const real = launch.launches.filter(item => !item.options.mockSuite);
    return { environment, items: attentionForLaunch(scanAttention(project, environment, rules), project, real.map(item => item.taskId), environment) };
  }, [launch, project, rules]);
  useEffect(() => {
    if (!launch || launchItems?.items.length || started.current === launch) return;
    started.current = launch;
    setLaunch(null);
    launch.start();
  }, [launch, launchItems, setLaunch]);

  const blocking = items.filter(item => item.blocking).length;
  const showing = launchItems?.items.length ? launchItems : open ? { environment: project.active_environment, items } : null;
  const close = () => { setLaunch(null); setOpen(false); setFilter(""); setWhole(false); };
  const debug = launch?.launches[0].mode === "debug";
  const toFix = showing?.items.filter(item => item.blocking) || [], toCheck = showing?.items.filter(item => !item.blocking) || [];

  const long = (showing?.items.length || 0) > 12;
  const section = (title: string, all: AttentionItem[]) => {
    const matching = attentionMatches(all, long ? filter : ""), rows = whole ? matching : matching.slice(0, SHOWN);
    const areas = new Map<string, AttentionItem[]>();
    for (const item of rows) areas.set(item.area, [...(areas.get(item.area) || []), item]);
    return rows.length > 0 && <section aria-label={title}>
      <h3>{title} · {matching.length === all.length ? all.length : `${matching.length} of ${all.length}`}</h3>
      {[...areas].map(([area, found]) => <div key={area} className="attention-area">
        <h4>{area}</h4>
        <ul>{found.map(item => {
          const location = locate(item);
          return <li key={item.id} data-blocking={item.blocking}>
            <div><p>{item.message}</p><small>{item.remedy}</small></div>
            {location && <button type="button" aria-label={`Fix: ${item.message}`} title={location} onClick={() => { close(); onFix(item); }}>Fix <ChevronRight aria-hidden="true"/></button>}
          </li>;
        })}</ul>
      </div>)}
      {rows.length < matching.length && <button type="button" onClick={() => setWhole(true)}>Show {matching.length - rows.length} more</button>}
    </section>;
  };

  return <>
    {items.length > 0 && <button type="button" className="attention-chip" data-blocking={blocking > 0} onClick={() => setOpen(true)}
      title={blocking ? `${blocking} to fix before running` : `${items.length} worth checking`}>
      <AlertTriangle aria-hidden="true"/> Attention · {blocking || items.length}</button>}
    {showing && <ModalLayer><section className="attention-window" role="dialog" aria-modal="true" aria-labelledby="attention-title"
      onKeyDown={event => {
        event.stopPropagation();
        if (event.key === "Escape") { close(); return; }
        if (event.key !== "Tab") return;
        const controls = event.currentTarget.querySelectorAll<HTMLElement>("button:enabled, input");
        const boundary = event.shiftKey ? controls[0] : controls[controls.length - 1];
        if (document.activeElement === boundary) { event.preventDefault(); (event.shiftKey ? controls[controls.length - 1] : controls[0])?.focus(); }
      }}>
      <header>
        {toFix.length ? <AlertTriangle aria-hidden="true"/> : <ShieldCheck aria-hidden="true"/>}
        <h2 id="attention-title">Attention<small>{project.name} · {showing.environment}</small></h2>
        <button type="button" autoFocus aria-label="Close attention" onClick={close}><X aria-hidden="true"/></button>
      </header>
      <div className="attention-results">
        <p role="status">{launch ? `${debug ? "Debug" : "This run"} would probably fail. Fix ${toFix.length === 1 ? "this" : "these"} first:`
          : toFix.length ? "Some things still need to be set up before this project can run."
          : toCheck.length ? "Nothing stops this project from running. A few things are worth checking."
          : `Nothing is missing. The project is ready to run in ${showing.environment}.`}</p>
        {long && <label className="attention-filter">Find a problem
          <input type="search" value={filter} placeholder="Activity, task or words of the message" onChange={event => setFilter(event.target.value)}/></label>}
        {long && filter.trim() && !attentionMatches(showing.items, filter).length && <p role="status">Nothing matches.</p>}
        {section("Fix before running", toFix)}
        {section("Worth checking", toCheck)}
      </div>
      <footer>
        {!launch && <label><input type="checkbox" checked={showOnOpen} onChange={event => {
          setShowOnOpen(event.target.checked);
          localStorage.setItem(PREFERENCE, event.target.checked ? "on" : "off");
        }}/> Show when I open a project with something to fix</label>}
        {!launch && project.resources.length > 0 && <button type="button" onClick={() => { close(); onTestConnections(); }}>Test connections</button>}
        {launch && <button type="button" onClick={() => { const { start } = launch; close(); start(); }}>{debug ? "Debug anyway" : "Run anyway"}</button>}
        <button type="button" onClick={close}>{launch ? "Cancel" : "Close"}</button>
      </footer>
    </section></ModalLayer>}
  </>;
}
