import { useState } from "react";
import ModalLayer from "./ModalLayer";
import { errorText } from "./apiError";
import { newStudioId } from "./studioObjectName";
import type { LockedProject } from "./projectLocks";

/** Another window has a project that is still open here, for example after this computer slept. */
export default function LostProjectDialog({ lost, name, changed, project, onCopied, onCloseTab, onClose }: {
  lost: LockedProject; name: string; changed: boolean; project: () => any;
  onCopied: (copy: any, response: Response) => void; onCloseTab: () => void; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const copy = async () => {
    setBusy(true); setError("");
    try {
      const source = project();
      if (!source) throw new Error("The project is no longer open in this window.");
      const base = String(source.name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || "project";
      const body = { ...source, id: `${base}-${newStudioId()}`, name: `${String(source.name).slice(0, 100)}-My-changes`,
        packaging: { ...source.packaging, artifact_name: "" } };
      const response = await fetch("/api/projects", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const saved = await response.json().catch(() => null);
      if (!response.ok) throw new Error(errorText(saved, `The copy could not be saved (HTTP ${response.status}).`));
      onCopied(saved, response);
    } catch (problem) { setError(problem instanceof Error ? problem.message : String(problem)); setBusy(false); }
  };
  return <ModalLayer onEscape={onClose}><section className="runtime-modal studio-choice-dialog" role="alertdialog" aria-modal="true" aria-labelledby="lost-project-title">
    <header><b id="lost-project-title">{name} is open elsewhere</b><button type="button" aria-label="Keep it open to read" onClick={onClose}>×</button></header>
    <main>
      <p>{lost.ownWindow ? "You opened this project in another Studio window of this browser." : `This project is now open by ${lost.openedBy}.`} Only one window can change it, so this window can no longer save it.</p>
      <p>{changed ? "You have unsaved changes here. Save them as a copy to keep them." : "You have no unsaved changes here."}</p>
      {error && <p role="alert">{error}</p>}
    </main>
    <footer>
      <button type="button" disabled={busy} onClick={onClose}>Keep it open to read</button>
      <button type="button" disabled={busy} onClick={onCloseTab}>{changed ? "Close without saving" : "Close the tab"}</button>
      <button type="button" className="primary" disabled={busy} onClick={() => void copy()}>{busy ? "Saving…" : "Save as a copy"}</button>
    </footer>
  </section></ModalLayer>;
}
