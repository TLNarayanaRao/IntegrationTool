import { useEffect, useId, useRef, useState } from "react";
import ModalLayer from "./ModalLayer";
import ControlPlaneSignIn from "./ControlPlaneSignIn";
import { newStudioId } from "./studioObjectName";

type Target = { id: string; name: string; url: string };
type Deployment = {
  id: string; application?: string; packageId?: string; environment?: string; state?: string;
  dataPlaneId?: string; namespace?: string; health?: string; desiredInstances?: number;
  runningInstances?: number; healthCheckedAt?: string;
};
const storageKey = "mina-deployment-explorer-targets";
const freshTarget = (): Target => ({ id: "", name: "", url: "" });
function readTargets(): Target[] {
  try {
    const values: unknown = JSON.parse(localStorage.getItem(storageKey) || "[]");
    if (!Array.isArray(values)) return [];
    return values.filter(item => item && typeof item.id === "string" && typeof item.name === "string" && typeof item.url === "string")
      .map(({id,name,url}) => ({id,name,url}));
  } catch { return []; }
}

export default function DeploymentExplorer({ onClose }: { onClose: () => void }) {
  const [targets, setTargets] = useState(readTargets);
  const [target, setTarget] = useState<Target>(freshTarget);
  const [accessKey, setAccessKey] = useState("");
  const [caPath, setCaPath] = useState("");
  const [rows, setRows] = useState<Deployment[]>();
  const [connectedName, setConnectedName] = useState("");
  const [query, setQuery] = useState("");
  const [environment, setEnvironment] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const form = useId();
  useEffect(() => () => request.current?.abort(), []);

  const selectTarget = (id: string) => {
    request.current?.abort();
    setTarget(targets.find(item => item.id === id) || freshTarget());
    setAccessKey(""); setCaPath(""); setRows(undefined); setEnvironment(""); setQuery(""); setError(""); setBusy(false);
  };
  const changeUrl = (url: string) => {
    setTarget(current => ({...current,url}));
    setAccessKey("");
    setCaPath("");
    setRows(undefined);
    setEnvironment("");
    setQuery("");
    setError("");
  };
  const load = async (event: React.FormEvent) => {
    event.preventDefault();
    let url: URL;
    try { url = new URL(target.url.trim()); }
    catch { setError("Enter a valid Control Plane URL."); return; }
    if (!(["https:", "http:"].includes(url.protocol) && !url.username && !url.password && !url.search && !url.hash)) {
      setError("Use a Control Plane base URL without credentials, query, or fragment."); return;
    }
    const controller = new AbortController();
    request.current?.abort(); request.current = controller;
    setBusy(true); setError(""); setRows(undefined);
    try {
      const response = await fetch("/api/control-plane/deployment-inventory", {
        method: "POST", signal: controller.signal, headers: { "content-type": "application/json" },
        body: JSON.stringify({ controlPlaneUrl: url.href, credential: accessKey, caCertificatePath: caPath, verifyTls: true }),
      });
      const result = await response.json();
      if (controller.signal.aborted) return;
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not load deployments.");
      if (!Array.isArray(result.deployments)) throw new Error("The Control Plane returned an invalid deployment inventory.");
      const deployments: Deployment[] = result.deployments;
      const saved = { id: target.id || newStudioId(), name: target.name.trim() || url.host, url: url.href };
      const next = [...targets.filter(item => item.id !== saved.id), saved].sort((left, right) => left.name.localeCompare(right.name));
      setTargets(next); setTarget(saved); setConnectedName(saved.name); setRows(deployments);
      setEnvironment(current => deployments.some(row => row.environment === current) ? current : "");
      try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* Inventory remains available for this session. */ }
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load deployments.");
    } finally { if (!controller.signal.aborted) setBusy(false); }
  };
  const removeTarget = () => {
    const next = targets.filter(item => item.id !== target.id);
    setTargets(next); selectTarget("");
    try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* Storage can be disabled. */ }
  };
  const environments = [...new Set(rows?.flatMap(row => row.environment ? [row.environment] : []) || [])].sort();
  const visible = rows?.filter(row => (!environment || row.environment === environment) &&
    [row.application, row.packageId, row.state, row.dataPlaneId, row.namespace].some(value => String(value || "").toLowerCase().includes(query.trim().toLowerCase())));
  return <ModalLayer onEscape={onClose}><div className="runtime-modal workspace-modal deployment-explorer" role="dialog" aria-modal="true" aria-label="Deployment Explorer">
    <header><b>Deployment Explorer</b><button type="button" aria-label="Close Deployment Explorer" onClick={onClose}>×</button></header>
    <main>
      <form id={form} className="deployment-connection" onSubmit={load}>
        <label>Connection<select value={target.id} disabled={busy} onChange={event => selectTarget(event.target.value)}>
          <option value="">New connection</option>{targets.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label>Connection name<input value={target.name} disabled={busy} placeholder="QA" onChange={event => setTarget({...target, name:event.target.value})}/></label>
        <label>Control Plane URL<input type="url" required value={target.url} disabled={busy} placeholder="https://mina-qa.example.com" onChange={event => changeUrl(event.target.value)}/></label>
        <ControlPlaneSignIn key={target.id} url={target.url} caCertificatePath={caPath} value={accessKey} disabled={busy} onChange={setAccessKey}/>
        <label>CA certificate path (optional)<input value={caPath} disabled={busy} onChange={event => setCaPath(event.target.value)}/></label>
        <p className="deployment-sandbox-note">Leave the access key empty to see Sandbox deployments. Sign in to see the other environments.</p>
        {target.id && <button type="button" disabled={busy} onClick={removeTarget}>Remove connection</button>}
      </form>
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">Loading deployments…</p>}
      {rows && <>
        <div className="deployment-filters">
          <label>Environment<select value={environment} onChange={event => setEnvironment(event.target.value)}><option value="">All environments</option>
            {environments.map(value => <option key={value}>{value}</option>)}</select></label>
          <label>Find deployment<input value={query} onChange={event => setQuery(event.target.value)}/></label>
          <span>{visible?.length} of {rows.length} deployments on {connectedName}</span>
        </div>
        {visible?.length ? <div className="deployment-table"><table><thead><tr>
          <th>Application</th><th>Package</th><th>Environment</th><th>State</th><th>Health</th><th>Last health check</th><th>Data plane</th><th>Namespace</th><th>Running / desired</th>
        </tr></thead><tbody>{visible.map(row => <tr key={row.id}>
          {[row.application, row.packageId, row.environment, row.state, row.health,
            row.healthCheckedAt ? new Date(row.healthCheckedAt).toLocaleString() : undefined, row.dataPlaneId, row.namespace,
            row.desiredInstances !== undefined ? `${row.runningInstances ?? "—"} / ${row.desiredInstances}` : undefined].map((value,index) =>
            <td key={index}>{value ?? "—"}</td>)}
        </tr>)}</tbody></table></div> : <p>No matching deployments.</p>}
      </>}
    </main>
    <footer><button type="button" onClick={onClose}>Close</button>
      <button className="primary" type="submit" form={form} disabled={busy}>{busy ? "Connecting…" : rows ? "Refresh deployments" : "Load deployments"}</button></footer>
  </div></ModalLayer>;
}
