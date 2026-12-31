import { errorText } from "./apiError";
import { useEffect, useRef, useState } from "react";
import { ToolDialog } from "./DailyTools";
import { CopyableResult } from "./IntegrationUtilities";
import { toolSamples } from "./toolSamples";

export default function RecordPreview({ tool, initial, onClose }: {
  tool: "record-join" | "record-diff"; initial?: string; onClose: () => void;
}) {
  const join = tool === "record-join";
  const example = toolSamples.find(sample => sample.tool === tool)!;
  const [source, setSource] = useState(() => initial ?? JSON.stringify(JSON.parse(example.input), null, 2));
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function preview() {
    if (pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setBusy(true);
    setError("");
    setResult("");
    try {
      const response = await fetch("/api/studio/record-preview", {
        method: "POST", signal: request.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ operation: join ? "join_records" : "compare_records", input: source }),
      });
      const body = await response.json();
      if (!response.ok || typeof body.output !== "string") throw new Error(errorText(body, "Preview failed."));
      setResult(body.output);
    } catch (reason) {
      if (!request.signal.aborted) setError((reason as Error).message);
    } finally {
      pending.current = null;
      if (!request.signal.aborted) setBusy(false);
    }
  }

  return <ToolDialog title={example.name} onClose={onClose} run={() => void preview()}
    disabled={busy || !source.trim() || source.length > 250000}
    action={busy ? "Running…" : join ? "Join records" : "Compare snapshots"}>
    <p>{join ? "Set recordKey and referenceKey to dotted paths. Use Left to keep unmatched rows or Inner to skip them."
      : "Set recordKey to a unique field in both snapshots. Include all rows to avoid false deletions."}</p>
    <label>Input JSON<textarea autoFocus spellCheck={false} rows={12} value={source} disabled={busy}
      onChange={event => { setSource(event.target.value); setError(""); setResult(""); }}/></label>
    <small>Sent to the Studio backend for preview. Use sample data.</small>
    {source.length > 250000 && <p role="alert">Limit the preview to 250,000 characters.</p>}
    {error && <p role="alert">{error}</p>}
    {result && <CopyableResult label="Activity output" value={result} rows={10}/>}
  </ToolDialog>;
}
