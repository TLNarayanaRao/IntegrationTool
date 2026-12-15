import type { ToolSampleFile } from "./toolSamples";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Braces, CheckCircle2, ClipboardPaste, CodeXml, Columns3, Copy, Edit3, FileJson, FilePlus2, FileText, FolderOpen, Save, Search, Undo2, WrapText, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { newStudioId } from "./studioObjectName";
import "./file-utilities.css";
import "./file-utilities-layout.css";

export type UtilityMode = "xml" | "json" | "text" | "compare";
type FileReference = { id: string; name: string; size: number; modified?: number; file?: File; scratch?: boolean };
type FileWindow = { reference: FileReference; offset: number; bytes: Uint8Array; text: string; binary: boolean; eof: boolean };
const DEFAULT_WINDOW = 1024 * 1024, MAX_WINDOW = 4 * 1024 * 1024, MAX_PRETTY = 16 * 1024 * 1024, MAX_COMPARE_ROWS = 10000;
const completeWindow = (view: FileWindow) => view.offset === 0 && view.eof;
const windowExportName = (view: FileWindow) => `${view.reference.name}.part-${view.offset}`;

const bytesFromBase64 = (value: string) => { const raw = atob(value), output = new Uint8Array(raw.length); for (let index = 0; index < raw.length; index += 1) output[index] = raw.charCodeAt(index); return output; };
const bytesToBase64 = (bytes: Uint8Array) => { let binary = ""; for (let offset = 0; offset < bytes.length; offset += 32768) binary += String.fromCharCode(...bytes.subarray(offset, offset + 32768)); return btoa(binary); };
const looksBinary = (bytes: Uint8Array) => { const sample = bytes.subarray(0, Math.min(bytes.length, 8192)); if (sample.includes(0)) return true; let controls = 0; sample.forEach((value) => { if (value < 9 || (value > 13 && value < 32)) controls += 1; }); return sample.length > 0 && controls / sample.length > .08; };
const decode = (bytes: Uint8Array) => new TextDecoder("utf-8", { fatal: false }).decode(bytes);
const alignUtf8Window = (bytes: Uint8Array, offset: number, eof: boolean) => {
  let start = 0, end = bytes.length;
  if (offset > 0) while (start < Math.min(4, end) && (bytes[start] & 0xc0) === 0x80) start += 1;
  if (!eof && end > start) {
    let lead = end - 1;
    while (lead > start && end - lead <= 4 && (bytes[lead] & 0xc0) === 0x80) lead -= 1;
    const first = bytes[lead], expected = first < 0x80 ? 1 : first >= 0xf0 ? 4 : first >= 0xe0 ? 3 : first >= 0xc0 ? 2 : 1;
    if (end - lead < expected) end = lead;
  }
  return { bytes: bytes.subarray(start, end), offset: offset + start };
};
const formatBytes = (value: number) => value < 1024 ? `${value} B` : value < 1048576 ? `${(value / 1024).toFixed(1)} KB` : value < 1073741824 ? `${(value / 1048576).toFixed(1)} MB` : `${(value / 1073741824).toFixed(2)} GB`;
const hexLines = (bytes: Uint8Array, start: number) => Array.from({ length: Math.ceil(bytes.length / 16) }, (_, row) => { const slice = bytes.subarray(row * 16, row * 16 + 16), hex = Array.from(slice).map((value) => value.toString(16).padStart(2, "0")).join(" ").padEnd(47), ascii = Array.from(slice).map((value) => value >= 32 && value < 127 ? String.fromCharCode(value) : ".").join(""); return `${(start + row * 16).toString(16).padStart(8, "0")}  ${hex}  ${ascii}`; }).join("\n");
const bytesFromHexLines = (value: string) => {
  const output: number[] = [];
  for (const line of value.split("\n")) {
    if (!line.trim()) continue;
    const row = line.match(/^[0-9a-f]{8,} {2}(.*)$/i)?.[1] ?? "";
    const column = row.slice(0, 47).trimEnd();
    if (!column || !/^[0-9a-f]{2}(?: [0-9a-f]{2}){0,15}$/i.test(column) ||
        (row.length > 47 && row.slice(47, 49) !== "  ")) {
      throw new Error("Invalid hexadecimal row. Keep the address and complete byte pairs intact.");
    }
    for (const pair of column.split(" ")) output.push(Number.parseInt(pair, 16));
  }
  return new Uint8Array(output);
};
const decodeAngleEntities = (value: string) => value.replaceAll("&lt;", "<").replaceAll("&gt;", ">");
const prettyXml = (source: string) => {
  const document = new DOMParser().parseFromString(source, "application/xml");
  const error = document.getElementsByTagNameNS("http://www.mozilla.org/newlayout/xml/parsererror.xml", "parsererror")[0];
  if (error) throw new Error(error.textContent?.split("\n")[0] || "XML is not well formed.");
  const root = document.documentElement;
  let addedWhitespace = 0;
  function indent(element: Element, depth: number) {
    if (depth >= 100 || element.getAttributeNS("http://www.w3.org/XML/1998/namespace", "space") === "preserve") return;
    const children = [...element.childNodes];
    if (!children.some(child => child.nodeType === Node.ELEMENT_NODE)
      || children.some(child => child.nodeType === Node.CDATA_SECTION_NODE
        || (child.nodeType === Node.TEXT_NODE && /[^\t\n\r ]/.test(child.nodeValue || "")))) return;
    addedWhitespace += children.length * (1 + 2 * (depth + 1));
    if (addedWhitespace > MAX_PRETTY) throw new Error("Indentation would exceed the formatting size limit.");
    for (const child of children) {
      if (child.nodeType === Node.TEXT_NODE) { child.parentNode?.removeChild(child); continue; }
      element.insertBefore(document.createTextNode(`\n${"  ".repeat(depth + 1)}`), child);
      if (child instanceof Element) indent(child, depth + 1);
    }
    element.append(document.createTextNode(`\n${"  ".repeat(depth)}`));
  }
  indent(root, 0);
  const declaration = source.match(/^\uFEFF?(<\?xml\s[^]*?\?>)/)?.[1];
  return (declaration ? `${declaration}\n` : "") + new XMLSerializer().serializeToString(document);
};
const prettyJson = (source: string) => {
  JSON.parse(source);
  // Format the original tokens to preserve large integers, exponent notation, and string escapes.
  const tokens = source.matchAll(/"[^"\\]*(?:\\[^][^"\\]*)*"|[^\s\[\]{},:]+|[\[\]{},:]/g);
  let output = "", depth = 0, previous = "";
  const line = () => `\n${"  ".repeat(Math.min(depth, 100))}`;
  for (const [token] of tokens) {
    if (token === "}" || token === "]") {
      depth -= 1;
      if (previous !== "{" && previous !== "[") output += line();
    } else if (previous === "{" || previous === "[" || previous === ",") {
      output += line();
    }
    output += token === ":" ? ": " : token;
    if (output.length > MAX_PRETTY * 2) throw new Error("Indentation would exceed the formatting size limit.");
    if (token === "{" || token === "[") depth += 1;
    previous = token;
  }
  return output;
};

async function chooseBrowserFile(accept = ""): Promise<FileReference | null> {
  return new Promise(resolve => {
    const input = document.createElement("input");
    const finish = (value: FileReference | null) => { input.remove(); resolve(value); };
    input.type = "file";
    input.accept = accept;
    input.hidden = true;
    input.oncancel = () => finish(null);
    input.onchange = () => {
      const file = input.files?.[0];
      finish(file ? { id: `browser-${newStudioId()}`, name: file.name, size: file.size, modified: file.lastModified, file } : null);
    };
    document.body.append(input);
    try {
      if (typeof input.showPicker === "function") input.showPicker();
      else input.click();
    } catch (error) {
      input.remove();
      throw error;
    }
  });
}

function alignLines(left: string[], right: string[]) {
  const rows: Array<{ leftNumber?: number; rightNumber?: number; left: string; right: string; kind: "same" | "changed" | "added" | "removed" }> = [], lookahead = 24;
  let a = 0, b = 0;
  while (a < left.length || b < right.length) {
    if (left[a] === right[b]) { rows.push({ leftNumber: a + 1, rightNumber: b + 1, left: left[a] || "", right: right[b] || "", kind: "same" }); a += 1; b += 1; continue; }
    let nextLeft = -1, nextRight = -1;
    for (let distance = 1; distance <= lookahead && nextLeft < 0 && nextRight < 0; distance += 1) { if (a + distance < left.length && left[a + distance] === right[b]) nextLeft = distance; if (b + distance < right.length && right[b + distance] === left[a]) nextRight = distance; }
    if (nextLeft > 0 && (nextRight < 0 || nextLeft <= nextRight)) { rows.push({ leftNumber: a + 1, left: left[a], right: "", kind: "removed" }); a += 1; continue; }
    if (nextRight > 0) { rows.push({ rightNumber: b + 1, left: "", right: right[b], kind: "added" }); b += 1; continue; }
    if (a < left.length && b < right.length) { rows.push({ leftNumber: a + 1, rightNumber: b + 1, left: left[a], right: right[b], kind: "changed" }); a += 1; b += 1; }
    else if (a < left.length) { rows.push({ leftNumber: a + 1, left: left[a], right: "", kind: "removed" }); a += 1; }
    else { rows.push({ rightNumber: b + 1, left: "", right: right[b], kind: "added" }); b += 1; }
  }
  return rows;
}

function useChunkReader() {
  const browserFiles = useRef(new Map<string, File>());
  const choose = async (mode: UtilityMode): Promise<FileReference | null> => {
    const extensions = mode === "xml" ? ["xml", "xsd", "wsdl"] : mode === "json" ? ["json", "jsonl"] : [];
    if (window.minaDesktop) return window.minaDesktop.openUtilityFile({ title: mode === "compare" ? "Select file to compare" : `Open ${mode.toUpperCase()} file`, filterName: `${mode.toUpperCase()} files`, extensions });
    const reference = await chooseBrowserFile(extensions.length ? extensions.map((item) => `.${item}`).join(",") : "");
    if (reference?.file) browserFiles.current.set(reference.id, reference.file);
    return reference;
  };
  const read = async (reference: FileReference, offset: number, length: number, fixedBoundary = false): Promise<FileWindow> => {
    let bytes: Uint8Array, size = reference.size;
    // A comparison advances both sides by the same byte count. Read enough extra
    // bytes to finish a UTF-8 character whose first byte belongs to this window.
    const readLength = fixedBoundary ? length + 3 : length;
    if (reference.file || browserFiles.current.has(reference.id)) bytes = new Uint8Array(await (reference.file || browserFiles.current.get(reference.id))!.slice(offset, offset + readLength).arrayBuffer());
    else if (readLength <= MAX_WINDOW) {
      const result = await window.minaDesktop!.readUtilityFileChunk({ id: reference.id, offset, length: readLength });
      bytes = bytesFromBase64(result.base64); size = result.size;
    } else {
      bytes = new Uint8Array(readLength);
      let loaded = 0;
      while (loaded < readLength) {
        const chunk = await window.minaDesktop!.readUtilityFileChunk({
          id: reference.id, offset: offset + loaded, length: Math.min(MAX_WINDOW, readLength - loaded),
        });
        if (chunk.size !== reference.size) throw new Error("The file size changed. Reopen it before formatting.");
        const part = bytesFromBase64(chunk.base64);
        if (!part.length) break;
        bytes.set(part, loaded);
        loaded += part.length;
      }
      bytes = bytes.subarray(0, loaded);
    }
    const binary = looksBinary(bytes);
    if (fixedBoundary && bytes.length > length) {
      let end = length;
      while (!binary && end < bytes.length && (bytes[end] & 0xc0) === 0x80) end += 1;
      bytes = bytes.subarray(0, end);
    }
    const fileEof = offset + bytes.length >= size;
    if (!binary) { const aligned = alignUtf8Window(bytes, offset, fileEof); bytes = aligned.bytes; offset = aligned.offset; }
    return { reference: { ...reference, size }, offset, bytes, binary, text: binary ? hexLines(bytes, offset) : decode(bytes), eof: fileEof };
  };
  const close = (reference?: FileReference) => { if (!reference) return; browserFiles.current.delete(reference.id); if (window.minaDesktop) void window.minaDesktop.closeUtilityFile(reference.id); };
  const save = async (reference: FileReference, offset: number, originalLength: number, replacement: string | Uint8Array): Promise<FileReference> => {
    const bytes = typeof replacement === "string" ? new TextEncoder().encode(replacement) : replacement;
    if (window.minaDesktop) {
      const result = await window.minaDesktop.saveUtilityFileWindow({ id: reference.id, offset, originalLength, base64: bytesToBase64(bytes), expectedModified: reference.modified });
      return { ...reference, ...result };
    }
    const source = reference.file || browserFiles.current.get(reference.id);
    if (!source) throw new Error("The browser file handle is no longer available.");
    const replacementBuffer = Uint8Array.from(bytes).buffer;
    const updatedFile = new File([source.slice(0, offset), replacementBuffer, source.slice(offset + originalLength)], reference.name, { type: source.type, lastModified: Date.now() });
    browserFiles.current.set(reference.id, updatedFile);
    const url = URL.createObjectURL(updatedFile), anchor = document.createElement("a");
    anchor.href = url; anchor.download = reference.name; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    return { ...reference, size: updatedFile.size, modified: updatedFile.lastModified, file: updatedFile };
  };
  const saveAs = async (name: string, replacement: string | Uint8Array, mode: UtilityMode): Promise<FileReference | null> => {
    const bytes = typeof replacement === "string" ? new TextEncoder().encode(replacement) : replacement;
    const extensions = mode === "xml" ? ["xml", "xsd", "wsdl"] : mode === "json" ? ["json", "jsonl"] : [name.includes(".") ? name.split(".").pop()! : "txt"];
    if (window.minaDesktop) return window.minaDesktop.saveUtilityFileAs({ filename: name, title: "Save editor content as", filterName: mode === "compare" ? "Document" : `${mode.toUpperCase()} file`, extensions, base64: bytesToBase64(bytes) });
    const file = new File([Uint8Array.from(bytes).buffer], name, { type: "text/plain", lastModified: Date.now() }), url = URL.createObjectURL(file), anchor = document.createElement("a"), id = `browser-${newStudioId()}`;
    anchor.href = url; anchor.download = name; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); browserFiles.current.set(id, file);
    return { id, name, size: file.size, modified: file.lastModified, file };
  };
  return { choose, read, save, saveAs, close };
}

