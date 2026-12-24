import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { checkConnections, type CheckedConnection, type ConnectionCheck } from "./connectionChecks";
import "./environment-compare.css";

const labels = { waiting: "Not tested", testing: "Testing", ok: "Connected", failed: "Failed", incomplete: "Not set up", stopped: "Stopped" };

export default function ConnectionTestDialog({ connections, properties, environments, active, typeLabel, missingFields, onEdit, onClose }: {
  connections: CheckedConnection[]; properties: Record<string, { key: string; value: unknown }[]>; environments: string[]; active: string;
  typeLabel: (connection: CheckedConnection) => string; missingFields: (connection: CheckedConnection) => string[];
  onEdit: (id: string, environment: string) => void; onClose: () => void;
}) {
  const [environment, setEnvironment] = useState(active);
  const [checks, setChecks] = useState<Record<string, ConnectionCheck>>({});
  const [running, setRunning] = useState(false);
  const run = useRef<AbortController | null>(null);
  useEffect(() => () => run.current?.abort(), []);
  const start = async (selected: CheckedConnection[]) => {
    const controller = new AbortController();
    run.current = controller;
    setRunning(true);
    setChecks(current => ({ ...current, ...Object.fromEntries(selected.map(item => [item.id, { state: "waiting" as const, message: "Waiting…" }])) }));
    await checkConnections(selected, properties[environment] || [], missingFields, (id, check) => {
      if (run.current === controller) setChecks(current => ({ ...current, [id]: check }));
    }, controller.signal);
    if (run.current === controller) setRunning(false);
  };
  const count = (state: ConnectionCheck["state"]) => connections.filter(item => checks[item.id]?.state === state).length;
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare" role="dialog" aria-modal="true" aria-labelledby="connection-test-title">
      <header><h2 id="connection-test-title">Test All Connections</h2>
        <button type="button" aria-label="Close Test All Connections" onClick={onClose}><X aria-hidden="true"/></button></header>
      <div className="environment-compare-controls">
        <label>Environment<select value={environment} disabled={running} onChange={event => { setEnvironment(event.target.value); setChecks({}); }}>
          {environments.map(name => <option key={name}>{name}</option>)}</select></label>
      </div>
      <main>
        {!connections.length ? <p>This project has no shared connections.</p>
          : <table><thead><tr><th scope="col">Connection</th><th scope="col">Type</th><th scope="col">Result</th><th scope="col">Details</th><th scope="col">Actions</th></tr></thead>
              <tbody>{connections.map(item => { const check = checks[item.id] || { state: "waiting" as const, message: "" }; return <tr key={item.id}>
                <th scope="row">{item.name}</th><td>{typeLabel(item)}</td>
                <td data-check={check.state}>{labels[check.state]}</td><td>{check.message}</td>
                <td><button type="button" disabled={running} aria-label={`Test ${item.name}`} onClick={() => void start([item])}>Test</button>{" "}
                  <button type="button" disabled={running} aria-label={`Edit ${item.name}`} onClick={() => onEdit(item.id, environment)}>Edit</button></td></tr>; })}</tbody></table>}
      </main>
      <footer>
        <small role="status">{connections.length} connections · {count("ok")} connected · {count("failed")} failed · {count("incomplete")} not set up</small>
        {running ? <button type="button" onClick={() => run.current?.abort()}>Stop</button>
          : <button type="button" disabled={!connections.length} onClick={() => void start(connections)}>Test all</button>}
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
