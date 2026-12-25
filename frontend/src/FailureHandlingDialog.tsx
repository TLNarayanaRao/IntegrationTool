import { useMemo, useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { failureHandling, failureStates, type FailureProject } from "./failureHandling";
import { csvText, downloadCsv } from "./csvDownload";
import type { SearchLocation } from "./projectSearch";
import "./environment-compare.css";

export default function FailureHandlingDialog({ project, onOpen, onClose }: {
  project: FailureProject & { name: string }; onOpen: (location: SearchLocation) => void; onClose: () => void;
}) {
  const rows = useMemo(() => failureHandling(project), [project]);
  const [query, setQuery] = useState("");
  const [onlyOpen, setOnlyOpen] = useState(false);
  const open = rows.filter(row => row.state !== "handled").length;
  const words = query.trim().toLowerCase();
  const visible = rows.filter(row => (!onlyOpen || row.state !== "handled")
    && (!words || [row.task, row.activity, row.type, row.connection, row.outcome].join(" ").toLowerCase().includes(words)));
  const download = () => downloadCsv(project.name, "failure-handling", csvText([["Task", "Activity", "Type", "Connection", "Retries", "Status", "When it fails"],
    ...visible.map(row => [row.task, row.activity, row.type, row.connection, row.retries, failureStates[row.state], row.outcome])]));
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare" role="dialog" aria-modal="true" aria-labelledby="failure-handling-title">
      <header><h2 id="failure-handling-title">Failure Handling</h2>
        <button type="button" aria-label="Close Failure Handling" onClick={onClose}><X aria-hidden="true"/></button></header>
      <div className="environment-compare-controls">
        <label>Find<input type="search" autoFocus value={query} placeholder="Task, activity or connection" onChange={event => setQuery(event.target.value)}/></label>
        <fieldset><legend>Show</legend><label><input type="checkbox" checked={onlyOpen} onChange={event => setOnlyOpen(event.target.checked)}/>Only what needs a look ({open})</label></fieldset>
      </div>
      <main>
        {!visible.length ? <p>{rows.length ? "Nothing matches." : "No activity in this project calls another system."}</p>
          : <table><thead><tr><th scope="col">Activity</th><th scope="col">Task</th><th scope="col">Retries</th><th scope="col">When it fails</th></tr></thead>
              <tbody>{visible.map(row => <tr key={row.key}>
                <th scope="row"><button type="button" className="call-map-link" onClick={() => onOpen(row.location)}>{row.activity}</button><br/>
                  <small>{[row.type, row.connection].filter(Boolean).join(" · ")}</small></th>
                <td>{row.task}</td><td>{row.retries}</td>
                <td data-state={row.state === "unhandled" ? "missing" : row.state === "handled" ? undefined : "empty"}><strong>{failureStates[row.state]}</strong><br/>{row.outcome}</td></tr>)}</tbody></table>}
      </main>
      <footer>
        <small role="status">{rows.length} call{rows.length === 1 ? "" : "s"} to other systems · {open} to look at · retries as set for {project.active_environment}</small>
        <button type="button" disabled={!visible.length} onClick={download}>Download CSV</button>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
