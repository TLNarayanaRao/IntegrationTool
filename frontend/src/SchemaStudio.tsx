import {schemaObjectName} from "./studioObjectName";
import ModalLayer from "./ModalLayer";
import {lazy,Suspense,useEffect,useMemo,useRef,useState}from'react';
import EditorNavigation from "./EditorNavigation";
import type { NavigationActions } from "./studioNavigation";
import{CodeXml,FileJson,X}from'lucide-react';
import {isAvroSchemaAsset, opensInDesigner} from './schemaAssets';
import {parseSchemaDocumentXml, schemaDocumentPreview} from './schemaDocumentPreview';
import SchemaPreviewCode from './SchemaPreviewCode';

export type SchemaDoc={id:string;name:string;content:string;source_path?:string;sample?:boolean;package_path?:string;library_origin?:import("./IntegrationLibraries").LibraryOrigin|null};
export type SchemaStudioProps = {schema?:SchemaDoc;assets?:SchemaDoc[];onClose:()=>void;onSave:(s:SchemaDoc, signal?:AbortSignal)=>void|Promise<void>;validateName?:(name:string)=>string;navigation?:NavigationActions};
const XsdStudio = lazy(() => import("./xsd-studio/XsdStudio"));

/** Schemas open in the designer. Samples, Avro and other documents open as text. */
export default function SchemaStudio(props: SchemaStudioProps) {
  const schema = props.schema;
  return schema && !opensInDesigner(schema)
    ? <DocumentSchemaStudio {...props} schema={schema}/>
    : <Suspense fallback={<ModalLayer className="schema-backdrop" onEscape={props.onClose}><p role="status">Opening the schema…</p></ModalLayer>}><XsdStudio {...props}/></Suspense>;
}

function DocumentSchemaStudio({schema, onClose, onSave, validateName, navigation}: SchemaStudioProps & {schema: SchemaDoc}) {
  const [name, setName] = useState(schema.name), [source, setSource] = useState(schema.content), [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [showPreview, setShowPreview] = useState(true);
  const [wrapLines, setWrapLines] = useState(true);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const dirty = name !== schema.name || source !== schema.content;
  const close = () => {
    if (!saving && dirty && !window.confirm("Close this file and discard your changes?")) return;
    request.current?.abort();
    onClose();
  };
  const avro = isAvroSchemaAsset(schema);
  const xml = !avro && (schema.content.trimStart().startsWith('<') || /\.xml$/i.test(schema.source_path || schema.name));
  const format = avro ? "Avro schema" : xml ? "XML document" : "JSON document or schema";
  const preview = useMemo(() => showPreview ? schemaDocumentPreview(source, xml) : undefined, [showPreview, source, xml]);
  const save = async () => {
    const candidate = schemaObjectName(name, schema.name);
    const conflict = candidate && validateName?.(candidate);
    if (!candidate || conflict) { setError(conflict || "Enter a schema name."); return; }
    if (xml) {
      try { parseSchemaDocumentXml(source); } catch {
        setError("Enter well-formed XML without DTDs or entities."); return;
      }
    } else {
      try { JSON.parse(source); } catch { setError("Enter valid JSON before saving the schema."); return; }
    }
    const controller = new AbortController();
    request.current = controller;
    setSaving(true);
    setError("");
    try { await onSave({...schema, name: candidate, content: source}, controller.signal); }
    catch (error) { if (!controller.signal.aborted) setError(error instanceof Error ? error.message : String(error)); }
    finally { if (!controller.signal.aborted) setSaving(false); }
  };
  return <ModalLayer className="schema-backdrop"><div className="schema-studio schema-document-studio" role="dialog" aria-modal="true" aria-label={format}>
    <header><div>{xml ? <CodeXml/> : <FileJson/>}<b>{format}</b></div><label>Schema file<input disabled={saving} value={name} onChange={event => setName(event.target.value)}/></label>
      {navigation && !saving && <EditorNavigation actions={navigation} isDirty={() => dirty}/>}
      <button type="button" aria-label="Close schema" onClick={close}><X/></button></header>
    <nav aria-label="Document view">
      <button type="button" className={showPreview ? 'active' : ''} aria-pressed={showPreview} onClick={() => setShowPreview(true)}>Preview</button>
      <button type="button" className={!showPreview ? 'active' : ''} aria-pressed={!showPreview} onClick={() => setShowPreview(false)}>Source</button>
      <label><input type="checkbox" checked={wrapLines} onChange={event => setWrapLines(event.target.checked)}/> Wrap lines</label>
    </nav>
    <main>
      <section className="schema-document-content">
        {preview?.notice && <p role="status">{preview.notice}</p>}
        {preview && !preview.notice ? (
          <SchemaPreviewCode text={preview.text} xml={xml} label={`${format} preview`} wrap={wrapLines}/>
        ) : preview ? (
          <textarea key="preview" aria-label={`${format} preview`} readOnly spellCheck={false} wrap={wrapLines ? 'soft' : 'off'} value={preview.text}/>
        ) : (
          <textarea key="source" aria-label={`${format} source`} readOnly={saving} spellCheck={false} wrap={wrapLines ? 'soft' : 'off'} value={source}
            onChange={event => { setSource(event.target.value); setError(''); }}/>
        )}
      </section>
    </main>
    <footer><span role="status">{saving ? "Refreshing activity schemas…" : error}</span><button type="button" onClick={close}>Cancel</button><button type="button" className="primary" disabled={saving} onClick={save}>Save schema</button></footer>
  </div></ModalLayer>;
}
