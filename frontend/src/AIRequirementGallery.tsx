// Requirement examples gallery for AI Build. Loaded on demand from the AI Build dialog.
import { useEffect, useMemo, useState } from "react";
import { BookOpen, LoaderCircle, Search, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { aiRequestError, readJsonBody } from "./aiRequestErrors";
import { groupTemplates, searchTemplates, type RequirementTemplate } from "./aiUnderstanding";
import "./ai-developer.css";
/** Searchable requirement examples for common integration patterns. */
export default function AIRequirementGallery({ onUse, onClose }: { onUse: (requirement: string) => void; onClose: () => void }) {
  const [templates, setTemplates] = useState<RequirementTemplate[] | null>(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/ai/templates", { signal: controller.signal }).then(async response => {
      const body = await readJsonBody(response);
      if (!response.ok || !body) throw new Error(aiRequestError(response.status, body, "The examples could not be loaded."));
      setTemplates(body.templates);
    }).catch(failure => { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "The examples could not be loaded."); });
    return () => controller.abort();
  }, []);
  const categories = useMemo(() => groupTemplates(templates ?? []).map(([name]) => name), [templates]);
  const found = useMemo(() => searchTemplates(templates ?? [], query).filter(item => !category || item.category === category), [templates, query, category]);
  return <ModalLayer className="modal-backdrop ai-gallery-backdrop" onKeyDown={event => {
    // React events bubble through the portal: keep Escape from also closing the AI Build dialog.
    if (event.key === "Escape") { event.stopPropagation(); if (query) setQuery(""); else onClose(); }
  }}>
    <div className="runtime-modal ai-gallery" role="dialog" aria-modal="true" aria-labelledby="ai-gallery-title">
      <header>
        <span><BookOpen/><b id="ai-gallery-title">Requirement examples</b></span>
        <button type="button" onClick={onClose} aria-label="Close requirement examples"><X size={16}/></button>
      </header>
      <div className="ai-gallery-search">
        <label className="ai-gallery-query"><Search size={15} aria-hidden="true"/>
          <input type="search" autoFocus value={query} maxLength={120} aria-label="Search requirement examples"
            placeholder="Search examples, for example excel mapping, kafka database, sftp" onChange={event => setQuery(event.target.value)}/>
        </label>
        <select value={category} aria-label="Example category" onChange={event => setCategory(event.target.value)}>
          <option value="">All categories</option>
          {categories.map(name => <option key={name}>{name}</option>)}
        </select>
        <small role="status">{templates ? `${found.length} of ${templates.length} examples` : ""}</small>
      </div>
      <main>
        {error && <p className="ai-builder-error" role="alert">{error}</p>}
        {!templates && !error && <p role="status"><LoaderCircle className="spin" size={14}/> Loading examples…</p>}
        {templates && !found.length && <div className="ai-gallery-empty">
          <p>No example matches. Try a system name such as Kafka, SAP or SFTP.</p>
          <button type="button" onClick={() => { setQuery(""); setCategory(""); }}>Show all examples</button>
        </div>}
        {/* One continuous grid: a heading per category would leave empty cells after each odd-sized group. */}
        {!!found.length && <ul className="ai-gallery-list">{groupTemplates(found).flatMap(([, items]) => items).map(item => <li key={item.id}>
          <em>{item.category}</em>
          <b>{item.title}</b>
          <small>{item.summary}</small>
          <p>{item.requirement}</p>
          <button type="button" aria-label={`Use this example: ${item.title}`} onClick={() => onUse(item.requirement)}>Use this example</button>
        </li>)}</ul>}
      </main>
      <footer>
        <small>Pick a pattern, then adjust names, rules and schedules in plain English.</small>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </div>
  </ModalLayer>;
}
