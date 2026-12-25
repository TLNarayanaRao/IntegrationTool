import { useEffect, useMemo, useRef, useState } from "react";
import ModalLayer from "./ModalLayer";
import ControlPlaneSignIn from "./ControlPlaneSignIn";
import { newerRelease, nextVersion, sortReleases } from "./libraryVersions";
import { projectReferences, type SearchLocation, type SearchProject } from "./projectSearch";
import "./integration-libraries.css";

export type LibraryOrigin = { alias: string; id: string; version: string; sha256: string; public: boolean };
export type LibraryPin = { alias: string; sha256: string; library: Release; requires_republish?: boolean;
  profile_defaults?: {key: string; value: unknown; required?: boolean; data_type: "string" | "integer" | "long" | "number" | "boolean" | "dateTime" | "password" | "json"}[] };
export type LibraryDialogMode = "install" | "publish" | "export";
type Category = "tasks" | "resources" | "schemas";
type Asset = { id: string; name: string; kind?: string; library_origin?: LibraryOrigin | null };
type Release = { id: string; name: string; version: string; description: string };
type CatalogRelease = Release & {
  removable?: boolean;
  sha256: string;
  exports: Record<Category, Asset[]>;
  settings: { key: string; required: boolean; data_type: string; hasDefault?: boolean }[];
};
type RemoteRelease = Release & { sha256: string; teamId: string };
type LibraryProject = Record<Category, Asset[]> & { id: string; properties: Record<string, {key: string; data_type?: string}[]>; libraries?: LibraryPin[] };
type VersionReview = { breakingChanges: string[]; blockedBy?: string };
const categories: [Category, string][] = [["tasks", "Subtasks"], ["resources", "Connections"], ["schemas", "Schemas"]];
const emptyExports = (): Record<Category, string[]> => ({ tasks: [], resources: [], schemas: [] });
const versionKey = (release: Release) => `${release.id}/${release.version}`;
const downloadUrl = (release: Release) => `/api/libraries/${versionKey(release)}/archive`;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/libraries${path}`, init);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw Error(typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map(item => item.msg).join(". ") : "Library request failed.");
  }
  return data;
}

function post<T>(path: string, body: unknown) {
  return request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

export default function IntegrationLibraries<P extends LibraryProject>({ project, initialMode, initialAlias, initialRelease, onOpenLocation, onChange, onClose }:
  { project: P; initialMode: LibraryDialogMode; initialAlias?: string; initialRelease?: string; onOpenLocation?: (location: SearchLocation) => void; onChange: (project: P) => void; onClose: () => void }) {
  const [unsorted, setCatalog] = useState<CatalogRelease[]>([]);
  const catalog = useMemo(() => sortReleases(unsorted), [unsorted]);
  const [usagesFor, setUsagesFor] = useState(initialAlias || "");
  const [selected, setSelected] = useState("");
  const [alias, setAlias] = useState(initialAlias || "");
  const [removing, setRemoving] = useState("");
  const [clearBindings, setClearBindings] = useState(false);
  const feedback = useRef<HTMLDivElement>(null);
  const releaseEditor = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState(initialMode);
  const [archiveSelection, setArchiveSelection] = useState(initialMode === "export" && initialAlias ? `pin:${initialAlias}` : "");
  const [name, setName] = useState("");
  // The library a new version is being made for, or "" for a new library.
  const [continuing, setContinuing] = useState("");
  const [identity, setIdentity] = useState("");
  const [version, setVersion] = useState("1.0.0");
  const [description, setDescription] = useState("");
  const [exports, setExports] = useState(emptyExports);
  const [extraSettings, setExtraSettings] = useState<string[]>([]);
  const [published, setPublished] = useState<CatalogRelease>();
  const [review, setReview] = useState<VersionReview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (error || notice) feedback.current?.scrollIntoView({block:"nearest"});
  }, [error, notice]);
  const [controlPlaneUrl, setControlPlaneUrl] = useState("");
  const [credential, setCredential] = useState("");
  const [teamId, setTeamId] = useState("");
  const [remoteReleases, setRemoteReleases] = useState<RemoteRelease[]>([]);
  const inFlight = useRef(false);
  const mounted = useRef(false);
  const connection = { controlPlaneUrl, credential, teamId };
  const pins = project.libraries || [];
  const release = catalog.find(entry => versionKey(entry) === selected);
  const installed = pins.find(pin => pin.alias === alias);
  const aliasError = !/^[a-z][a-z0-9-]{0,47}$/.test(alias)
    ? "Use up to 48 lowercase letters, digits or hyphens, starting with a letter."
    : installed && installed.library.id !== release?.id ? "This alias belongs to another library." : "";
  const currentVersion = Boolean(installed && installed.sha256 === release?.sha256);
  const archivePin = pins.find(pin => `pin:${pin.alias}` === archiveSelection);
  const archiveRelease = catalog.find(entry => `catalog:${versionKey(entry)}` === archiveSelection);
  const usages = useMemo(() => !usagesFor ? [] : categories.flatMap(([category]) => project[category]
    .filter(item => item.library_origin?.alias === usagesFor)
    .flatMap(item => projectReferences(project as unknown as SearchProject, { kind: category === "tasks" ? "task" : category === "resources" ? "resource" : "schema", id: item.id })
      // References between the library's own objects leave with it.
      .filter(row => row.location.kind !== "library").map(row => ({ ...row, key: `${item.id}:${row.key}`, asset: item.name })))), [project, usagesFor]);
  const hasSelection = Object.values(exports).some(ids => ids.length);

  useEffect(() => {
    mounted.current = true;
    request<CatalogRelease[]>("").then(entries => {
      if (mounted.current) setCatalog(current => [...entries.filter(entry => !current.some(item => versionKey(item) === versionKey(entry))), ...current]);
      const loaded = mounted.current && initialRelease && entries.find(entry => versionKey(entry) === initialRelease);
      if (loaded) {
        selectRelease(loaded);
        setNotice("Library loaded. Check the alias and select Add to project to install it under Resources → Libraries.");
      }
    })
      .catch(error => { if (mounted.current) setError(error.message); });
    return () => { mounted.current = false; };
  }, []);

  function selectRelease(entry: CatalogRelease) {
    setSelected(versionKey(entry));
    setRemoving(""); setClearBindings(false);
    const matching = pins.filter(pin => pin.library.id === entry.id);
    setAlias(matching.find(pin => pin.alias === initialAlias)?.alias || matching[0]?.alias || entry.id);
    setReview(undefined);
  }

  /** Start a new version from a release that was published from this project. */
  function continueRelease(id: string) {
    const versions = catalog.filter(entry => entry.id === id), latest = versions[0];
    if (!latest) return;
    setContinuing(id); setIdentity(id); setName(latest.name); setDescription(latest.description); setPublished(undefined);
    setVersion(nextVersion(versions.map(entry => entry.version)));
    setExports(Object.fromEntries(categories.map(([category]) => [category, latest.exports[category].map(item => item.id)
      .filter(assetId => project[category].some(item => item.id === assetId && !item.library_origin))])) as Record<Category, string[]>);
    const local = new Set((project.properties.local || []).map(item => item.key));
    setExtraSettings(latest.settings.map(setting => setting.key).filter(key => local.has(key)));
  }

  async function deleteRelease(entry: CatalogRelease) {
    if (!window.confirm(`Delete ${entry.name} ${entry.version} from this Studio's catalog? This cannot be undone. Projects that already use it keep their copy.`)) return;
    await perform(async () => {
      await request(`/${versionKey(entry)}`, { method: "DELETE" });
      setCatalog(items => items.filter(item => versionKey(item) !== versionKey(entry)));
      setSelected(""); setReview(undefined); setArchiveSelection(current => current === `catalog:${versionKey(entry)}` ? "" : current);
      setNotice(`${entry.name} ${entry.version} deleted from the catalog.`);
    });
  }

  async function perform(action: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try { await action(); }
    catch (error) { setError(error instanceof Error ? error.message : "Library request failed."); }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function addRelease(file: File) {
    await perform(async () => {
      const form = new FormData();
      form.append("file", file);
      const entry = await request<CatalogRelease>("/install", { method: "POST", body: form });
      setCatalog(items => [...items.filter(item => versionKey(item) !== versionKey(entry)), entry]);
      selectRelease(entry);
      setNotice("Library loaded. Check the alias and select Add to project to install it under Resources → Libraries.");
    });
  }

  async function attach() {
    if (!release) return;
    await perform(async () => {
      const body = { project, library_id: release.id, version: release.version, alias, sha256: release.sha256 };
      if (installed && !review) {
        setReview(await post<VersionReview>("/attach", { ...body, preview: true }));
        return;
      }
      const result = await post<{ project: P }>("/attach", { ...body, allow_breaking: Boolean(review?.breakingChanges.length) });
      // React hides inactive workspaces by suspending effects. The owning
      // project still needs the completed edit even when its tab is hidden.
      onChange(result.project);
      setReview(undefined);
      setNotice(`${release.name} ${release.version} added to the project.`);
    });
  }

  async function downloadArchive(path: string, release: Release, options?: RequestInit) {
    await perform(async () => {
      const response = await fetch(path, options);
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw Error(typeof error?.detail === "string" ? error.detail : "Unable to export the library release.");
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `${release.id}-${release.version}.mlib`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  function exportPin(pin: LibraryPin) {
    return downloadArchive("/api/libraries/pin/archive", pin.library, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...pin, project_id: project.id }),
    });
  }

  async function publish() {
    await perform(async () => {
      const entry = await post<CatalogRelease>("/publish", { project, id: identity, name, version, description, extra_settings: extraSettings, exports });
      setPublished(entry);
      setCatalog(items => [...items.filter(item => versionKey(item) !== versionKey(entry)), entry]);
      setNotice(`${entry.name} ${entry.version} published.`);
    });
  }

  return <ModalLayer onEscape={onClose}><section className="integration-libraries" role="dialog" aria-modal="true" aria-labelledby="library-title">
    <header><h2 id="library-title">Integration Libraries</h2><button autoFocus type="button" onClick={onClose} aria-label="Close Integration Libraries">×</button></header>
    <nav aria-label="Library actions">
      <button type="button" aria-pressed={mode === "install"} onClick={() => setMode("install")}>Use a library</button>
      <button type="button" aria-pressed={mode === "publish"} onClick={() => setMode("publish")}>Create a library</button>
      <button type="button" aria-pressed={mode === "export"} onClick={() => setMode("export")}>Export a library</button>
    </nav>
    <main>
      <div ref={feedback}>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
      </div>
      {mode === "install" ? <>
        <h3>Installed in this project</h3>
        {pins.length === 0 && <p>Add a release from the catalog or import an .mlib file.</p>}
        {pins.length > 0 && <p>Use exported subtasks from Call Sub Task and map their public inputs and outputs.</p>}
        {pins.map(pin => <details key={pin.alias} open={pin.alias === initialAlias} onToggle={event => {
          if (event.currentTarget.open) setUsagesFor(pin.alias);
          if (!event.currentTarget.open && removing === pin.alias) setRemoving("");
        }}>
          <summary>{pin.library.name} {pin.library.version} · {pin.alias}{newerRelease(catalog, pin.library.id, pin.library.version) ? ` · ${newerRelease(catalog, pin.library.id, pin.library.version)!.version} available` : ""}</summary>
          <p>Public connections are read-only under Resources → Connections. Edit <code>library.{pin.alias}.*</code> in the project’s environment properties.</p>
          {categories.map(([category, label]) => {
            const assets = project[category].filter(item => item.library_origin?.alias === pin.alias && item.library_origin.public);
            return assets.length > 0 && <section key={category}><h4>{label}</h4><ul>{assets.map(item => <li key={item.id}>
              {item.name}
            </li>)}</ul></section>;
          })}
          {usagesFor === pin.alias && <section><h4>Used in this project</h4>{usages.length === 0 ? <p>Nothing in this project uses it yet.</p>
            : <ul>{usages.slice(0, 20).map(row => <li key={row.key}>{onOpenLocation
              ? <button type="button" onClick={() => onOpenLocation(row.location)}>{row.name}</button> : row.name} · {row.detail} · uses {row.asset}</li>)}
              {usages.length > 20 && <li>and {usages.length - 20} more</li>}</ul>}</section>}
          {pin.requires_republish && <p role="status">This older release cannot be exported. Publish a new version from its authoring project and upgrade this alias.</p>}
          <div className="library-actions">{newerRelease(catalog, pin.library.id, pin.library.version) && <button type="button" className="primary" disabled={busy} onClick={() => {
            const newer = newerRelease(catalog, pin.library.id, pin.library.version)!;
            selectRelease(newer); setAlias(pin.alias);
            requestAnimationFrame(() => releaseEditor.current?.scrollIntoView({ block: "nearest" }));
          }}>Update to {newerRelease(catalog, pin.library.id, pin.library.version)!.version}…</button>}<button type="button" disabled={busy || pin.requires_republish} onClick={() => void exportPin(pin)}>Export .mlib</button>
          <button type="button" disabled={busy} onClick={() => {
            setRemoving(pin.alias); setUsagesFor(pin.alias); setClearBindings(false); setReview(undefined);
          }}>Remove from project</button></div>
          {removing === pin.alias && <fieldset>
            <legend>Remove {pin.alias} from this project?</legend>
            {usagesFor === pin.alias && usages.length > 0 && <p role="alert">{usages.length} place{usages.length === 1 ? " uses" : "s use"} this library. Update {usages.length === 1 ? "it" : "them"} first; the list is above.</p>}
            <p>The catalog release stays available. Project properties are retained by default.</p>
            {!!pin.profile_defaults?.length && <label>
              <input type="checkbox" checked={clearBindings} disabled={busy}
                onChange={event => setClearBindings(event.target.checked)}/>
              Also remove the {pin.profile_defaults.length} declared settings and credentials from all profiles
            </label>}
            <div className="library-actions">
              <button type="button" disabled={busy} onClick={() => setRemoving("")}>Cancel</button>
              <button type="button" disabled={busy} onClick={() => void perform(async () => {
                const updated = await post<P>("/remove", { project, alias: pin.alias, clear_bindings: clearBindings });
                onChange(updated);
                setNotice(`${pin.library.name} removed from the project.`);
                setRemoving(""); setReview(undefined);
                if (archivePin?.alias === pin.alias) setArchiveSelection("");
              })}>Confirm removal</button>
            </div>
          </fieldset>}
        </details>)}
        <h3>Library catalog</h3>
        <label>Import .mlib file <input type="file" accept=".mlib" disabled={busy} onChange={event => {
          const file = event.target.files?.[0];
          if (file) void addRelease(file);
          event.target.value = "";
        }} /></label>
        <label>Library release <select value={selected} disabled={busy} onChange={event => {
          const entry = catalog.find(item => versionKey(item) === event.target.value);
          if (entry) selectRelease(entry);
          else setSelected("");
        }}><option value="">Select a library release</option>{catalog.map(entry =>
          <option key={versionKey(entry)} value={versionKey(entry)}>{entry.name} {entry.version}</option>
        )}</select></label>
        {release && <div ref={releaseEditor}>
          {release.description && <p>{release.description}</p>}
          <label>Project alias <input value={alias} disabled={busy} onChange={event => { setAlias(event.target.value); setReview(undefined); }} /></label>
          {aliasError && <p role="alert">{aliasError}</p>}
          {currentVersion && <p>This release is already installed under this alias.</p>}
          {release.settings.length > 0 && <details>
            <summary>Project settings ({release.settings.length})</summary>
            <p>Existing values are retained. Check each environment before running.</p>
            <ul>{release.settings.map(setting => <li key={setting.key}>
              <code>library.{alias}.{setting.key}</code> · {setting.data_type} · {setting.hasDefault
                ? "local default" : setting.required ? "supply in project" : "optional"}
            </li>)}</ul>
          </details>}
          {review && <div><h4>Version review</h4>{review.breakingChanges.length ? <ul>{review.breakingChanges.map(change => <li key={change}>{change}</li>)}</ul> : <p>The exported contracts match.</p>}
            {review.blockedBy && <p role="alert">{review.blockedBy} Update the reference in the project before applying this version.</p>}</div>}
          <div className="library-actions">
            <button type="button" className="primary" disabled={busy || !!aliasError || currentVersion || !!removing || Boolean(review?.blockedBy)} onClick={() => void attach()}>
              {review ? "Apply version change" : installed ? "Review version change" : "Add to project"}
            </button>
            <a href={downloadUrl(release)} download>Export .mlib</a>
            {release.removable && <button type="button" disabled={busy} onClick={() => void deleteRelease(release)}>Delete from catalog</button>}
          </div>
        </div>}
        <details>
          <summary>Control Plane catalog</summary>
          <label>Control Plane URL <input type="url" value={controlPlaneUrl} disabled={busy} onChange={event => {
            setControlPlaneUrl(event.target.value); setRemoteReleases([]);
            if (credential.startsWith("mina-sess_")) setCredential("");
          }} /></label>
          <ControlPlaneSignIn url={controlPlaneUrl} value={credential} disabled={busy} onChange={value => { setCredential(value); setRemoteReleases([]); }} />
          <label>Team ID <input value={teamId} disabled={busy} onChange={event => { setTeamId(event.target.value); setRemoteReleases([]); }} /></label>
          <div className="library-actions">
            <button type="button" disabled={busy || !controlPlaneUrl} onClick={() => void perform(async () => {
              setRemoteReleases(await post<RemoteRelease[]>("/control-plane/list", connection));
            })}>Load catalog</button>
            <button type="button" disabled={busy || !controlPlaneUrl || !release} onClick={() => void perform(async () => {
              if (!release) return;
              await post("/control-plane/publish", { ...connection, library_id: release.id, version: release.version, sha256: release.sha256 });
              setNotice(`${release.name} ${release.version} published to Control Plane.`);
            })}>Publish selected release</button>
          </div>
          {remoteReleases.map(entry => <div className="library-actions" key={`${entry.teamId}/${versionKey(entry)}`}>
            <span>{entry.name} {entry.version} · {entry.teamId}</span>
            <button type="button" disabled={busy} onClick={() => void perform(async () => {
              const item = await post<CatalogRelease>("/control-plane/install", {
                ...connection, teamId: entry.teamId, library_id: entry.id, version: entry.version, sha256: entry.sha256,
              });
              setCatalog(items => [...items.filter(previous => versionKey(previous) !== versionKey(item)), item]);
              selectRelease(item);
              setNotice("Library downloaded. Add it to the project to use it.");
            })}>Download to Studio</button>
          </div>)}
        </details>
      </> : mode === "export" ? <form onSubmit={event => {
        event.preventDefault();
        if (archivePin && !archivePin.requires_republish) void exportPin(archivePin);
        else if (archiveRelease) void downloadArchive(downloadUrl(archiveRelease), archiveRelease);
      }}>
        <label>Library release to export <select value={archiveSelection} disabled={busy} onChange={event => setArchiveSelection(event.target.value)}>
          <option value="">Select a library release</option>
          {pins.length > 0 && <optgroup label="Installed in this project">{pins.map(pin =>
            <option key={pin.alias} disabled={pin.requires_republish} value={`pin:${pin.alias}`}>{pin.library.name} {pin.library.version} · {pin.alias}{pin.requires_republish ? " (republish required)" : ""}</option>
          )}</optgroup>}
          {catalog.length > 0 && <optgroup label="Library catalog">{catalog.map(entry =>
            <option key={versionKey(entry)} value={`catalog:${versionKey(entry)}`}>{entry.name} {entry.version}</option>
          )}</optgroup>}
        </select></label>
        <button type="submit" className="primary" disabled={busy || archivePin?.requires_republish || (!archivePin && !archiveRelease)}>Export .mlib</button>
      </form> : <form onSubmit={event => { event.preventDefault(); void publish(); }}>
        <p><strong>Library environment · local</strong> — Referenced local settings and their non-secret defaults travel with this release. Mark sensitive properties as Password before publishing. Existing project overrides are preserved.</p>
        {catalog.some(entry => entry.removable) && <label>Start from <select value={continuing} onChange={event => {
          if (event.target.value) continueRelease(event.target.value);
          else { setContinuing(""); setIdentity(""); setName(""); setDescription(""); setVersion("1.0.0"); setExports(emptyExports()); setExtraSettings([]); setPublished(undefined); }
        }}><option value="">A new library</option>{catalog.filter((entry, index) => entry.removable && catalog.findIndex(item => item.id === entry.id) === index).map(entry =>
          <option key={entry.id} value={entry.id}>New version of {entry.name} (latest {entry.version})</option>)}</select></label>}
        <label>Library name <input required value={name} onChange={event => {
          setName(event.target.value);
          if (!continuing) setIdentity(event.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48));
        }} /></label>
        <label>Library ID <input required pattern="[a-z][a-z0-9\-]{0,47}" readOnly={!!continuing} value={identity} onChange={event => setIdentity(event.target.value)} /></label>
        <label>Version <input required value={version} onChange={event => setVersion(event.target.value)} /></label>
        <label>Description <textarea value={description} onChange={event => setDescription(event.target.value)} /></label>
        <details>
          <summary>Additional local properties ({extraSettings.length})</summary>
          <p>Referenced settings are included automatically. Choose any additional settings to expose.</p>
          <fieldset><legend>local.properties</legend>
            {(project.properties.local || []).map(item => <label key={item.key}>
              <input type="checkbox" checked={extraSettings.includes(item.key)}
                onChange={event => setExtraSettings(event.target.checked ? [...extraSettings, item.key] : extraSettings.filter(key => key !== item.key))}/>
              {item.key}{item.data_type === "password" ? " (credential required)" : ""}
            </label>)}
          </fieldset>
        </details>
        {categories.map(([category, label]) => {
          const assets = project[category].filter(item => !item.library_origin && (category !== "tasks" || item.kind === "subtask"));
          return assets.length > 0 && <fieldset key={category}><legend>{label} to expose</legend>{assets.map(item => <label key={item.id}>
            <input type="checkbox" checked={exports[category].includes(item.id)} onChange={event => setExports(previous => ({
              ...previous, [category]: event.target.checked ? [...previous[category], item.id] : previous[category].filter(id => id !== item.id),
            }))} />{item.name}
          </label>)}</fieldset>;
        })}
        <div className="library-actions"><button className="primary" disabled={busy || !hasSelection}>Publish version</button>
          {published && <a href={downloadUrl(published)} download>Export {published.version} .mlib</a>}
        </div>
      </form>}
    </main>
    <footer><button type="button" onClick={onClose}>Close</button></footer>
  </section></ModalLayer>;
}
