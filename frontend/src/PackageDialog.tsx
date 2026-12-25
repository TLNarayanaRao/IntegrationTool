import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Cloud, FolderOpen, HardDrive, Package, ShieldCheck } from "lucide-react";
import { archiveFormats, savedArchiveFormat, archiveName, changeArchivePath, destinationError } from "./archiveFormats";
import { artifactNamePattern } from "./ProjectPackages";
import { studioEnvironmentEnabled, studioObjectName } from "./studioObjectName";
import { taskEntryLabels, taskEntryMode } from "./taskEntry";
import ModalLayer from "./ModalLayer";
import ControlPlaneSignIn from "./ControlPlaneSignIn";
import type { Task } from "./main";

const deploymentArtifactChoices: Record<string, { key: string; label: string; detail: string }[]> = {
  cloud: [
    { key: "dockerfile", label: "Dockerfile", detail: "OCI runtime image build" },
    { key: "configmap", label: "ConfigMap YAML", detail: "Selected environment values" },
    { key: "secret", label: "Secret YAML", detail: "Empty credential placeholders" },
    { key: "deployment", label: "Deployment YAML", detail: "Pods, probes, resources and replicas" },
    { key: "service", label: "Service YAML", detail: "Expose the configured listener port" },
    { key: "hpa", label: "Horizontal scaling YAML", detail: "CPU-based autoscaling" },
    { key: "package", label: "Kustomize package", detail: "Kustomization and package metadata" },
  ],
  "on-prem": [
    { key: "application", label: "Application descriptor", detail: "Administrator deployment configuration" },
    { key: "environment", label: "Environment properties", detail: "Non-secret selected environment values" },
    { key: "administrator", label: "Administrator deploy script", detail: "Deploy, scale and optional startup" },
    { key: "systemd", label: "systemd service", detail: "Linux service installation unit" },
    { key: "install", label: "Install script", detail: "Create directories and copy runtime files" },
    { key: "readme", label: "Deployment guide", detail: "Generated on-premises deployment steps" },
  ],
};
export default function PackageDialog({ packaging, environments, properties, tasks, defaultArtifactName, onClose, onPackage, onDeploy }: any) {
  const initialTarget = packaging?.target || "on-prem";
  const starterTasks = (tasks || []).filter((task: Task) => task.kind === "starter");
  const initialChoices = deploymentArtifactChoices[initialTarget] || deploymentArtifactChoices["on-prem"];
  const savedArtifacts = Array.isArray(packaging?.artifacts) ? packaging.artifacts.filter((key: string) => initialChoices.some((choice) => choice.key === key)) : [];
  const secretValuesFor = (environment: string) => Object.fromEntries((properties?.[environment] || []).filter((property: any) => /password|passwd|secret|token|private.?key|credential|service.?account/i.test(String(property.key)) && property.value !== undefined && property.value !== null && String(property.value) !== "").map((property: any) => [property.key, String(property.value)]));
  const savedProfiles = environments.filter((name: string) => packaging?.environments?.includes(name));
  // New projects carry environment "production" as a default, so production is only ticked when a saved package chose it.
  const profiles = savedProfiles.length ? savedProfiles : [packaging?.environment, "local", ...environments].filter(name => environments.includes(name) && studioEnvironmentEnabled(name)).slice(0, 1);
  const initialDeploymentEnvironment = [packaging?.deploymentEnvironment, packaging?.environment].find(name => profiles.includes(name)) || profiles[0] || "";
  const [draft, setDraft] = useState<any>({
    artifact_name: packaging?.artifact_name || defaultArtifactName || "integration-application",
    version: packaging?.version || "1.0.0",
    target: initialTarget,
    starterTaskIds: Array.isArray(packaging?.starterTaskIds) && packaging.starterTaskIds.length ? packaging.starterTaskIds.filter((id: string) => starterTasks.some((task: Task) => task.id === id)) : starterTasks.map((task: Task) => task.id),
    environments: profiles,
    format: savedArchiveFormat(packaging?.format).id,
    outputPath: "",
    artifacts: savedArtifacts.length ? savedArtifacts : initialChoices.map((choice) => choice.key),
    image: packaging?.image || "",
    replicas: packaging?.replicas || 1,
    minimumReplicas: packaging?.minimumReplicas || 1,
    maximumReplicas: packaging?.maximumReplicas || 3,
    cpuTargetPercent: packaging?.cpuTargetPercent || 70,
    serviceType: packaging?.serviceType || "ClusterIP",
    containerPort: packaging?.containerPort ?? 0,
    instances: packaging?.instances || 1,
    startOnBoot: packaging?.startOnBoot || false,
    gracefulShutdownSeconds: packaging?.gracefulShutdownSeconds || 60,
    installRoot: packaging?.installRoot || "",
    windowsInstallRoot: packaging?.windowsInstallRoot || "",
    controlPlaneUrl: "http://127.0.0.1:9080",
    credential: "",
    verifyTls: true,
    caCertificatePath: "",
    teamId: "",
    deploymentEnvironment: initialDeploymentEnvironment,
    dataPlaneId: initialTarget === "cloud" ? "" : "localhost",
    capabilityId: "",
    namespace: "default",
    secretsText: JSON.stringify(secretValuesFor(initialDeploymentEnvironment), null, 2),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [targetCatalog, setTargetCatalog] = useState<any>({ dataPlanes: [], capabilities: [] });
  const [discovering, setDiscovering] = useState(false);
  const discovery = useRef<AbortController | null>(null);
  useEffect(() => () => {
    discovery.current?.abort();
    discovery.current = null;
  }, []);
  const cancelDiscovery = () => {
    discovery.current?.abort();
    discovery.current = null;
    setDiscovering(false);
  };
  const update = (key: string, value: any) => {
    const reset = ["controlPlaneUrl", "credential", "teamId", "verifyTls", "caCertificatePath"].includes(key);
    if (reset || ["namespace", "dataPlaneId", "capabilityId"].includes(key)) cancelDiscovery();
    const newAddress = ["controlPlaneUrl", "verifyTls", "caCertificatePath"].includes(key) && String(draft.credential).startsWith("mina-sess_");
    const clearSelection = reset && targetCatalog.dataPlanes.length > 0;
    if (reset) {
      setTargetCatalog({ dataPlanes: [], capabilities: [] });
      setError("");
    }
    setDraft((current: any) => ({ ...current, [key]: value, ...(newAddress ? { credential: "" } : {}), ...(reset ? { capabilityId: "" } : {}), ...(clearSelection ? { dataPlaneId: "", namespace: "" } : {}) }));
  };
  const updateDeploymentEnvironment = (value: string) => setDraft((current: any) => ({ ...current, deploymentEnvironment: value, secretsText: JSON.stringify(secretValuesFor(value), null, 2) }));
  const chooseTarget = (target: string) => {
    if (target === draft.target) return;
    cancelDiscovery();
    setTargetCatalog({ dataPlanes: [], capabilities: [] });
    setError("");
    setDraft((current: any) => ({ ...current, target, dataPlaneId: target === "cloud" ? "" : "localhost", namespace: "default", capabilityId: "", artifacts: deploymentArtifactChoices[target].map((choice) => choice.key) }));
  };
  const toggleArtifact = (key: string) => setDraft((current: any) => ({ ...current, artifacts: current.artifacts.includes(key) ? current.artifacts.filter((value: string) => value !== key) : [...current.artifacts, key] }));
  const changeProfiles = (names: string[]) => {
    const deploymentEnvironment = names.includes(draft.deploymentEnvironment) ? draft.deploymentEnvironment : names[0] || "";
    setDraft((current: any) => ({ ...current, environments: names, deploymentEnvironment,
      ...(current.deploymentEnvironment === deploymentEnvironment ? {} : { secretsText: JSON.stringify(secretValuesFor(deploymentEnvironment), null, 2) }) }));
  };
  const toggleEnvironment = (name: string) => changeProfiles(draft.environments.includes(name) ? draft.environments.filter((value: string) => value !== name) : [...draft.environments, name]);
  const toggleStarter = (id: string) => setDraft((current: any) => ({ ...current, starterTaskIds: current.starterTaskIds.includes(id) ? current.starterTaskIds.filter((value: string) => value !== id) : [...current.starterTaskIds, id] }));
  const selectedFormat = savedArchiveFormat(draft.format);
  const { extension } = selectedFormat;
  const pythonArchive = extension === "pympkg";
  const archiveFilename = archiveName(draft.artifact_name || "integration-application", draft.version || "1.0.0", draft.target, draft.format);
  const changeFormat = (format: string) => {
    setError("");
    setDraft((current: any) => ({ ...current, format, outputPath: changeArchivePath(current.outputPath, current.format, format) }));
  };
  const browseArchiveOutput = async () => {
    if (!window.minaDesktop?.selectArchiveOutput) return;
    setError("");
    try {
      const selected = await window.minaDesktop.selectArchiveOutput({
        title: "Choose archive output file",
        filename: archiveFilename,
        filters: [{ name: selectedFormat.label, extensions: [extension] }],
      });
      if (selected) update("outputPath", selected);
    } catch (failure: any) {
      setError(failure?.message || "Unable to select the archive output file.");
    }
  };
  const compatiblePlanes = targetCatalog.dataPlanes.filter((plane: any) => draft.target === "cloud" ? plane.type === "kubernetes" : plane.type !== "kubernetes");
  const selectedPlane = compatiblePlanes.find((plane: any) => plane.id === draft.dataPlaneId);
  const runtimeCapabilitiesFor = (dataPlaneId: string) => targetCatalog.capabilities.filter((capability: any) => capability.type === "integration-runtime" && capability.dataPlaneId === dataPlaneId);
  // A data plane can retain namespaces that were used by an earlier capability.
  // Deployment must use the namespace currently backed by an Integration Runtime,
  // not a stale value in the data-plane registration record.
  const namespacesFor = (plane: any) => {
    const capabilityNamespaces = [...new Set(runtimeCapabilitiesFor(plane?.id || "").map((capability: any) => String(capability.namespace || "").trim()).filter(Boolean))];
    return capabilityNamespaces.length ? capabilityNamespaces : (plane?.namespaces || []);
  };
  const deployableNamespaces = namespacesFor(selectedPlane);
  const compatibleCapabilities = runtimeCapabilitiesFor(draft.dataPlaneId).filter((capability: any) => capability.namespace === draft.namespace);
  const discoverTargets = async () => {
    const invalid = destinationError(draft.controlPlaneUrl);
    if (invalid) { setError(invalid); return; }
    if (discovery.current) return;
    setError(""); setDiscovering(true);
    const controller = new AbortController(), timeout = window.setTimeout(() => controller.abort(), 20000);
    discovery.current = controller;
    try {
      const response = await fetch("/api/control-plane/deployment-targets", { method: "POST", signal: controller.signal, headers: { "content-type": "application/json" }, body: JSON.stringify({ controlPlaneUrl: draft.controlPlaneUrl, credential: draft.credential, verifyTls: draft.verifyTls, caCertificatePath: draft.caCertificatePath, teamId: draft.teamId }) });
      const result = await response.json().catch(() => ({}));
      if (discovery.current !== controller) return;
      controller.signal.throwIfAborted();
      if (!response.ok) throw new Error(result.detail || "Unable to load Control Plane targets.");
      if (result.canDeploy === false) throw new Error("You can view deployments but not deploy. Sign in with an account or access key that has the Application Manager role.");
      if (!Array.isArray(result?.dataPlanes) || !Array.isArray(result?.capabilities)) {
        throw new Error("Invalid deployment target catalog.");
      }
      setTargetCatalog(result);
      const planes = result.dataPlanes.filter((plane: any) => draft.target === "cloud" ? plane.type === "kubernetes" : plane.type !== "kubernetes");
      const selected = planes.find((plane: any) => plane.id === draft.dataPlaneId) || planes[0];
      if (selected) {
        const selectedCapabilities = result.capabilities.filter((capability: any) => capability.type === "integration-runtime" && capability.dataPlaneId === selected.id);
        const capabilityNamespaces = [...new Set(selectedCapabilities.map((capability: any) => String(capability.namespace || "").trim()).filter(Boolean))];
        const discoveredNamespaces = capabilityNamespaces.length ? capabilityNamespaces : (selected.namespaces || []);
        const matchingNamespace = discoveredNamespaces.includes(draft.namespace)
          ? draft.namespace
          : selectedCapabilities.find((capability: any) => discoveredNamespaces.includes(capability.namespace))?.namespace
            || selectedCapabilities[0]?.namespace
            || discoveredNamespaces[0]
            || "default";
        setDraft((current: any) => ({ ...current, dataPlaneId: selected.id, namespace: matchingNamespace, capabilityId: "" }));
      } else {
        setDraft((current: any) => ({ ...current, dataPlaneId: "", namespace: "", capabilityId: "" }));
        setError("No matching data plane was found. Check the target and delivery team.");
      }
    } catch (failure: any) {
      if (discovery.current !== controller) return;
      setError(failure?.name === "AbortError" ? "Control Plane target discovery timed out after 20 seconds." : failure?.message || "Unable to load Control Plane targets.");
    } finally {
      window.clearTimeout(timeout);
      if (discovery.current === controller) {
        discovery.current = null;
        setDiscovering(false);
      }
    }
  };
  const build = async (deploy: boolean) => {
    if (busy || discovering) return;
    setError("");
    const artifactName = studioObjectName(draft.artifact_name);
    if (!artifactNamePattern.test(artifactName)) { setError("Artifact name may contain letters, numbers, dots, dashes, and underscores."); return; }
    if (!/^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?$/.test(draft.version.trim())) { setError("Use a semantic version such as 1.0.0 or 1.0.0-beta.1."); return; }
    if (selectedFormat.id !== draft.format) { setError("Choose a supported archive format."); return; }
    if (!pythonArchive && !draft.artifacts.length) { setError("Select at least one deployment artifact."); return; }
    if (!draft.environments.length) { setError("Select at least one environment profile."); return; }
    if (!draft.starterTaskIds.length) { setError("Select at least one Starter Task to package."); return; }
    const requestedExtension = `.${extension}`;
    if (!deploy && draft.outputPath.trim() && (!draft.outputPath.trim().toLowerCase().endsWith(requestedExtension) || draft.outputPath.trim().split(/[\\/]/).pop().length <= requestedExtension.length)) { setError(`Archive output file must end with ${requestedExtension}.`); return; }
    if (deploy) {
      const invalid = destinationError(draft.controlPlaneUrl);
      if (invalid) { setError(invalid); return; }
      if (!draft.dataPlaneId.trim() || (compatiblePlanes.length && !selectedPlane)) { setError("Choose a data plane for the selected target."); return; }
      if (!draft.namespace.trim() || (deployableNamespaces.length && !deployableNamespaces.includes(draft.namespace))) { setError("Choose a valid destination namespace."); return; }
      const count = draft.target === "cloud" ? draft.replicas : draft.instances;
      if (!Number.isInteger(count) || count < 1) { setError("Enter a positive whole number of instances or replicas."); return; }
    }
    if (deploy && !draft.environments.includes(draft.deploymentEnvironment)) { setError("Choose one of the packaged environment profiles for deployment."); return; }
    setBusy(true);
    const request = { ...draft, artifact_name: artifactName, version: draft.version.trim(), format: selectedFormat.id,
      dataPlaneId: draft.dataPlaneId.trim(), namespace: draft.namespace.trim() };
    if (deploy) delete request.outputPath;
    try { await (deploy ? onDeploy(request) : onPackage(request)); }
    catch (failure: any) { setError(failure?.message || "Package generation failed."); }
    finally { setBusy(false); }
  };
  // Escape closes like Cancel, and like Cancel it waits while a build or deploy runs.
  return <ModalLayer className="modal-backdrop" onEscape={() => { if (!busy) onClose(); }}><div className="package-modal" role="dialog" aria-modal="true" aria-label="Build deployment package">
    <header><div><Package/><b>Build deployment package</b><small>Choose how this integration will run</small></div><button aria-label="Close" disabled={busy} onClick={onClose}>×</button></header>
    <main>
      <label>Artifact name<input value={draft.artifact_name} onChange={(event) => update("artifact_name", event.target.value)}/></label>
      <label>Version<input value={draft.version} onChange={(event) => update("version", event.target.value)}/></label>
      <label className="package-format">Archive format
        <select disabled={busy} value={draft.format} onChange={event => changeFormat(event.target.value)}>
          {archiveFormats.map(item => <option key={item.id} value={item.id}>{item.label} (.{item.extension})</option>)}
        </select>
        <small aria-live="polite">{selectedFormat.description}</small>
      </label>
      <div className="package-targets">
        <button className={draft.target === "on-prem" ? "selected" : ""} onClick={() => chooseTarget("on-prem")}><HardDrive/><span><b>On-premises Windows / Linux</b><small>{pythonArchive ? "Run Python on a Windows or Linux host" : "Administrator, PowerShell, systemd, and runtime deployment assets"}</small></span></button>
        <button className={draft.target === "cloud" ? "selected" : ""} onClick={() => chooseTarget("cloud")}><Cloud/><span><b>Cloud / Kubernetes</b><small>{pythonArchive ? "Run Python on a Kubernetes data plane" : "OCI image inputs and Kubernetes deployment descriptors"}</small></span></button>
      </div>
      <section className="package-starters"><header><span><b>TASK ENTRY POINTS</b><small>Select the deployable entry points. Called Sub Tasks are discovered recursively and included automatically; unrelated Sub Tasks are excluded.</small></span><button type="button" onClick={() => update("starterTaskIds", starterTasks.map((task: Task) => task.id))}>Select all</button></header><div>{starterTasks.map((task: Task) => <label key={task.id} className={draft.starterTaskIds.includes(task.id) ? "selected" : ""}><input type="checkbox" checked={draft.starterTaskIds.includes(task.id)} onChange={() => toggleStarter(task.id)}/><span><b>{task.name}</b><small>{task.description || taskEntryLabels[taskEntryMode(task)]}</small></span></label>)}</div>{!starterTasks.length && <p>No task entry points are available. Create a Starter Task before packaging.</p>}</section>
      <section className="package-environments"><header><span><b>ENVIRONMENT PROFILES</b><small>The application is common; configuration and secret files are generated separately for every selected profile.</small></span><button type="button" onClick={() => changeProfiles(environments)}>Select all</button></header><div>{environments.map((name: string) => <label key={name} className={draft.environments.includes(name) ? "selected" : ""}><input type="checkbox" checked={draft.environments.includes(name)} onChange={() => toggleEnvironment(name)}/><span><b>{name}</b><small>{draft.environments.includes(name) ? "Included" : "Not packaged"}</small></span></label>)}</div></section>
      <label className="package-output-path">Archive output file <small>Export saves here. Deploy sends the archive directly to Control Plane.</small><span><input value={draft.outputPath} onChange={(event) => update("outputPath", event.target.value)} placeholder={window.minaDesktop ? `C:\\Exports\\${archiveFilename}` : "Your browser will save this archive in its configured Downloads folder."} disabled={!window.minaDesktop}/>{window.minaDesktop && <button type="button" onClick={browseArchiveOutput}><FolderOpen/>Browse</button>}</span></label>
      {!pythonArchive && <section className="package-artifacts">
        <header><span><b>SELECT DEPLOYMENT FILES</b><small>Core application, tasks, resources, schemas, and secret requirements are always included.</small></span><button type="button" onClick={() => update("artifacts", deploymentArtifactChoices[draft.target].map((choice) => choice.key))}>Select all</button></header>
        <div>{deploymentArtifactChoices[draft.target].map((choice) => <label key={choice.key} className={draft.artifacts.includes(choice.key) ? "selected" : ""}><input type="checkbox" checked={draft.artifacts.includes(choice.key)} onChange={() => toggleArtifact(choice.key)}/><span><b>{choice.label}</b><small>{choice.detail}</small></span></label>)}</div>
      </section>}
      {draft.target === "cloud" ? <section className="package-runtime-options">
        <h3>Cloud runtime configuration</h3>
        {!pythonArchive && <label>Container image<input value={draft.image} onChange={(event) => update("image", event.target.value)} placeholder={`mina/${draft.artifact_name}:${draft.version}`}/></label>}
        {!pythonArchive && <label>Primary Service port<input type="number" min="1" max="65535" placeholder="Use listener port" value={draft.containerPort || ""} onChange={(event) => update("containerPort", Number(event.target.value))}/></label>}
        <label>Initial replicas<input type="number" min="1" value={draft.replicas} onChange={(event) => update("replicas", Number(event.target.value))}/></label>
        {!pythonArchive && <label>Minimum replicas<input type="number" min="1" value={draft.minimumReplicas} onChange={(event) => update("minimumReplicas", Number(event.target.value))}/></label>}
        {!pythonArchive && <label>Maximum replicas<input type="number" min="1" value={draft.maximumReplicas} onChange={(event) => update("maximumReplicas", Number(event.target.value))}/></label>}
        {!pythonArchive && <label>CPU target %<input type="number" min="1" max="100" value={draft.cpuTargetPercent} onChange={(event) => update("cpuTargetPercent", Number(event.target.value))}/></label>}
        {!pythonArchive && <label>Service type<select value={draft.serviceType} onChange={(event) => update("serviceType", event.target.value)}><option>ClusterIP</option><option>NodePort</option><option>LoadBalancer</option></select></label>}
      </section> : <section className="package-runtime-options">
        <h3>On-premises runtime configuration</h3>
        <label>Runtime instances<input type="number" min="1" value={draft.instances} onChange={(event) => update("instances", Number(event.target.value))}/></label>
        {!pythonArchive && <label>Graceful shutdown (seconds)<input type="number" min="1" value={draft.gracefulShutdownSeconds} onChange={(event) => update("gracefulShutdownSeconds", Number(event.target.value))}/></label>}
        {!pythonArchive && <label>Install root<input value={draft.installRoot} onChange={(event) => update("installRoot", event.target.value)} placeholder={`/opt/mina/apps/${draft.artifact_name}`}/></label>}
        {!pythonArchive && <label>Windows install root<input value={draft.windowsInstallRoot} onChange={(event) => update("windowsInstallRoot", event.target.value)} placeholder={`C:\\ProgramData\\MINA\\apps\\${draft.artifact_name}`}/></label>}
        <label className="package-toggle"><input type="checkbox" checked={!!draft.startOnBoot} onChange={(event) => update("startOnBoot", event.target.checked)}/> Start application after Administrator deployment</label>
      </section>}
      <section className="package-runtime-options package-control-plane">
        <h3>Direct Control Plane deployment <button type="button" onClick={discoverTargets} disabled={discovering || busy}>{discovering ? "Loading…" : "Load deployment targets"}</button></h3>
        <label>Control Plane URL<input value={draft.controlPlaneUrl} onChange={(event) => update("controlPlaneUrl", event.target.value)} placeholder="https://control-plane.example.com"/></label>
        <ControlPlaneSignIn url={draft.controlPlaneUrl} caCertificatePath={draft.caCertificatePath} verifyTls={!!draft.verifyTls} value={draft.credential} disabled={busy} onChange={(credential) => update("credential", credential)}/>
        <label>Delivery team ID (optional)<input value={draft.teamId} onChange={(event) => update("teamId", event.target.value)} placeholder="technology-team"/></label>
        <label>Deployment environment<select value={draft.deploymentEnvironment} onChange={(event) => updateDeploymentEnvironment(event.target.value)}>{draft.environments.map((name: string) => <option key={name}>{name}</option>)}</select></label>
        <label>Data plane{compatiblePlanes.length ? <select disabled={discovering} value={draft.dataPlaneId} onChange={(event) => { const plane = compatiblePlanes.find((item: any) => item.id === event.target.value); const capabilityNamespaces = [...new Set(targetCatalog.capabilities.filter((capability: any) => capability.type === "integration-runtime" && capability.dataPlaneId === plane?.id).map((capability: any) => String(capability.namespace || "").trim()).filter(Boolean))]; setDraft((current: any) => ({ ...current, dataPlaneId: event.target.value, namespace: capabilityNamespaces[0] || plane?.namespaces?.[0] || "default", capabilityId: "" })); }}>{compatiblePlanes.map((plane: any) => <option key={plane.id} value={plane.id}>{plane.name} · {plane.id}</option>)}</select> : <input value={draft.dataPlaneId} onChange={(event) => update("dataPlaneId", event.target.value)} placeholder={draft.target === "cloud" ? "kubernetes-prod" : "localhost"}/>}</label>
        <label>Runtime capability{compatibleCapabilities.length ? <select value={draft.capabilityId} onChange={(event) => update("capabilityId", event.target.value)}><option value="">Auto-select</option>{compatibleCapabilities.map((capability: any) => <option key={capability.id} value={capability.id}>{capability.name} · {capability.version}</option>)}</select> : <input value={draft.capabilityId} onChange={(event) => update("capabilityId", event.target.value)} placeholder="Auto-select in namespace"/>}</label>
        <label>Namespace{deployableNamespaces.length ? <select disabled={discovering} value={draft.namespace} onChange={(event) => setDraft((current: any) => ({ ...current, namespace: event.target.value, capabilityId: "" }))}>{deployableNamespaces.map((name: string) => <option key={name}>{name}</option>)}</select> : <input value={draft.namespace} onChange={(event) => update("namespace", event.target.value)} placeholder="default"/>}</label>
        <label>CA certificate path (optional)<input value={draft.caCertificatePath} onChange={(event) => update("caCertificatePath", event.target.value)} placeholder="Corporate CA PEM file"/></label>
        <label className="package-toggle"><input type="checkbox" checked={!!draft.verifyTls} onChange={(event) => update("verifyTls", event.target.checked)}/> Verify Control Plane TLS certificate</label>
        <label className="package-secrets">Deployment secrets (JSON)<textarea value={draft.secretsText} onChange={(event) => update("secretsText", event.target.value)} spellCheck={false} placeholder={'{"database.password":"value"}'}/><small>Sent securely to the Control Plane and never written to the project or archive.</small></label>
      </section>
      <div className="package-preview"><Package/><span><b>{archiveFilename}</b><small>{draft.starterTaskIds.length} starter{draft.starterTaskIds.length === 1 ? "" : "s"} · {draft.environments.length} environment profile{draft.environments.length === 1 ? "" : "s"} · related Sub Tasks resolved automatically</small></span></div>
      <p className="package-security"><ShieldCheck/> Direct Control Plane deployment securely sends configured environment secrets. Downloaded archives remain sanitized and contain only the required secret-key manifest.</p>
    </main>
    {error && <div role="alert" className="package-error"><AlertTriangle/>{error}</div>}
    <footer>
      <button disabled={busy} onClick={onClose}>Cancel</button>
      <button disabled={busy || discovering} onClick={() => build(false)}>Export</button>
      <button className="primary" disabled={busy || discovering} onClick={() => build(true)}>Deploy</button>
    </footer>
  </div></ModalLayer>;
}