function FilePager({ value, pageSize, setPageSize, navigate, locked = false }: { value?: FileWindow; pageSize: number; setPageSize: (value: number) => void; navigate: (offset: number) => void; locked?: boolean }) {
  if (!value) return null;
  const end = value.offset + value.bytes.length;
  return <div className="utility-pager"><button disabled={locked || !value.offset} onClick={() => navigate(Math.max(0, value.offset - pageSize))}><ArrowLeft/> Previous</button><span>{formatBytes(value.offset)}–{formatBytes(end)} of {formatBytes(value.reference.size)}</span><select aria-label="File window size" disabled={locked} value={pageSize} onChange={(event) => setPageSize(Number(event.target.value))}><option value={262144}>256 KB window</option><option value={1048576}>1 MB window</option><option value={4194304}>4 MB window</option></select><button disabled={locked || value.eof} onClick={() => navigate(end)}>Next <ArrowRight/></button></div>;
}

function sampleWindow(file?: ToolSampleFile): FileWindow | undefined {
  if (!file) return;
  const bytes = new TextEncoder().encode(file.text);
  return {
    reference: { id: 'scratch-' + newStudioId(), name: file.name, size: bytes.length, scratch: true },
    offset: 0, bytes, text: file.text, binary: false, eof: true,
  };
}

