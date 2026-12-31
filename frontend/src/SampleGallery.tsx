// The installed sample projects, tool examples and MYPYUnit cases.
import { useEffect, useId, useRef, useState } from "react";
import { AlertTriangle, Blocks, CirclePlay, FolderOpen, LoaderCircle, Package, Search, ShieldCheck } from "lucide-react";
import ModalLayer from "./ModalLayer";
import ToolSampleCards from "./ToolSampleCards";
import type { ToolSample } from "./toolSamples";
import { isRouterSample } from "./routerSample";
import { mypyUnitSampleCards } from "./mypyUnitSampleCards";

type SampleProject = { id: string; name: string; category: string; description: string; activities: string[]; file: string; ready: boolean; family?: string; kit?: string };
const sampleTabs = ["Projects", "Tools", "MYPYUnit"] as const;
export default function SampleGallery({ onClose, onImport, onTryTool, installed, routerStarters, prepareRouter, newId }: {
  onClose: () => void;
  onImport: (file: File, destination?: undefined, mypyUnitSuite?: string) => Promise<unknown>;
  onTryTool: (sample: ToolSample) => void;
  /** Whether this Studio has the activities of a sample. */
  installed: (activities: string[]) => boolean;
  routerStarters: { key: string; label: string }[];
  /** The Router template with the chosen activity as its starter. */
  prepareRouter: (project: any, starter: string) => any;
  newId: () => string;
}) {
  const [samples, setSamples] = useState<SampleProject[]>([]), [search, setSearch] = useState(""), [loading, setLoading] = useState(true), [opening, setOpening] = useState(""), [error, setError] = useState("");
  const [routerSample, setRouterSample] = useState<SampleProject | null>(null);
  const [tab, setTab] = useState<(typeof sampleTabs)[number]>("Projects");
  const [importing, setImporting] = useState(false);
  const sampleRequest = useRef<{ controller: AbortController; importing: boolean } | null>(null);
  const tabsId = useId();
  useEffect(() => {
    const controller = new AbortController();
    fetch(`/samples/catalog.json?v=${encodeURIComponent(String(import.meta.env.VITE_APP_VERSION || "current"))}`, { cache: "no-store", signal: controller.signal }).then((response) => {
      if (!response.ok) throw new Error("The installed sample catalog is unavailable.");
      return response.json();
    }).then((items: SampleProject[]) => {
      if (controller.signal.aborted) return;
      const byName = new Intl.Collator("en", { numeric: true, sensitivity: "base" });
      setSamples(items.sort((a, b) => byName.compare(a.name, b.name)));
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => {
      controller.abort();
      sampleRequest.current?.controller.abort();
    };
  }, []);
  const visible = samples.filter((sample) => installed(sample.activities) && `${sample.name} ${sample.category} ${sample.description} ${sample.activities.join(" ")}`.toLowerCase().includes(search.trim().toLowerCase()));
  const visibleTests = mypyUnitSampleCards.filter(card => [card.title, card.description, ...card.cases].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  const closeGallery = () => {
    if (sampleRequest.current?.importing) return;
    sampleRequest.current?.controller.abort();
    onClose();
  };
  const loadSample = async (label: string, download: (signal: AbortSignal) => Promise<{ file: File; suite?: string }>, importError: string) => {
    if (sampleRequest.current) return;
    const request = { controller: new AbortController(), importing: false };
    sampleRequest.current = request;
    const { signal } = request.controller;
    setOpening(label);
    setError("");
    try {
      const { file, suite } = await download(signal);
      signal.throwIfAborted();
      request.importing = true;
      setImporting(true);
      if (!await onImport(file, undefined, suite)) throw new Error(importError);
      onClose();
    } catch (reason) {
      if (!signal.aborted) setError(reason instanceof Error ? reason.message : importError);
    } finally {
      sampleRequest.current = null;
      if (!signal.aborted) {
        setOpening("");
        setImporting(false);
      }
    }
  };
  const open = (sample: SampleProject, starter?: string) =>
    loadSample(sample.id, async signal => {
      const response = await fetch(sample.file, { cache: "no-store", signal });
      if (!response.ok) throw new Error(`Unable to load installed sample ${sample.name}.`);
      const original = await response.json();
      const project = starter ? prepareRouter(original, starter) : original;
      // Opening a sample creates a new project; keep an earlier edited copy intact.
      project.id = `${sample.id}-${newId()}`;
      // "Sample · Orders" would otherwise become "Sample---Orders" as an object name.
      project.name = String(project.name || sample.name).replace(/\s+[·–—-]\s+/g, " ");
      return { file: new File([JSON.stringify(project)], `${sample.id}.json`, { type: "application/json" }) };
    }, "Unable to create the sample project. Check the Studio log for details.");
  const openTest = (card: (typeof mypyUnitSampleCards)[number]) =>
    loadSample(card.title, async signal => {
      const [projectResponse, suiteResponse] = await Promise.all([
        fetch("/samples/mypyunit-test-workbench.json", { signal }), fetch("/samples/mypyunit-test-workbench-suite.json", { signal }),
      ]);
      if (!projectResponse.ok || !suiteResponse.ok) throw new Error("The installed MYPYUnit sample files could not be loaded.");
      const [project, suite] = await Promise.all([projectResponse.json(), suiteResponse.json()]);
      const cases = card.cases.map(name => suite.cases.find((item: {name: string}) => item.name === name));
      if (cases.some(item => !item)) throw new Error("The selected example is missing a test case.");
      project.id = `sample-mypyunit-${newId()}`;
      project.name = `MYPYUnit ${card.title}`;
      project.active_task_id = cases[0].task;
      const file = new File([JSON.stringify(project)], "mypyunit-test-workbench.json", {type: "application/json"});
      return { file, suite: JSON.stringify({cases}, null, 2) };
    }, "Unable to open the MYPYUnit project. Check the Studio log for details.");
  const back = () => {setRouterSample(null); setError("");};
  return <ModalLayer className="modal-backdrop sample-gallery-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) closeGallery(); }}
    onKeyDown={event => {if (event.key === "Escape") {event.stopPropagation(); if (routerSample && !opening) back(); else closeGallery();}}}>
    <div className={`sample-gallery${routerSample ? " router-starter-picker" : ""}`} role="dialog" aria-modal="true" aria-labelledby="sample-gallery-title">
    <div className="sample-gallery-header"><span><Blocks/><span><b id="sample-gallery-title">{routerSample ? "Choose a Router starter" : "Installed samples"}</b><small>{routerSample ? routerSample.name : "Explore editable projects, tools and tests bundled with MINA Studio"}</small></span></span><button aria-label="Close samples" onClick={closeGallery} disabled={importing}>×</button></div>
    {routerSample ? <>
      <p className="router-starter-description">Choose an activity to import Router as a Starter Task. Use Import as is to keep Router callable as a Subtask.</p>
      <div className="sample-gallery-content router-starter-options">{routerStarters.map((starter, index) =>
        <button type="button" key={starter.key} autoFocus={index === 0} disabled={!!opening} onClick={() => void open(routerSample, starter.key)}>{starter.label}</button>)}
      </div>
      <div className="sample-gallery-footer"><span role="status">{opening ? "Importing Router…" : "Configure the selected transport before running."}</span><button type="button" onClick={back} disabled={!!opening}>Back</button><button type="button" onClick={() => void open(routerSample)} disabled={!!opening}>Import as is</button></div>
    </> : <>
    <div className="sample-gallery-search">
      <div className="sample-gallery-tabs" role="tablist" aria-label="Sample type" onKeyDown={event => {
        if (opening || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const direction = event.key === "ArrowLeft" ? -1 : 1;
        const next = event.key === "Home" ? sampleTabs[0] : event.key === "End" ? sampleTabs[sampleTabs.length - 1]
          : sampleTabs[(sampleTabs.indexOf(tab) + direction + sampleTabs.length) % sampleTabs.length];
        setTab(next); setSearch("");
        document.getElementById(tabsId + next)?.focus();
      }}>
        {sampleTabs.map(name => <button type="button" role="tab" id={tabsId + name} key={name}
          aria-selected={tab === name} aria-controls={tabsId + "-panel"} tabIndex={tab === name ? 0 : -1} disabled={!!opening}
          onClick={() => { setTab(name); setSearch(""); }}>{name}</button>)}
      </div>
      <Search/><input autoFocus value={search} onChange={(event) => setSearch(event.target.value)}
        aria-label={tab === "Tools" ? "Search tool examples" : tab === "MYPYUnit" ? "Search MYPYUnit cases" : "Search sample projects"}
        placeholder={tab === "Tools" ? "Search tool examples…" : tab === "MYPYUnit" ? "Search MYPYUnit cases…" : "Search samples, activities, or technologies…"}/>
    </div>
    <div className="sample-gallery-content" key={tab} role="tabpanel" id={tabsId + "-panel"} aria-labelledby={tabsId + tab} tabIndex={0}>
      {tab === "MYPYUnit" ? (visibleTests.length ? visibleTests.map(card => <article key={card.title}>
        <div className="sample-card-heading"><span><ShieldCheck/></span><div><h3>{card.title}</h3></div></div>
        <p>{card.description}</p>
        <div className="sample-activities">{card.cases.map(name => <code key={name}>{name}</code>)}</div>
        <button type="button" disabled={!!opening} onClick={() => void openTest(card)}>{opening === card.title ? <><LoaderCircle/> Opening…</> : <><CirclePlay/> Try in MYPYUnit</>}</button>
      </article>) : <div className="sample-gallery-empty">No MYPYUnit cases match your search.</div>) : tab === "Tools" ? <ToolSampleCards search={search} onTry={sample => { onClose(); onTryTool(sample); }}/> : loading ? <div className="sample-gallery-empty"><LoaderCircle/> Loading installed samples…</div> : visible.map((sample) => <article key={sample.id}>
      <div className="sample-card-heading"><span><Package/></span><div><em>{sample.category}</em><h3>{sample.name}</h3></div><i className={sample.ready ? "ready" : "setup"}>{sample.ready ? "READY TO RUN" : "CONNECTION SETUP"}</i></div>
      <p>{sample.description}</p>
      <div className="sample-activities">{sample.activities.map((activity) => <code key={activity}>{activity}</code>)}</div>
      <button disabled={!!opening} onClick={() => {setError(""); if (isRouterSample(sample)) setRouterSample(sample); else void open(sample);}}>{opening === sample.id ? <><LoaderCircle/> Opening…</> : <><FolderOpen/> {isRouterSample(sample) ? "Choose Router starter" : "Open editable sample"}</>}</button>
      {sample.kit && <a className="sample-kit-download" href={sample.kit} download>Download sample kit</a>}
    </article>)}{tab === "Projects" && !loading && !visible.length && <div className="sample-gallery-empty">No installed samples match your search.</div>}</div>
    <div className="sample-gallery-footer">{tab === "Projects" ? <><span>Each opening creates a separate editable project. API examples use public local-only demo credentials; secure examples need certificate setup.</span><a href="/samples/http-rest/README.md" download="MINA-API-Samples-Guide.md">API setup guide</a><a href="/samples/http-rest/MINA-HTTP-REST-Examples.zip" download>Download API helper kit</a></> : <span>{tab === "MYPYUnit" ? "Open a case to load its project and test suite. Choose Run suite when you are ready." : "Open the matching command from Studio’s Tools menu to try an example."}</span>}<button onClick={closeGallery} disabled={importing}>Close</button></div></>}{tab !== "Tools" && error && <p className="sample-gallery-error" role="alert"><AlertTriangle/>{error}</p>}
  </div></ModalLayer>;
}
