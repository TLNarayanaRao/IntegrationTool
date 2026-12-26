import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { downloadCsv } from "./csvDownload";
import { pickLocalFiles, projectFileExtensions } from "./projectFiles";
import { reviewAreas, reviewGroups, reviewLevels, reviewProject, reviewSize, reviewVerdict, type Review, type ReviewFinding, type ReviewLevel, type ReviewProject, type ReviewRules } from "./projectReview";
import { reviewCsv, reviewHtml } from "./projectReviewReport";
import "./environment-compare.css";
import "./project-review.css";

type Choice = { id: string; name: string };
const message = async (response: Response, fallback: string) => {
  const detail = await response.json().then(body => body?.detail, () => null);
  return typeof detail === "string" ? detail : fallback;
};
function save(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/html;charset=utf-8" })), link = document.createElement("a");
  link.href = url;
  link.download = `${name.replace(/[^\w.-]+/g, "-") || "project"}-review.html`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function ProjectReviewDialog({ project, rules, prepare, onOpen, onClose }: {
  project: ReviewProject; rules: ReviewRules;
  /** Brings a saved or exported project to the shape Studio works with. */
  prepare: (source: any) => ReviewProject; onOpen: (finding: ReviewFinding) => void; onClose: () => void;
}) {
  const [other, setOther] = useState<ReviewProject | null>(null);
  const [saved, setSaved] = useState<Choice[]>([]);
  const [loading, setLoading] = useState("");
  const [error, setError] = useState("");
  const [review, setReview] = useState<Review | null>(null);
  const [level, setLevel] = useState<ReviewLevel | "">("");
  const [area, setArea] = useState("");
  const [query, setQuery] = useState("");
  const latest = useRef(0);
  const application = other || project;

  useEffect(() => {
    const requests = new AbortController();
    fetch("/api/workspace/projects", { signal: requests.signal }).then(response => response.ok ? response.json() : [])
      .then((items: Choice[]) => setSaved(items.filter(item => item.id !== project.id))).catch(() => undefined);
    return () => requests.abort();
  }, [project.id]);
  useEffect(() => {
    setReview(null);
    // Lets the window appear first: a very large application takes a moment.
    const timer = window.setTimeout(() => {
      try { setReview(reviewProject(application, rules)); setError(""); }
      catch (failure) { console.error("MINA Review failed", failure); setError("This application could not be reviewed. Run Validate Project to see its problems."); }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [application, rules]);

  const read = async (name: string, request: () => Promise<Response>, fallback: string) => {
    const attempt = ++latest.current;
    setLoading(name); setError("");
    try {
      const response = await request();
      if (!response.ok) throw new Error(await message(response, fallback));
      const next = prepare(await response.json());
      if (attempt === latest.current) setOther(next);
    } catch (failure) {
      if (attempt === latest.current) setError((failure as Error)?.message || fallback);
    } finally { if (attempt === latest.current) setLoading(""); }
  };
  const choose = (id: string) => {
    if (!id) { latest.current++; setLoading(""); setError(""); setOther(null); return; }
    if (id === other?.id) return;
    void read(saved.find(item => item.id === id)?.name || id, () => fetch(`/api/projects/${encodeURIComponent(id)}`), "The project could not be opened.");
  };
  const chooseFile = async () => {
    const [file] = await pickLocalFiles(projectFileExtensions().join(","));
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    void read(file.name, () => fetch("/api/projects/read-file", { method: "POST", body }), "The file could not be read. Restart MINA Studio if it was updated.");
  };

  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matching = useMemo(() => (review?.findings || []).filter(item => (!area || item.area === area)
    && words.every(word => `${item.title} ${item.message} ${item.where} ${item.remedy}`.toLowerCase().includes(word))),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [review, area, words.join(" ")]);
  const visible = level ? matching.filter(item => item.level === level) : matching;
  const groups = reviewGroups(visible);
  const areas = reviewAreas.filter(name => review?.findings.some(item => item.area === name));
  const known = saved.some(item => item.id === other?.id);
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare project-review" role="dialog" aria-modal="true" aria-labelledby="project-review-title">
      <header><h2 id="project-review-title">MINA Review</h2>
        <button type="button" aria-label="Close MINA Review" onClick={onClose}><X aria-hidden="true"/></button></header>
      <main>
        <div className="environment-compare-controls">
          <label>Application<select value={other?.id ?? ""} onChange={event => choose(event.target.value)}>
            <option value="">{project.name} (open)</option>
            {other && !known && <option value={other.id}>{other.name} (file)</option>}
            {saved.map(item => <option key={item.id} value={item.id}>{item.name}{saved.some(entry => entry !== item && entry.name === item.name) || item.name === project.name ? ` (${item.id.slice(-6)})` : ""}</option>)}
          </select></label>
          <button type="button" onClick={() => void chooseFile()}>Choose a file…</button>
          <label>Area<select value={area} onChange={event => setArea(event.target.value)}><option value="">All areas</option>{areas.map(name => <option key={name}>{name}</option>)}</select></label>
          <label>Find<input type="search" autoFocus value={query} placeholder="Task, activity or problem" onChange={event => setQuery(event.target.value)}/></label>
        </div>
        {error && <p role="alert">{error}</p>}
        {loading ? <p role="status">Reading {loading}…</p> : !review ? !error && <p role="status">Reviewing {application.name}…</p> : <>
          <p className="project-review-verdict" role="status">{reviewVerdict(review.findings)}</p>
          <div className="project-review-levels" role="group" aria-label="Show">
            <button type="button" aria-pressed={!level} onClick={() => setLevel("")}>All · {matching.length}</button>
            {(Object.keys(reviewLevels) as ReviewLevel[]).map(name => <button key={name} type="button" data-level={name} aria-pressed={level === name} onClick={() => setLevel(name)}>
              {reviewLevels[name]} · {matching.filter(item => item.level === name).length}</button>)}
          </div>
          {other && <p>This application is not the open project. Open it to go to a finding.</p>}
          {!groups.length && review.findings.length > 0 && <p>Nothing matches.</p>}
          {groups.map(group => <details key={`${application.id}${group.key}`} data-level={group.level} open={group.level !== "tip" || groups.length < 4}>
            <summary><strong>{group.title}</strong> <small>{reviewLevels[group.level]} · {group.area} · {group.findings.length}</small></summary>
            <ul>{group.findings.map(item => <li key={item.id}>
              <div><p>{item.message}</p><p>{item.remedy}</p><small>{item.where}</small></div>
              {!other && (item.issue || item.location) && <button type="button" aria-label={`Open ${item.where} · ${item.message}`} onClick={() => onOpen(item)}>Open <ChevronRight aria-hidden="true"/></button>}
            </li>)}</ul>
          </details>)}
        </>}
      </main>
      <footer>
        <small>{review && !loading ? `${reviewSize(review)} · values of ${application.active_environment}` : ""}</small>
        <button type="button" disabled={!visible.length || !!loading} onClick={() => downloadCsv(application.name, "review", reviewCsv(visible))}>Download CSV</button>
        <button type="button" disabled={!review || !!loading} onClick={() => save(application.name, reviewHtml(application.name, review!, visible, new Date().toLocaleString()))}>Download report</button>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