function Viewer({ mode, sample, search }: { mode: "xml" | "json" | "text"; sample?: ToolSampleFile; search?: string }) {
  const reader = useChunkReader(), [view, setView] = useState(() => sampleWindow(sample)), [pageSize, setPageSize] = useState(DEFAULT_WINDOW), [draft, setDraft] = useState<string | null>(null), [decodeAngles, setDecodeAngles] = useState(false), [wrapLines, setWrapLines] = useState(true), [query, setQuery] = useState(search ?? ""), [message, setMessage] = useState(sample ? "Example loaded." : "Select a file to begin."), [busy, setBusy] = useState(false);
  const closeRef = useRef(reader.close), activeReference = useRef<FileReference | undefined>(undefined), editorRef = useRef<HTMLTextAreaElement | null>(null); activeReference.current = view?.reference;
  useEffect(() => () => closeRef.current(activeReference.current), []);
  const base = mode === "xml" && decodeAngles ? decodeAngleEntities(view?.text || "") : view?.text || "", displayed = draft ?? base, dirty = Boolean(view && (draft !== null || decodeAngles));
  const canDiscard = () => !dirty || window.confirm("Discard the unsaved editor changes?");
  const load = async (reference: FileReference, offset = 0, length = pageSize) => {
    setBusy(true);
    const replacing = reference.id !== view?.reference.id;
    try {
      const next = await reader.read(reference, offset, length);
      if (replacing) reader.close(view?.reference);
      setView(next); setDraft(null); setDecodeAngles(false);
      setMessage(next.binary ? "Binary content detected; displaying a bounded hexadecimal window." : next.reference.size > MAX_PRETTY ? "Large-file mode: edit and save the current bounded window." : "File window loaded and ready to edit.");
    } catch (error: any) {
      if (replacing) reader.close(reference);
      setMessage(error.message || "Unable to read file.");
    } finally { setBusy(false); }
  };
  const open = async () => {
    if (busy || !canDiscard()) return;
    setBusy(true);
    try {
      const next = await reader.choose(mode);
      if (next) await load(next);
    } catch (error: any) { setMessage(error.message || "Unable to open the file picker."); }
    finally { setBusy(false); }
  };
  const create = () => { if (!canDiscard()) return; reader.close(view?.reference); const name = `untitled.${mode}`, reference: FileReference = { id: `scratch-${newStudioId()}`, name, size: 0, scratch: true }; setView({ reference, offset: 0, bytes: new Uint8Array(), text: "", binary: false, eof: true }); setDraft(""); setDecodeAngles(false); setMessage(`New ${mode.toUpperCase()} document. Type or paste content, then choose Save or Save As.`); setTimeout(() => editorRef.current?.focus(), 0); };
  const pretty = async () => {
    if (!view || view.binary || busy) return;
    const complete = completeWindow(view);
    if (!complete && (draft !== null || view.reference.size > MAX_PRETTY)) {
      setMessage(draft !== null ? "Save or revert window edits before formatting the complete document." : "Pretty print supports complete documents up to 16 MB.");
      return;
    }
    setBusy(true);
    try {
      const whole = complete ? view : await reader.read(view.reference, 0, view.reference.size);
      const source = draft ?? whole.text;
      if (source.length > MAX_PRETTY || new TextEncoder().encode(source).length > MAX_PRETTY) {
        throw new Error("Pretty print supports documents up to 16 MiB.");
      }
      const formatted = mode === "xml" ? prettyXml(source) : prettyJson(source);
      setView(whole);
      setDraft(mode === "xml" && decodeAngles ? decodeAngleEntities(formatted) : formatted);
      setMessage("Pretty print prepared. Save to write the changes.");
    } catch (error: any) { setMessage(`${mode.toUpperCase()} formatting failed: ${error.message}`); }
    finally { setBusy(false); }
  };
  const saveAs = async () => {
    if (!view || busy) return;
    setBusy(true);
    try {
      const complete = completeWindow(view);
      const replacement = view.binary ? bytesFromHexLines(displayed) : displayed;
      const reference = await reader.saveAs(complete ? view.reference.name : windowExportName(view), replacement, complete ? mode : "text");
      if (!reference) { setMessage("Save As canceled."); return; }
      if (!complete) {
        reader.close(reference);
        setMessage(`Exported the current window as ${reference.name}.`);
        return;
      }
      const next = await reader.read(reference, 0, pageSize).catch(error => { reader.close(reference); throw error; });
      reader.close(view.reference);
      setView(next);
      setDraft(null); setDecodeAngles(false);
      setMessage(window.minaDesktop ? `Saved as ${reference.name}.` : `Downloaded ${reference.name}.`);
    } catch (error: any) { setMessage(`Save As failed: ${error.message}`); }
    finally { setBusy(false); }
  };
  const save = async () => { if (!view || !dirty) return; if (view.reference.scratch) { await saveAs(); return; } setBusy(true); try { const replacement = view.binary ? bytesFromHexLines(displayed) : displayed, reference = await reader.save(view.reference, view.offset, view.bytes.length, replacement); const next = await reader.read(reference, view.offset, pageSize); setView(next); setDraft(null); setDecodeAngles(false); setMessage(window.minaDesktop ? "Changes saved safely to the file." : "Edited file downloaded by the browser."); } catch (error: any) { setMessage(`Save failed: ${error.message}`); } finally { setBusy(false); } };
  const paste = async () => { try { const value = await navigator.clipboard.readText(); if (!view) { const reference: FileReference = { id: `scratch-${newStudioId()}`, name: `untitled.${mode}`, size: 0, scratch: true }; setView({ reference, offset: 0, bytes: new Uint8Array(), text: "", binary: false, eof: true }); setDraft(value); } else { const editor = editorRef.current, start = editor?.selectionStart ?? displayed.length, end = editor?.selectionEnd ?? start; setDraft(`${displayed.slice(0, start)}${value}${displayed.slice(end)}`); setTimeout(() => { if (editorRef.current) { editorRef.current.focus(); editorRef.current.selectionStart = editorRef.current.selectionEnd = start + value.length; } }, 0); } setMessage("Clipboard content inserted into the editor."); } catch { setMessage("Clipboard access was unavailable. Focus the editor and use Ctrl+V."); } };
  const matchingLines = useMemo(() => {
    if (!query) return 0;
    const needle = query.toLowerCase();
    let matches = 0;
    for (const [line] of displayed.matchAll(/[^\n]+/g)) if (line.toLowerCase().includes(needle)) matches++;
    return matches;
  }, [displayed, query]);
  return <section className="utility-viewer"><div className="utility-toolbar"><button className="primary" disabled={busy} onClick={create}><FilePlus2/> New {mode.toUpperCase()}</button><button disabled={busy} onClick={open}><FolderOpen/> Open</button><button onClick={() => void paste()}><ClipboardPaste/> Paste</button><button disabled={mode === "text" || !view || view.binary || busy} onClick={pretty}><Braces/> Pretty print</button><button disabled={!dirty || busy} onClick={() => void save()}><Save/> Save</button><button disabled={!view || busy} onClick={() => void saveAs()}><Save/> {view && !completeWindow(view) ? "Export window" : "Save As"}</button><button disabled={!dirty || busy} onClick={() => { setDraft(null); setDecodeAngles(false); setMessage("Unsaved changes discarded."); }}><Undo2/> Revert</button><button className={wrapLines ? "active" : ""} aria-pressed={wrapLines} onClick={() => setWrapLines((current) => !current)}><WrapText/> Wrap lines</button>{mode === "xml" && <label><input type="checkbox" checked={decodeAngles} disabled={!view?.text} onChange={(event) => { setDecodeAngles(event.target.checked); if (draft !== null && event.target.checked) setDraft(decodeAngleEntities(draft)); }}/> Decode &amp;lt; and &amp;gt;</label>}<label className="utility-search"><Search/><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Find in current window…"/></label></div>{view ? <><header className="utility-file-heading"><span>{mode === "xml" ? <CodeXml/> : <FileJson/>}<b>{view.reference.name}</b><small>{view.reference.scratch ? "new document" : `${formatBytes(view.reference.size)} · editable ${view.binary ? "binary/hex" : "UTF-8 text"}`}</small></span><i>{dirty ? "UNSAVED" : view.reference.size > pageSize ? "WINDOWED" : "COMPLETE"}</i></header><textarea ref={editorRef} aria-label={`${mode.toUpperCase()} document editor`} className={`utility-code${wrapLines ? " wrap" : ""}`} spellCheck={false} wrap={wrapLines ? "soft" : "off"} value={displayed} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); void save(); } }}/>{!view.reference.scratch && <FilePager value={view} pageSize={pageSize} setPageSize={size => { setPageSize(size); void load(view.reference, 0, size); }} locked={dirty || busy} navigate={(offset) => void load(view.reference, offset)}/>} {query && <div className="utility-findings">{matchingLines} matching lines in this window</div>}</> : <div className="utility-empty"><FileText/><b>No {mode.toUpperCase()} document open</b><span>Choose New to type or paste content, or Open to edit a filesystem document in bounded windows.</span></div>}<footer className="utility-message">{busy ? "Working…" : message}{dirty ? " · Unsaved changes" : ""}</footer></section>;
}

