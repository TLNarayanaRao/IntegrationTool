import { useState } from "react";
import { Settings2, ShieldCheck } from "lucide-react";
import type { SharedConnection } from "./SharedConnectionSelect";

/** The configuration panel of the connection selected in Project Explorer. */
export default function ConnectionConfig({ resource, readOnly, onEdit, onTest, onChange }: {
  resource: SharedConnection; readOnly?: boolean; onEdit: () => void; onTest: () => void; onChange: (config: Record<string, any>) => void;
}) {
  const [text, setText] = useState<string | null>(null), [error, setError] = useState("");
  const apply = () => {
    try {
      const config = JSON.parse(text ?? "");
      if (!config || typeof config !== "object" || Array.isArray(config)) throw new Error("Enter one JSON object.");
      onChange(config);
      setText(null);
      setError("");
    } catch (failure) { setError(`Not applied. ${failure instanceof Error ? failure.message : "The JSON is not valid."}`); }
  };
  return <div className="config-body">
    <label>Name<input readOnly value={resource.name}/></label>
    <label>Type<input disabled value={resource.type.toUpperCase()}/></label>
    <div className="wide task-variable-config">
      <button type="button" onClick={onEdit}><Settings2 aria-hidden="true"/> {readOnly ? "Open library" : "Edit connection"}</button>
      <button type="button" onClick={onTest}><ShieldCheck aria-hidden="true"/> Test connection</button>
    </div>
    {!readOnly && <details className="wide" onToggle={event => { if (!event.currentTarget.open) { setText(null); setError(""); } }}>
      <summary>Configuration JSON (shows saved passwords)</summary>
      <textarea aria-label="Configuration JSON" rows={12} spellCheck={false} value={text ?? JSON.stringify(resource.config, null, 2)}
        onChange={event => { setText(event.target.value); setError(""); }}/>
      {error && <p role="alert">{error}</p>}
      <div className="task-variable-config">
        <button type="button" disabled={text === null} onClick={apply}>Apply JSON</button>
        <button type="button" disabled={text === null} onClick={() => { setText(null); setError(""); }}>Revert</button>
      </div>
    </details>}
  </div>;
}
