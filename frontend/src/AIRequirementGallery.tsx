// Requirement examples gallery for AI Build. Loaded on demand from the AI Build dialog.
import { useEffect, useState } from "react";
import { BookOpen, LoaderCircle, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { aiRequestError, readJsonBody } from "./aiRequestErrors";
import { groupTemplates, type RequirementTemplate } from "./aiUnderstanding";
import "./ai-developer.css";
/** Requirement examples for common integration patterns. */
export default function AIRequirementGallery({ onUse, onClose }: { onUse: (requirement: string) => void; onClose: () => void }) {
  const [templates, setTemplates] = useState<RequirementTemplate[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/ai/templates", { signal: controller.signal }).then(async response => {
      const body = await readJsonBody(response);
      if (!response.ok || !body) throw new Error(aiRequestError(response.status, body, "The examples could not be loaded."));
      setTemplates(body.templates);
    }).catch(failure => { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "The examples could not be loaded."); });
    return () => controller.abort();
  }, []);
  return <ModalLayer className="modal-backdrop ai-gallery-backdrop" onKeyDown={event => {
    // React events bubble through the portal: keep Escape from also closing the AI Build dialog.
    if (event.key === "Escape") { event.stopPropagation(); onClose(); }
  }}>
    <div className="runtime-modal ai-gallery" role="dialog" aria-modal="true" aria-labelledby="ai-gallery-title">
      <header>
        <span><BookOpen/><b id="ai-gallery-title">Requirement examples</b></span>
        <button type="button" onClick={onClose} aria-label="Close requirement examples"><X size={16}/></button>
      </header>
      <main>
        <p className="ai-understanding-muted">Pick a pattern to start from, then adjust names, rules and schedules. Plain English works: AI Build explains how it reads your text before it builds.</p>
        {error && <p className="ai-builder-error" role="alert">{error}</p>}
        {!templates && !error && <p role="status"><LoaderCircle className="spin" size={14}/> Loading examples…</p>}
        {templates && groupTemplates(templates).map(([category, items]) => <section key={category}>
          <h3>{category}</h3>
          <ul className="ai-gallery-list">{items.map(item => <li key={item.id}>
            <b>{item.title}</b>
            <small>{item.summary}</small>
            <p>{item.requirement}</p>
            <button type="button" onClick={() => onUse(item.requirement)}>Use this example</button>
          </li>)}</ul>
        </section>)}
      </main>
      <footer><button type="button" onClick={onClose}>Close</button></footer>
    </div>
  </ModalLayer>;
}