function CompareViewer({ samples }: { samples?: [ToolSampleFile, ToolSampleFile] }) {
  const reader = useChunkReader(), [left, setLeft] = useState(() => sampleWindow(samples?.[0])), [right, setRight] = useState(() => sampleWindow(samples?.[1])), [leftDraft, setLeftDraft] = useState<string | null>(null), [rightDraft, setRightDraft] = useState<string | null>(null), [pageSize, setPageSize] = useState(DEFAULT_WINDOW), [offset, setOffset] = useState(0), [differencesOnly, setDifferencesOnly] = useState(false), [selected, setSelected] = useState<Set<number>>(new Set()), [editMode, setEditMode] = useState(false), [message, setMessage] = useState(samples ? "Example files loaded." : "Select two files of any type."), [busy, setBusy] = useState(false);
  const closeRef = useRef(reader.close), activeReferences = useRef<{ left?: FileReference; right?: FileReference }>({}); activeReferences.current = { left: left?.reference, right: right?.reference };
  useEffect(() => () => { closeRef.current(activeReferences.current.left); closeRef.current(activeReferences.current.right); }, []);
  const content = (view?: FileWindow, draft?: string | null) => draft ?? (view ? (view.binary ? hexLines(view.bytes, view.offset) : view.text) : "");
  const leftText = content(left, leftDraft), rightText = content(right, rightDraft), leftDirty = leftDraft !== null, rightDirty = rightDraft !== null, dirty = leftDirty || rightDirty;
  const sideDirty = (side: "left" | "right") => side === "left" ? leftDirty : rightDirty;
  const canReplaceSide = (side: "left" | "right") => !sideDirty(side) || window.confirm(`Discard unsaved changes in the ${side} editor?`);
  const createSide = (side: "left" | "right") => { if (!canReplaceSide(side)) return; const reference: FileReference = { id: `scratch-${newStudioId()}`, name: `untitled-${side}.txt`, size: 0, scratch: true }, view: FileWindow = { reference, offset: 0, bytes: new Uint8Array(), text: "", binary: false, eof: true }; if (side === "left") { reader.close(left?.reference); setLeft(view); setLeftDraft(""); } else { reader.close(right?.reference); setRight(view); setRightDraft(""); } setSelected(new Set()); setEditMode(true); setMessage(`New ${side} document. Type or paste content directly into the editor.`); };
  const open = async (side: "left" | "right") => {
    if (busy || !canReplaceSide(side)) return;
    setBusy(true);
    let reference: FileReference | null = null;
    try {
      reference = await reader.choose("compare");
      if (!reference) return;
      const view = await reader.read(reference, offset, pageSize, true);
      if (side === "left") { reader.close(left?.reference); setLeft(view); setLeftDraft(null); }
      else { reader.close(right?.reference); setRight(view); setRightDraft(null); }
      setSelected(new Set());
      setMessage("Comparison window loaded. Select differing rows to synchronize them.");
    } catch (error: any) {
      if (reference) reader.close(reference);
      setMessage(error.message || "Unable to open the comparison file.");
    } finally { setBusy(false); }
  };
  const navigate = async (nextOffset: number, length = pageSize) => {
    if (!left || !right || dirty || busy) return;
    setBusy(true);
    try {
      const [a, b] = await Promise.all([reader.read(left.reference, nextOffset, length, true), reader.read(right.reference, nextOffset, length, true)]);
      setLeft(a); setRight(b); setLeftDraft(null); setRightDraft(null); setSelected(new Set()); setOffset(nextOffset);
      setPageSize(length);
    } catch (error: any) { setMessage(error.message || "Unable to read the comparison window."); }
    finally { setBusy(false); }
  };
  const { allRows, previewLimited } = useMemo(() => {
    if (!left || !right || editMode) return { allRows: [], previewLimited: false };
    const leftLines = leftText.split("\n", MAX_COMPARE_ROWS + 1);
    const rightLines = rightText.split("\n", MAX_COMPARE_ROWS + 1);
    const allRows = alignLines(leftLines.slice(0, MAX_COMPARE_ROWS), rightLines.slice(0, MAX_COMPARE_ROWS));
    return { allRows, previewLimited: leftLines.length > MAX_COMPARE_ROWS || rightLines.length > MAX_COMPARE_ROWS };
  }, [left, right, leftText, rightText, editMode]);
  const rows = useMemo(() => allRows.map((row, index) => ({ ...row, index }))
    .filter(row => !differencesOnly || row.kind !== "same").slice(0, MAX_COMPARE_ROWS), [allRows, differencesOnly]);
  const changes = useMemo(() => allRows.filter(row => row.kind !== "same").length, [allRows]);
  const maxSize = Math.max(left?.reference.size || 0, right?.reference.size || 0), eof = offset + pageSize >= maxSize;
  const compatible = Boolean(left && right && left.binary === right.binary);
  const canSynchronize = compatible && !previewLimited;
  const selectable = useMemo(() => canSynchronize ? rows.filter(row => row.kind !== "same").map(row => row.index) : [], [rows, canSynchronize]);
  const copySelected = (direction: "left-to-right" | "right-to-left") => {
    if (!selected.size || !canSynchronize) return;
    const sourceLeft = direction === "left-to-right";
    const next = allRows.flatMap((row, index) => {
      const useSource = selected.has(index);
      const number = useSource ? (sourceLeft ? row.leftNumber : row.rightNumber) : (sourceLeft ? row.rightNumber : row.leftNumber);
      const value = useSource ? (sourceLeft ? row.left : row.right) : (sourceLeft ? row.right : row.left);
      return number === undefined ? [] : [value];
    }).join("\n");
    if (sourceLeft) setRightDraft(next); else setLeftDraft(next);
    setSelected(new Set()); setMessage(sourceLeft ? "Selected differences copied from left to right. Save the right file to persist." : "Selected differences copied from right to left. Save the left file to persist.");
  };
  const saveAsSide = async (side: "left" | "right") => {
    const view = side === "left" ? left : right, value = side === "left" ? leftText : rightText;
    if (!view) return;
    setBusy(true);
    try {
      const complete = completeWindow(view);
      const replacement = view.binary ? bytesFromHexLines(value) : value;
      const reference = await reader.saveAs(complete ? view.reference.name : windowExportName(view), replacement, "compare");
      if (!reference) { setMessage("Save As canceled."); return; }
      if (!complete) {
        reader.close(reference);
        setMessage(`Exported the current ${side} window as ${reference.name}.`);
        return;
      }
      const next = await reader.read(reference, 0, pageSize).catch(error => { reader.close(reference); throw error; });
      reader.close(view.reference);
      if (side === "left") { setLeft(next); setLeftDraft(null); } else { setRight(next); setRightDraft(null); }
      setSelected(new Set()); setMessage(window.minaDesktop ? `${side === "left" ? "Left" : "Right"} document saved as ${reference.name}.` : `Downloaded ${reference.name}.`);
    } catch (error: any) { setMessage(`Save As failed: ${error.message}`); } finally { setBusy(false); }
  };
  const saveSide = async (side: "left" | "right") => {
    const view = side === "left" ? left : right, draft = side === "left" ? leftDraft : rightDraft;
    if (!view || draft === null) return;
    if (view.reference.scratch) { await saveAsSide(side); return; }
    setBusy(true);
    try {
      const replacement = view.binary ? bytesFromHexLines(draft) : draft, reference = await reader.save(view.reference, view.offset, view.bytes.length, replacement), next = await reader.read(reference, offset, pageSize, true);
      if (side === "left") { setLeft(next); setLeftDraft(null); } else { setRight(next); setRightDraft(null); }
      setSelected(new Set()); setMessage(window.minaDesktop ? `${side === "left" ? "Left" : "Right"} file saved safely.` : `Edited ${side} file downloaded by the browser.`);
    } catch (error: any) { setMessage(`Save failed: ${error.message}`); } finally { setBusy(false); }
  };
  return <section className="utility-viewer compare-viewer">
    <div className="utility-toolbar compare-toolbar"><button className="primary" disabled={busy} onClick={() => createSide("left")}><FilePlus2/> New left</button><button disabled={busy} onClick={() => void open("left")}><FolderOpen/> Open left</button><button className="primary" disabled={busy} onClick={() => createSide("right")}><FilePlus2/> New right</button><button disabled={busy} onClick={() => void open("right")}><FolderOpen/> Open right</button><button disabled={!leftDirty || busy} onClick={() => void saveSide("left")}><Save/> Save left</button><button disabled={!left || busy} onClick={() => void saveAsSide("left")}><Save/> {left && !completeWindow(left) ? "Export left window" : "Left As"}</button><button disabled={!rightDirty || busy} onClick={() => void saveSide("right")}><Save/> Save right</button><button disabled={!right || busy} onClick={() => void saveAsSide("right")}><Save/> {right && !completeWindow(right) ? "Export right window" : "Right As"}</button><button className={editMode ? "active" : ""} disabled={!left && !right} onClick={() => setEditMode((value) => !value)}><Edit3/> {editMode ? "Show differences" : "Edit files"}</button><button disabled={!dirty || busy} onClick={() => { setLeftDraft(null); setRightDraft(null); setSelected(new Set()); setMessage("Unsaved comparison edits discarded."); }}><Undo2/> Revert edits</button><label><input type="checkbox" checked={differencesOnly} onChange={(event) => setDifferencesOnly(event.target.checked)}/> Differences only</label></div>
    <div className="compare-syncbar"><button disabled={editMode || !canSynchronize || !selected.size} onClick={() => copySelected("left-to-right")}><Copy/> Copy selected →</button><button disabled={editMode || !canSynchronize || !selected.size} onClick={() => copySelected("right-to-left")}><Copy/> ← Copy selected</button><button disabled={editMode || !compatible || !selectable.length} onClick={() => setSelected(new Set(selectable))}>Select all differences</button><button disabled={!selected.size} onClick={() => setSelected(new Set())}>Clear selection</button><span className={changes ? "compare-changed" : "compare-equal"}>{editMode ? "Editing files" : left && right ? `${changes} differing rows · ${selected.size} selected` : "Waiting for two files"}</span></div>
    <div className="compare-headings"><span><b>{left?.reference.name || "Left document"}</b><small>{left ? `${left.reference.scratch ? "new document" : formatBytes(left.reference.size)}${leftDirty ? " · UNSAVED" : ""}` : "Create new or open a file"}</small></span><span><b>{right?.reference.name || "Right document"}</b><small>{right ? `${right.reference.scratch ? "new document" : formatBytes(right.reference.size)}${rightDirty ? " · UNSAVED" : ""}` : "Create new or open a file"}</small></span></div>
    {editMode ? <div className="compare-editors"><textarea aria-label="Edit left document" placeholder="Choose New left, open a file, or paste content here…" disabled={!left} spellCheck={false} value={leftText} onChange={(event) => { setLeftDraft(event.target.value); setSelected(new Set()); }} onKeyDown={(event) => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); void saveSide("left"); } }}/><textarea aria-label="Edit right document" placeholder="Choose New right, open a file, or paste content here…" disabled={!right} spellCheck={false} value={rightText} onChange={(event) => { setRightDraft(event.target.value); setSelected(new Set()); }} onKeyDown={(event) => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); void saveSide("right"); } }}/></div> : left && right ? <div className="compare-grid" role="table">{rows.map((row) => <React.Fragment key={`${row.leftNumber || "x"}-${row.rightNumber || "x"}-${row.index}`}><label className={`diff-select ${row.kind}`}><input type="checkbox" aria-label={`Select difference row ${row.index + 1}`} disabled={row.kind === "same" || !canSynchronize} checked={selected.has(row.index)} onChange={(event) => setSelected((current) => { const next = new Set(current); if (event.target.checked) next.add(row.index); else next.delete(row.index); return next; })}/></label><div className={`${row.kind} line-number`}>{row.leftNumber || ""}</div><pre className={row.kind}>{row.left || " "}</pre><div className={`${row.kind} line-number`}>{row.rightNumber || ""}</div><pre className={row.kind}>{row.right || " "}</pre></React.Fragment>)}</div> : <div className="utility-empty"><Columns3/><b>Side-by-side file comparison</b><span>Create blank left and right documents to type or paste content, or open filesystem files. Then edit, compare, synchronize, and save.</span></div>}
    {!(left?.reference.scratch && right?.reference.scratch) && <div className="utility-pager"><button disabled={dirty || busy || !left || !right || !offset} onClick={() => void navigate(Math.max(0, offset - pageSize))}><ArrowLeft/> Previous</button><span>{left && right ? `${formatBytes(offset)} window${dirty ? " · save or revert before navigating" : ""}` : "No comparison loaded"}</span><select aria-label="Comparison window size" disabled={dirty || busy} value={pageSize} onChange={(event) => { const size = Number(event.target.value); if (left && right) void navigate(0, size); else setPageSize(size); }}><option value={262144}>256 KB window</option><option value={1048576}>1 MB window</option><option value={4194304}>4 MB window</option></select><button disabled={dirty || busy || !left || !right || eof} onClick={() => void navigate(offset + pageSize)}>Next <ArrowRight/></button></div>}
    <footer className="utility-message">{busy ? "Working…" : message}{previewLimited ? " Preview limited to the first 10,000 lines per side. Select a smaller window to copy rows." : !compatible && left && right ? " Copying rows is disabled when one side is binary and the other is text." : ""}</footer>
  </section>;
}

