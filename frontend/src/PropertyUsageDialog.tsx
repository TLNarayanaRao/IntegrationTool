import { useMemo, useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { csvText, downloadCsv } from "./csvDownload";
import { propertyUsage, propertyUsageCsv, stateText, type PropertyUsageRow } from "./propertyUsage";
import type { SearchLocation, SearchProject } from "./projectSearch";
import "./environment-compare.css";

const SHOWN = 6;

function Uses({ row, onOpen }: { row: PropertyUsageRow; onOpen: (location: SearchLocation) => void }) {
  const [all, setAll] = useState(false);
  if (!row.uses.length) return stateText[row.state];
  return <ul className="property-usage-list">
    {(all ? row.uses : row.uses.slice(0, SHOWN)).map(use => <li key={use.key}>
      <button type="button" className="call-map-link" title={use.detail} onClick={() => onOpen(use.location)}>{use.name}</button> <small>{use.kind} · {use.detail}</small></li>)}
    {!all && row.uses.length > SHOWN && <li><button type="button" className="call-map-link" onClick={() => setAll(true)}>Show {row.uses.length - SHOWN} more</button></li>}
  </ul>;
}

export default function PropertyUsageDialog({ project, onOpen, onClose }: {
  project: SearchProject & { name: string }; onOpen: (location: SearchLocation) => void; onClose: () => void;
}) {
  const environments = Object.keys(project.properties);
  const [environment, setEnvironment] = useState(environments.includes(project.active_environment) ? project.active_environment : environments[0] || "");
  const [show, setShow] = useState("");
  const [query, setQuery] = useState("");
  const rows = useMemo(() => propertyUsage(project), [project]);
  const words = query.trim().toLowerCase();
  const visible = rows.filter(row => (!show || (show === "missing" ? row.missing.length > 0 : row.state === show)) &&
    (!words || [row.key, row.values[environment], ...row.uses.flatMap(use => [use.name, use.detail])].join(" ").toLowerCase().includes(words)));
  const count = (state: string) => rows.filter(row => row.state === state).length;
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare" role="dialog" aria-modal="true" aria-labelledby="property-usage-title">
      <header><h2 id="property-usage-title">Property Usage</h2>
        <button type="button" aria-label="Close Property Usage" onClick={onClose}><X aria-hidden="true"/></button></header>
      <div className="environment-compare-controls">
        <label>Find<input type="search" autoFocus value={query} placeholder="Property, value or activity" onChange={event => setQuery(event.target.value)}/></label>
        <label>Values of<select value={environment} onChange={event => setEnvironment(event.target.value)}>{environments.map(name => <option key={name}>{name}</option>)}</select></label>
        <label>Show<select value={show} onChange={event => setShow(event.target.value)}>
          <option value="">All properties ({rows.length})</option><option value="used">Used ({count("used")})</option><option value="unused">No direct use ({count("unused")})</option>
          <option value="undefined">Used but not defined ({count("undefined")})</option>
          <option value="missing">Missing from an environment ({rows.filter(row => row.missing.length).length})</option></select></label>
      </div>
      <main>
        {!visible.length ? <p>{rows.length ? "Nothing matches." : "This project has no properties."}</p>
          : <table><thead><tr><th scope="col">Property</th><th scope="col">Value in {environment}</th><th scope="col">Used in</th></tr></thead>
              <tbody>{visible.map(row => { const home = environments.find(name => !row.missing.includes(name));
                return <tr key={row.key}>
                  <th scope="row">{home ? <button type="button" className="call-map-link" title="Open this property"
                    onClick={() => onOpen({ kind: "property", key: row.key, environment: row.missing.includes(environment) ? home : environment })}>{row.key}</button> : row.key}
                    <br/><small>{row.type || "Not defined in any environment"}</small></th>
                  <td data-state={row.missing.includes(environment) ? "missing" : row.values[environment] === "empty" ? "empty" : undefined}>
                    {row.missing.includes(environment) ? "Not defined" : row.values[environment]}
                    {home && row.missing.length > 0 && <><br/><small>Missing from {row.missing.join(", ")}</small></>}</td>
                  <td><Uses row={row} onOpen={onOpen}/></td></tr>; })}</tbody></table>}
      </main>
      <footer>
        <small role="status">{rows.length} {rows.length === 1 ? "property" : "properties"} · {count("used")} used · {count("unused")} without a direct use · {count("undefined")} not defined · a script can still read a property by name</small>
        <button type="button" disabled={!visible.length} onClick={() => downloadCsv(project.name, "property-usage", csvText(propertyUsageCsv(visible, environment)))}>Download CSV</button>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
