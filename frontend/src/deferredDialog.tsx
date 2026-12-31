import { useEffect, useState, type ComponentType } from "react";
import ModalLayer from "./ModalLayer";

/** The same for a part of an open dialog: the rest of the dialog stays usable while it loads or when it cannot. */
export function deferredPart<P extends object>(load: () => Promise<ComponentType<P>>) {
  let cached: ComponentType<P> | undefined;
  return function DeferredPart(props: P) {
    const [Part, setPart] = useState<ComponentType<P> | undefined>(() => cached);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
      if (Part) return;
      let active = true;
      load().then(result => { cached = result; if (active) setPart(() => result); }, () => { if (active) setFailed(true); });
      return () => { active = false; };
    }, [Part]);
    return Part ? <Part {...props}/> : <p role={failed ? "alert" : "status"}>{failed
      ? "This part could not be loaded. Check your connection, then close this window and open it again." : "Loading…"}</p>;
  };
}

// Each optional dialog owns its loading state. A failed or cancelled download
// must never replace the workspace or discard edits in another project.
export function deferredDialog<P extends object>(load: () => Promise<{default: ComponentType<P>}>) {
  let cached: {default: ComponentType<P>} | null = null;
  return function DeferredDialog(props: P & {onClose: () => void}) {
    const [module, setModule] = useState(() => cached);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
      if (module) return;
      let active = true;
      load().then(
        result => { cached = result; if (active) setModule(result); },
        () => { if (active) setFailed(true); },
      );
      return () => { active = false; };
    }, [module]);
    if (module) return <module.default {...props} />;
    return <ModalLayer onKeyDown={event => {
      if (event.key === "Escape") { event.stopPropagation(); props.onClose(); }
    }}>
      <div className="runtime-modal workspace-modal" role="dialog" aria-modal="true"
        aria-label="Open Studio dialog" style={{width: 380, height: "auto", padding: 16, overflow: "auto"}}>
        <p role={failed ? "alert" : "status"}>{failed
          ? "Studio could not load this dialog. Check your connection and reopen it. Save your work before refreshing Studio."
          : "Opening dialog…"}</p>
        <button type="button" onClick={props.onClose}>{failed ? "Close" : "Cancel"}</button>
      </div>
    </ModalLayer>;
  };
}