export default function FileUtilities({ initialMode, onClose, sample, comparison, search }: {
  initialMode: UtilityMode;
  onClose: () => void;
  sample?: ToolSampleFile;
  comparison?: [ToolSampleFile, ToolSampleFile];
  search?: string;
}) {
  const [mode, setMode] = useState<UtilityMode>(initialMode);
  useEffect(() => setMode(initialMode), [initialMode]);
  return <ModalLayer><div className="utility-workbench" role="dialog" aria-modal="true" aria-label="Data and File Utilities"
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><span><Columns3/><span><b>Data &amp; File Utilities</b><small>Bounded-memory viewers, editors, and side-by-side synchronization</small></span></span><button type="button" aria-label="Close utility workspace" title="Close utility workspace" onClick={onClose}><X/></button></header>
    <nav><button type="button" className={mode === "xml" ? "active" : ""} onClick={() => setMode("xml")}><CodeXml/> XML Editor</button><button type="button" className={mode === "json" ? "active" : ""} onClick={() => setMode("json")}><FileJson/> JSON Editor</button><button type="button" className={mode === "compare" ? "active" : ""} onClick={() => setMode("compare")}><Columns3/> Compare Files</button><button type="button" className={mode === "text" ? "active" : ""} onClick={() => setMode("text")}><FileText/> Large File Viewer</button></nav>
    <main>
      <div className="utility-panel" hidden={mode !== "xml"}><Viewer mode="xml" sample={initialMode === "xml" ? sample : undefined}/></div>
      <div className="utility-panel" hidden={mode !== "json"}><Viewer mode="json" sample={initialMode === "json" ? sample : undefined}/></div>
      <div className="utility-panel" hidden={mode !== "compare"}><CompareViewer samples={comparison}/></div>
      <div className="utility-panel" hidden={mode !== "text"}><Viewer mode="text" sample={initialMode === "text" ? sample : undefined} search={search}/></div>
    </main>
    <footer><CheckCircle2/> File content is edited and saved in bounded windows; large files are never transferred to the UI as one unbounded payload.</footer>
  </div></ModalLayer>;
}
