import { useMemo, useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { addMissingProperties, compareEnvironments, type EnvironmentProperty } from "./environmentCompare";
import "./environment-compare.css";

const labels = { missing: "Missing", type: "Different type", different: "Different value", same: "Same" };

export default function EnvironmentCompareDialog({ properties, environments, runnable, active, readOnly, onApply, onEdit, onClose }: {
  properties: Record<string, EnvironmentProperty[]>; environments: string[]; runnable: (name: string) => boolean; active: string; readOnly: boolean;
  onApply: (properties: Record<string, any[]>, added: number) => void; onEdit: (environment: string) => void; onClose: () => void;
}) {
  const [chosen, setChosen] = useState(() => new Set(environments));
  const [filter, setFilter] = useState<"changes" | "missing" | "all">("changes");
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const names = environments.filter(name => chosen.has(name));
  const key = names.join("\0");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const rows = useMemo(() => compareEnvironments(properties, names), [properties, key]);
  const missing = rows.filter(row => row.status === "missing");
  const visible = rows.filter(row => (filter === "all" || (filter === "missing" ? row.status === "missing" : row.status !== "same")) &&
    row.key.toLowerCase().includes(query.trim().toLowerCase()));
  const toggle = (name: string) => { setNotice(""); setChosen(current => { const next = new Set(current); if (!next.delete(name)) next.add(name); return next; }); };
  const addMissing = () => {
    const result = addMissingProperties(properties, names, missing.map(row => row.key), name => !runnable(name));
    onApply(result.properties, result.added);
    setNotice(`Added ${result.added} ${result.added === 1 ? "property" : "properties"}. Secrets and values only production has were added empty. Undo (Ctrl+Z) removes them.`);
  };
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare" role="dialog" aria-modal="true" aria-labelledby="environment-compare-title">
      <header><h2 id="environment-compare-title">Compare Environments</h2>
        <button type="button" aria-label="Close Compare Environments" onClick={onClose}><X aria-hidden="true"/></button></header>
      <div className="environment-compare-controls">
        <fieldset><legend>Environments</legend>{environments.map(name => <label key={name}><input type="checkbox" checked={chosen.has(name)} onChange={() => toggle(name)}/>
          {name}{name === active ? " (active)" : runnable(name) ? "" : " (not used for Run or Debug)"}</label>)}</fieldset>
        <label>Show<select value={filter} onChange={event => setFilter(event.target.value as typeof filter)}>
          <option value="changes">Differences</option><option value="missing">Missing only</option><option value="all">All properties</option></select></label>
        <label>Find property<input type="search" value={query} onChange={event => setQuery(event.target.value)}/></label>
      </div>
      <main>
        {names.length < 2 ? <p>{environments.length < 2 ? "This project has one environment. Add another environment to compare its properties." : "Choose at least two environments."}</p>
          : !visible.length ? <p>{rows.length ? filter === "all" || query ? "No matching properties." : "No differences found." : "These environments have no properties."}</p>
          : <table><thead><tr><th scope="col">Property</th>{names.map(name => <th scope="col" key={name}><button type="button" className="call-map-link" title={`Edit ${name}.properties`} onClick={() => onEdit(name)}>{name}</button></th>)}<th scope="col">Result</th></tr></thead>
              <tbody>{visible.map(row => <tr key={row.key} data-status={row.status}>
                <th scope="row">{row.key}</th>
                {names.map(name => <td key={name} data-state={row.cells[name].state}>{row.cells[name].state === "missing" ? "Not defined" : row.cells[name].state === "empty" ? "Empty" : row.cells[name].text}</td>)}
                <td>{labels[row.status]}{row.status === "type" && `: ${row.types.join(", ")}`}</td></tr>)}</tbody></table>}
      </main>
      <footer>
        <small role="status">{notice || `${rows.length} properties · ${missing.length} missing · ${rows.filter(row => row.status === "different" || row.status === "type").length} different`}</small>
        <button type="button" disabled={!environments.includes(active)} onClick={() => onEdit(active)}>Edit {active}</button>
        <button type="button" disabled={readOnly || names.length < 2 || !missing.length} onClick={addMissing}>Add missing properties</button>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
