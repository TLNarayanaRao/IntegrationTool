import { useState } from "react";
import type { ToolSampleFile } from "./toolSamples";
import { ToolDialog } from "./DailyTools";
import { convertLineEndings, LINE_ENDING_FILE_LIMIT } from "./dailyToolHelpers";
import { CopyableResult } from "./IntegrationUtilities";
import { inspectJsonPointer, MAX_MASK_PAYLOAD_BYTES } from "./jsonMasker";

export function JsonPointerInspector({ onClose, initial }: { initial?: { input: string; pointer: string }; onClose: () => void }) {
  const [source, setSource] = useState(initial?.input ?? "");
  const [pointer, setPointer] = useState(initial?.pointer ?? "");
  const [result, setResult] = useState<string>();
  const [error, setError] = useState("");

  function reset() { setResult(undefined); setError(""); }

  return <ToolDialog title="JSON Pointer Inspector" action="Find value" disabled={!source.trim()} onClose={onClose} run={() => {
    try { setResult(inspectJsonPointer(source, pointer)); setError(""); }
    catch (reason) { setResult(undefined); setError((reason as Error).message); }
  }}>
    <fieldset>
      <label>JSON payload<textarea autoFocus rows={6} spellCheck={false} value={source} maxLength={MAX_MASK_PAYLOAD_BYTES}
        onChange={event => { setSource(event.target.value); reset(); }}/></label>
      <label className="developer-tool-wide">JSON Pointer<input placeholder="/orders/0/id" spellCheck={false} value={pointer} maxLength={4096}
        onChange={event => { setPointer(event.target.value); reset(); }}/></label>
      <small>Leave the pointer blank for the root. Array indexes start at zero.</small>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    {result !== undefined && <CopyableResult label="Selected JSON value" value={result} rows={5}/>}
  </ToolDialog>;
}

export function LineEndingConverter({ onClose, onDownload, initialFile }: {
  initialFile?: ToolSampleFile;
  onClose: () => void;
  onDownload: (blob: Blob, name: string) => void;
}) {
  const [mode, setMode] = useState<"text" | "file">(initialFile ? "file" : "text");
  const [source, setSource] = useState("");
  const [file, setFile] = useState<File | undefined>(() => initialFile ? new File([initialFile.text], initialFile.name, { type: "text/plain" }) : undefined);
  const [ending, setEnding] = useState<"LF" | "CRLF">("LF");
  const [result, setResult] = useState<ReturnType<typeof convertLineEndings>>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function reset() { setResult(undefined); setError(""); }

  async function convert() {
    reset();
    setBusy(true);
    try {
      let input = source;
      if (mode === "file" && file) {
        if (file.size > LINE_ENDING_FILE_LIMIT) throw new Error("Choose a UTF-8 text file of up to 2 MiB.");
        const bytes = await file.arrayBuffer();
        try { input = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes); }
        catch { throw new Error("The file is not valid UTF-8."); }
      }
      setResult(convertLineEndings(input, ending));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <ToolDialog title="Line Ending Converter" action={busy ? "Reading file…" : "Convert line endings"}
    disabled={busy || (mode === "file" ? !file : !source)} onClose={onClose} run={() => void convert()}>
    <fieldset disabled={busy} className="developer-checksum-fields">
      <label>Source<select value={mode} onChange={event => {
        setMode(event.target.value === "file" ? "file" : "text"); setFile(undefined); reset();
      }}><option value="text">Pasted text</option><option value="file">UTF-8 file</option></select></label>
      <label>Output line endings<select value={ending} onChange={event => {
        setEnding(event.target.value === "CRLF" ? "CRLF" : "LF"); reset();
      }}><option value="LF">LF (Unix)</option><option value="CRLF">CRLF (Windows)</option></select></label>
      {mode === "text" ? <label className="developer-tool-wide">Text<textarea rows={6} spellCheck={false}
        value={source} maxLength={LINE_ENDING_FILE_LIMIT} onChange={event => { setSource(event.target.value); reset(); }}/></label>
        : <label className="developer-tool-wide">Select UTF-8 file<input type="file"
          onChange={event => { setFile(event.target.files?.[0]); reset(); }}/>
          {file && <small>Loaded file ({file.name})</small>}</label>}
      <small>Load a file to count its original line endings. Browsers can normalize pasted line breaks.</small>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p role="status">Input line endings · {result.counts.CRLF} CRLF · {result.counts.LF} LF · {result.counts.CR} CR</p>
      <label>Output preview<textarea readOnly rows={5} spellCheck={false} value={result.output}/></label>
      <div className="developer-tool-actions"><button type="button" onClick={() => onDownload(
        new Blob([result.output], { type: "text/plain;charset=utf-8" }), `converted-${ending.toLowerCase()}.txt`,
      )}>Download {ending} text</button></div>
    </>}
  </ToolDialog>;
}
