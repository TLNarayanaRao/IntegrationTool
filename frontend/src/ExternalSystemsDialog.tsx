import { useMemo, useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { cellText, externalSystems, systemsCsv, type SystemProject } from "./externalSystems";
import type { SearchLocation } from "./projectSearch";
import "./environment-compare.css";

export default function ExternalSystemsDialog({ project, onOpen, onClose }: {
  project: SystemProject & { name: string }; onOpen: (location: SearchLocation) => void; onClose: () => void;
}) {
  const environments = Object.keys(project.properties);
  const [chosen, setChosen] = useState(() => new Set(environments));
  const [query, setQuery] = useState("");
  const [onlyProblems, setOnlyProblems] = useState(false);
  const names = environments.filter(name => chosen.has(name));
  const key = names.join("\0");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const rows = useMemo(() => externalSystems(project, names), [project, key]);
  const problem = (row: typeof rows[number]) => !!row.warning || names.some(name => ["missing", "invalid"].includes(row.cells[name].state));
  const problems = rows.filter(problem).length;
  const words = query.trim().toLowerCase();
  const visible = rows.filter(row => (!onlyProblems || problem(row)) && (!words ||
    [row.name, row.kind, row.setting, ...names.map(name => cellText(row.cells[name])), ...row.usedBy.map(use => use.name)].join(" ").toLowerCase().includes(words)));
  const download = () => {
    const url = URL.createObjectURL(new Blob(["\ufeff", systemsCsv(visible, names)], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${project.name.replace(/[^\w.-]+/g, "-") || "project"}-external-systems.csv`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare" role="dialog" aria-modal="true" aria-labelledby="external-systems-title">
      <header><h2 id="external-systems-title">External Systems</h2>
        <button type="button" aria-label="Close External Systems" onClick={onClose}><X aria-hidden="true"/></button></header>
      <div className="environment-compare-controls">
        <fieldset><legend>Environments</legend>{environments.map(name => <label key={name}><input type="checkbox" checked={chosen.has(name)}
          onChange={() => setChosen(current => { const next = new Set(current); if (!next.delete(name)) next.add(name); return next; })}/>{name}</label>)}</fieldset>
        <label>Find<input type="search" autoFocus value={query} placeholder="Host, connection or task" onChange={event => setQuery(event.target.value)}/></label>
        <fieldset><legend>Show</legend><label><input type="checkbox" checked={onlyProblems} onChange={event => setOnlyProblems(event.target.checked)}/>Only what needs a look ({problems})</label></fieldset>
      </div>
      <main>
        {!names.length ? <p>Choose at least one environment.</p>
          : !visible.length ? <p>{rows.length ? "Nothing matches." : "This project does not connect to another system."}</p>
          : <table><thead><tr><th scope="col">System</th>{names.map(name => <th scope="col" key={name}>{name}</th>)}<th scope="col">Used by</th></tr></thead>
              <tbody>{visible.map(row => <tr key={row.key}>
                <th scope="row"><button type="button" className="call-map-link" onClick={() => onOpen(row.location)}>{row.name}</button><br/>
                  <small>{row.kind} · {row.setting}</small></th>
                {names.map(name => { const value = row.cells[name];
                  return <td key={name} data-state={value.state === "missing" || value.state === "invalid" ? "missing" : value.state === "ok" ? undefined : "empty"}>{cellText(value)}</td>; })}
                <td>{row.usedBy.length ? row.usedBy.slice(0, 5).map((use, index) => <span key={index}>{index > 0 && ", "}<button type="button" className="call-map-link" onClick={() => onOpen(use.location)}>{use.name}</button></span>)
                  : "Nothing"}{row.usedBy.length > 5 && ` and ${row.usedBy.length - 5} more`}
                  {row.warning && <div><strong>Check: {row.warning}</strong></div>}</td></tr>)}</tbody></table>}
      </main>
      <footer>
        <small role="status">{rows.length} address setting{rows.length === 1 ? "" : "s"} · {problems} to check · user names and passwords are never listed</small>
        <button type="button" disabled={!visible.length} onClick={download}>Download CSV</button>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
