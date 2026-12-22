import { useState } from "react";
import ModalLayer from "./ModalLayer";
import "./transports-dialog.css";
import { TRANSPORT_PALETTE_GROUPS } from "./installedGroups";

type Desktop = { setInstalledPaletteGroups?: (groups: string[] | null) => Promise<string[] | null> };

/** macOS and Linux: choose the transports shown in the palette (Windows setup has its own page). */
export default function TransportsDialog({ installed, onClose }: { installed: Set<string> | null; onClose: () => void }) {
  const [selected, setSelected] = useState(() => new Set<string>(installed ?? TRANSPORT_PALETTE_GROUPS));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const toggle = (name: string) => setSelected(current => {
    const next = new Set(current);
    if (next.has(name)) next.delete(name); else next.add(name);
    return next;
  });
  const save = async () => {
    const desktop = (globalThis as { minaDesktop?: Desktop }).minaDesktop;
    if (!desktop?.setInstalledPaletteGroups) { setError("Transports can be chosen only in the desktop Studio."); return; }
    setSaving(true);
    setError("");
    try {
      const all = TRANSPORT_PALETTE_GROUPS.every(name => selected.has(name));
      await desktop.setInstalledPaletteGroups(all ? null : TRANSPORT_PALETTE_GROUPS.filter(name => selected.has(name)));
      // The palette is built once at startup; save open work before reloading.
      window.location.reload();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      setSaving(false);
    }
  };
  return <ModalLayer className="modal-backdrop" onEscape={onClose}>
    <section className="runtime-modal help-dialog transports-dialog" role="dialog" aria-modal="true" aria-labelledby="transports-dialog-title">
      <header><b id="transports-dialog-title">Transports and connectors</b><button type="button" onClick={onClose} aria-label="Close transports">×</button></header>
      <main>
        <p>Choose the transports shown in the activity palette. Flow control, data, file, HTTP and the general activities are always shown. The Java Activity is shown while EMS, JMS, JBoss MQ, SAP or JDBC is selected.</p>
        <fieldset className="transports-list">
          <legend>Transports</legend>
          {TRANSPORT_PALETTE_GROUPS.map(name => <label key={name}>
            <input type="checkbox" checked={selected.has(name)} onChange={() => toggle(name)}/> {name}
          </label>)}
        </fieldset>
        <p>Save your projects first: Studio reloads to apply the change.</p>
        {error && <p role="alert" className="error">{error}</p>}
      </main>
      <footer>
        <button type="button" onClick={onClose}>Cancel</button>
        <button type="button" className="primary" disabled={saving} onClick={save}>{saving ? "Saving…" : "Save and reload"}</button>
      </footer>
    </section>
  </ModalLayer>;
}
