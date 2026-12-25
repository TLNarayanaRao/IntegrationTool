import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Cloud, FolderOpen, HardDrive, Package, ShieldCheck } from "lucide-react";
import { archiveFormats, savedArchiveFormat, archiveName, changeArchivePath, destinationError } from "./archiveFormats";
import { artifactNamePattern } from "./ProjectPackages";
import { studioEnvironmentEnabled, studioObjectName } from "./studioObjectName";
import { taskEntryLabels, taskEntryMode } from "./taskEntry";
import ModalLayer from "./ModalLayer";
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
type Sandbox = { enabled: boolean; detail?: string; name?: string; dataPlaneName?: string; status?: string; namespace?: string; maxInstances?: number; problem?: string };
const sandboxUrlKey = "mina-sandbox-url";
const savedSandboxUrl = () => { try { return localStorage.getItem(sandboxUrlKey) || ""; } catch { return ""; } };

export default function PackageDialog({ packaging, environments, properties, tasks, defaultArtifactName, onClose, onPackage, onDeploy }: any) {
  const initialTarget = packaging?.target || "on-prem";
  const starterTasks = (tasks || []).filter((task: Task) => task.kind === "starter");
  const initialChoices = deploymentArtifactChoices[initialTarget] || deploymentArtifactChoices["on-prem"];
  const savedArtifacts = Array.isArray(packaging?.artifacts) ? packaging.artifacts.filter((key: string) => initialChoices.some((choice) => choice.key === key)) : [];
  const secretValuesFor = (environment: string) => Object.fromEntries((properties?.[environment] || []).filter((property: any) => /password|passwd|secret|token|private.?key|credential|service.?account/i.test(String(property.key)) && property.value !== undefined && property.value !== null && String(property.value) !== "").map((property: any) => [property.key, String(property.value)]));
  const savedProfiles = environments.filter((name: string) => packaging?.environments?.includes(name));
  // New projects carry environment "production" as a default, so production is only ticked when a saved package chose it.
  const profiles = savedProfiles.length ? savedProfiles : [packaging?.environment, "local", ...environments].filter(name => environments.includes(name) && studioEnvironmentEnabled(name)).slice(0, 1);
  // Studio deploys to the Sandbox only; its values come from one non-production profile of the project.
  const sandboxProfiles: string[] = environments.filter((name: string) => studioEnvironmentEnabled(name));
  const initialSandboxProfile = [packaging?.sandboxProfile, "sandbox", packaging?.environment, "local", ...sandboxProfiles].find(name => sandboxProfiles.includes(name)) || "";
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
    controlPlaneUrl: savedSandboxUrl() || "http://127.0.0.1:9080",
    verifyTls: true,
    caCertificatePath: "",
    sandboxProfile: initialSandboxProfile,
    sandboxInstances: 1,
    sandboxStart: true,
    secretsText: JSON.stringify(secretValuesFor(initialSandboxProfile), null, 2),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sandbox, setSandbox] = useState<Sandbox>();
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
    if (["controlPlaneUrl", "verifyTls", "caCertificatePath"].includes(key)) {
      cancelDiscovery();
      setSandbox(undefined);
      setError("");
    }
    setDraft((current: any) => ({ ...current, [key]: value }));
  };
  const chooseSandboxProfile = (value: string) => setDraft((current: any) => ({ ...current, sandboxProfile: value, secretsText: JSON.stringify(secretValuesFor(value), null, 2) }));
  const chooseTarget = (target: string) => {
    if (target === draft.target) return;
    setError("");
    setDraft((current: any) => ({ ...current, target, artifacts: deploymentArtifactChoices[target].map((choice) => choice.key) }));
  };
  const toggleArtifact = (key: string) => setDraft((current: any) => ({ ...current, artifacts: current.artifacts.includes(key) ? current.artifacts.filter((value: string) => value !== key) : [...current.artifacts, key] }));
  const changeProfiles = (names: string[]) => setDraft((current: any) => ({ ...current, environments: names }));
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
  const checkSandbox = async () => {
    const invalid = destinationError(draft.controlPlaneUrl);
    if (invalid) { setError(invalid); return; }
    if (discovery.current) return;
    setError(""); setSandbox(undefined); setDiscovering(true);
    const controller = new AbortController(), timeout = window.setTimeout(() => controller.abort(), 20000);
    discovery.current = controller;
    try {
      const response = await fetch("/api/control-plane/sandbox", { method: "POST", signal: controller.signal, headers: { "content-type": "application/json" }, body: JSON.stringify({ controlPlaneUrl: draft.controlPlaneUrl, verifyTls: draft.verifyTls, caCertificatePath: draft.caCertificatePath }) });
      const result = await response.json().catch(() => ({}));
      if (discovery.current !== controller) return;
      controller.signal.throwIfAborted();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Unable to check the Sandbox.");
      if (typeof result?.enabled !== "boolean") throw new Error("This address did not answer like a MINA Control Plane.");
      setSandbox(result);
      if (result.enabled) try { localStorage.setItem(sandboxUrlKey, draft.controlPlaneUrl.trim()); } catch { /* The address can be typed again. */ }
    } catch (failure: any) {
      if (discovery.current !== controller) return;
      setError(failure?.name === "AbortError" ? "The Sandbox did not answer within 20 seconds." : failure?.message || "Unable to check the Sandbox.");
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
    if (!deploy && !pythonArchive && !draft.artifacts.length) { setError("Select at least one deployment artifact."); return; }
    if (!deploy && !draft.environments.length) { setError("Select at least one environment profile."); return; }
    if (!draft.starterTaskIds.length) { setError("Select at least one Starter Task to package."); return; }
    const requestedExtension = `.${extension}`;
    if (!deploy && draft.outputPath.trim() && (!draft.outputPath.trim().toLowerCase().endsWith(requestedExtension) || draft.outputPath.trim().split(/[\\/]/).pop().length <= requestedExtension.length)) { setError(`Archive output file must end with ${requestedExtension}.`); return; }
    if (deploy) {
      const invalid = destinationError(draft.controlPlaneUrl);
      if (invalid) { setError(invalid); return; }
      if (!draft.sandboxProfile) { setError("Choose the environment profile whose values the Sandbox uses."); return; }
      if (!Number.isInteger(draft.sandboxInstances) || draft.sandboxInstances < 1) { setError("Enter a positive whole number of Sandbox instances."); return; }
    }
    setBusy(true);
    const request = { ...draft, artifact_name: artifactName, version: draft.version.trim(), format: selectedFormat.id };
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
      <section className="package-environments"><header><span><b>ENVIRONMENT PROFILES</b><small>For Export. Configuration and secret files are generated separately for every selected profile.</small></span><button type="button" onClick={() => changeProfiles(environments)}>Select all</button></header><div>{environments.map((name: string) => <label key={name} className={draft.environments.includes(name) ? "selected" : ""}><input type="checkbox" checked={draft.environments.includes(name)} onChange={() => toggleEnvironment(name)}/><span><b>{name}</b><small>{draft.environments.includes(name) ? "Included" : "Not packaged"}</small></span></label>)}</div></section>
      <label className="package-output-path">Archive output file <small>Export saves here. Deploy to Sandbox sends the application directly.</small><span><input value={draft.outputPath} onChange={(event) => update("outputPath", event.target.value)} placeholder={window.minaDesktop ? `C:\\Exports\\${archiveFilename}` : "Your browser will save this archive in its configured Downloads folder."} disabled={!window.minaDesktop}/>{window.minaDesktop && <button type="button" onClick={browseArchiveOutput}><FolderOpen/>Browse</button>}</span></label>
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
        <h3>Deploy to Sandbox <button type="button" onClick={checkSandbox} disabled={discovering || busy}>{discovering ? "Checking…" : "Check Sandbox"}</button></h3>
        <p className="package-sandbox-note">No sign-in or access key is needed. DEV, QA, PRE and PROD are deployed by the Git Actions workflow “MINA apps deploy”.</p>
        <label>Sandbox Control Plane URL<input value={draft.controlPlaneUrl} onChange={(event) => update("controlPlaneUrl", event.target.value)} placeholder="https://control-plane.example.com"/></label>
        <label>Use values from profile<select value={draft.sandboxProfile} onChange={(event) => chooseSandboxProfile(event.target.value)}>{!draft.sandboxProfile && <option value="">Choose a profile</option>}{sandboxProfiles.map(name => <option key={name}>{name}</option>)}</select></label>
        <label>Sandbox instances<input type="number" min="1" max={sandbox?.maxInstances || undefined} value={draft.sandboxInstances} onChange={(event) => update("sandboxInstances", Number(event.target.value))}/></label>
        {sandbox && <p className={`package-sandbox-status${sandbox.enabled && !sandbox.problem ? " ready" : ""}`} role="status">{sandbox.enabled && !sandbox.problem
          ? <><CheckCircle2/> {sandbox.name}: {sandbox.dataPlaneName}, namespace {sandbox.namespace}, {String(sandbox.status || "unknown").toLowerCase()}. Ready for deployments.</>
          : <><AlertTriangle/> {sandbox.problem || sandbox.detail || "Sandbox deployments are turned off on this Control Plane."}</>}</p>}
        <label>CA certificate path (optional)<input value={draft.caCertificatePath} onChange={(event) => update("caCertificatePath", event.target.value)} placeholder="Corporate CA PEM file"/></label>
        <label className="package-toggle"><input type="checkbox" checked={!!draft.verifyTls} onChange={(event) => update("verifyTls", event.target.checked)}/> Verify Control Plane TLS certificate</label>
        <label className="package-toggle"><input type="checkbox" checked={!!draft.sandboxStart} onChange={(event) => update("sandboxStart", event.target.checked)}/> Start the application after deployment</label>
        <label className="package-secrets">Sandbox secrets (JSON)<textarea value={draft.secretsText} onChange={(event) => update("secretsText", event.target.value)} spellCheck={false} placeholder={'{"database.password":"value"}'}/><small>Sent to the Sandbox and never written to the project or archive.</small></label>
      </section>
      <div className="package-preview"><Package/><span><b>{archiveFilename}</b><small>{draft.starterTaskIds.length} starter{draft.starterTaskIds.length === 1 ? "" : "s"} · {draft.environments.length} environment profile{draft.environments.length === 1 ? "" : "s"} · related Sub Tasks resolved automatically</small></span></div>
      <p className="package-security"><ShieldCheck/> Sandbox secrets go to the encrypted store of the Control Plane. Downloaded archives remain sanitized and contain only the required secret-key manifest.</p>
    </main>
    {error && <div role="alert" className="package-error"><AlertTriangle/>{error}</div>}
    <footer>
      <button disabled={busy} onClick={onClose}>Cancel</button>
      <button disabled={busy || discovering} onClick={() => build(false)}>Export</button>
      <button className="primary" disabled={busy || discovering} onClick={() => build(true)}>Deploy to Sandbox</button>
    </footer>
  </div></ModalLayer>;
}
