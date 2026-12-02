import XsdStructurePicker from "./XsdStructurePicker";
import {schemaObjectName} from "./studioObjectName";
import ModalLayer from "./ModalLayer";
import React,{useEffect,useMemo,useRef,useState}from'react';
import EditorNavigation from "./EditorNavigation";
import type { NavigationActions } from "./studioNavigation";
import{CheckCircle2,CodeXml,FileJson,Plus,Sparkles,Trash2,X}from'lucide-react';
import DataNodeIcon from './DataNodeIcon';
import {isAvroSchemaAsset, isXsdSchema} from './schemaAssets';
import {parseSchemaDocumentXml, schemaDocumentPreview} from './schemaDocumentPreview';
import SchemaPreviewCode from './SchemaPreviewCode';
const Braces=DataNodeIcon;

export type SchemaDoc={id:string;name:string;content:string;source_path?:string;sample?:boolean;package_path?:string;library_origin?:import("./IntegrationLibraries").LibraryOrigin|null};
type Field={id:string;name:string;type:string;min:string;max:string};
const header=`<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">`;
const footer=`</xs:schema>`;
const escapeXml=(v:string)=>v.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[c]!));
const infer=(value:any)=>{if(value===null)return'xs:string';if(typeof value==='boolean')return'xs:boolean';if(typeof value==='number')return Number.isInteger(value)?'xs:integer':'xs:decimal';const text=String(value).trim();if(/^(true|false)$/i.test(text))return'xs:boolean';if(/^[+-]?\d+$/.test(text))return'xs:integer';if(/^[+-]?(?:\d+\.\d*|\d*\.\d+)$/.test(text))return'xs:decimal';if(/^[+-]?(?:\d+(?:\.\d+)?)[eE][+-]?\d+$/.test(text))return'xs:double';if(/^\d{4}-\d{2}-\d{2}$/.test(text)&&!Number.isNaN(Date.parse(`${text}T00:00:00Z`)))return'xs:date';if(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/.test(text))return'xs:dateTime';if(/^\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/.test(text))return'xs:time';if(/^[a-z][a-z0-9+.-]*:\/\/\S+$/i.test(text))return'xs:anyURI';return'xs:string'};
function fieldsToXsd(root:string,fields:Field[]){return`${header}\n  <xs:element name="${escapeXml(root||'root')}">\n    <xs:complexType>\n      <xs:sequence>\n${fields.map(f=>`        <xs:element name="${escapeXml(f.name||'field')}" type="${f.type}" minOccurs="${f.min}" maxOccurs="${f.max}"/>`).join('\n')}\n      </xs:sequence>\n    </xs:complexType>\n  </xs:element>\n${footer}`}
function jsonElement(name:string,value:any,depth=2):string{const p='  '.repeat(depth);if(Array.isArray(value)){const item=value[0]??'';return`${p}<xs:element name="${escapeXml(name)}" minOccurs="0" maxOccurs="unbounded">\n${jsonBody(item,depth+1)}\n${p}</xs:element>`}if(value&&typeof value==='object')return`${p}<xs:element name="${escapeXml(name)}">\n${jsonBody(value,depth+1)}\n${p}</xs:element>`;return`${p}<xs:element name="${escapeXml(name)}" type="${infer(value)}" minOccurs="0"/>`}
function jsonBody(value:any,depth:number):string{const p='  '.repeat(depth);if(value&&typeof value==='object'&&!Array.isArray(value))return`${p}<xs:complexType>\n${p}  <xs:sequence>\n${Object.entries(value).map(([k,v])=>jsonElement(k,v,depth+2)).join('\n')}\n${p}  </xs:sequence>\n${p}</xs:complexType>`;return`${p}<xs:simpleType><xs:restriction base="${infer(value)}"/></xs:simpleType>`}
export function jsonToXsd(text:string){const data=JSON.parse(text),root=Array.isArray(data)?'root':Object.keys(data).length===1?Object.keys(data)[0]:'root',value=root==='root'?data:data[root];return`${header}\n${jsonElement(root,value,1)}\n${footer}`}
const commonType=(values:string[])=>{const types=[...new Set(values.map(infer))];if(types.length===1)return types[0];if(types.every(type=>type==='xs:integer'||type==='xs:decimal'))return'xs:decimal';if(types.every(type=>['xs:integer','xs:decimal','xs:double'].includes(type)))return'xs:double';return'xs:string'};
const sourceAttributes=(nodes:Element[])=>{const names:string[]=[];for(const node of nodes)for(const attribute of [...node.attributes])if(attribute.namespaceURI!=='http://www.w3.org/2000/xmlns/'&&!names.includes(attribute.localName))names.push(attribute.localName);return names.map(name=>{const present=nodes.filter(node=>[...node.attributes].some(attribute=>attribute.localName===name));const values=present.map(node=>[...node.attributes].find(attribute=>attribute.localName===name)?.value||'');return{name,type:commonType(values),required:present.length===nodes.length}})};
const attributeXsd=(attributes:ReturnType<typeof sourceAttributes>,depth:number)=>attributes.map(attribute=>`${'  '.repeat(depth)}<xs:attribute name="${escapeXml(attribute.name)}" type="${attribute.type}" use="${attribute.required?'required':'optional'}"/>`).join('\n');
function xmlNodes(nodes:Element[],depth=2,occurrence?:{min:number;many:boolean}):string{const p='  '.repeat(depth),name=nodes[0].localName||nodes[0].tagName,occurs=occurrence?` minOccurs="${occurrence.min}"${occurrence.many?' maxOccurs="unbounded"':''}`:'',attributes=sourceAttributes(nodes),childParents=nodes.map(node=>[...node.children]),children=childParents.flat(),hasText=nodes.some(node=>[...node.childNodes].some(child=>child.nodeType===Node.TEXT_NODE&&Boolean(child.textContent?.trim())));if(!children.length){const type=commonType(nodes.map(node=>node.textContent?.trim()||''));if(!attributes.length)return`${p}<xs:element name="${escapeXml(name)}" type="${type}"${occurs}/>`;return`${p}<xs:element name="${escapeXml(name)}"${occurs}>\n${p}  <xs:complexType>\n${p}    <xs:simpleContent>\n${p}      <xs:extension base="${type}">\n${attributeXsd(attributes,depth+4)}\n${p}      </xs:extension>\n${p}    </xs:simpleContent>\n${p}  </xs:complexType>\n${p}</xs:element>`}const childNames:string[]=[];for(const child of children){const childName=child.localName||child.tagName;if(!childNames.includes(childName))childNames.push(childName)}const childXsd=childNames.map(childName=>{const grouped=children.filter(child=>(child.localName||child.tagName)===childName),counts=childParents.map(parent=>parent.filter(child=>(child.localName||child.tagName)===childName).length);return xmlNodes(grouped,depth+3,{min:counts.every(count=>count>0)?1:0,many:Math.max(...counts)>1})}).join('\n'),attributeLines=attributeXsd(attributes,depth+2);return`${p}<xs:element name="${escapeXml(name)}"${occurs}>\n${p}  <xs:complexType${hasText?' mixed="true"':''}>\n${p}    <xs:sequence>\n${childXsd}\n${p}    </xs:sequence>${attributeLines?`\n${attributeLines}`:''}\n${p}  </xs:complexType>\n${p}</xs:element>`}
export function xmlToXsd(text:string){const doc=new DOMParser().parseFromString(text,'application/xml');if(doc.querySelector('parsererror')||!doc.documentElement)throw new Error('The XML sample is not well formed.');return`${header}\n${xmlNodes([doc.documentElement],1)}\n${footer}`}
export function validateXsd(content:string){const doc=new DOMParser().parseFromString(content,'application/xml');if(doc.querySelector('parsererror'))return'XSD is not well-formed XML.';const root=doc.documentElement;if(!/schema$/i.test(root.localName))return'Root element must be xs:schema.';if(root.namespaceURI!=='http://www.w3.org/2001/XMLSchema')return'XML Schema namespace is missing or incorrect.';if(!root.querySelector('element'))return'Add at least one xs:element declaration.';return''}

const suggestions=['<xs:element name="" type="xs:string"/>','<xs:complexType>','<xs:sequence>','<xs:choice>','<xs:attribute name="" type="xs:string"/>','minOccurs="0"','maxOccurs="unbounded"','type="xs:boolean"','type="xs:dateTime"'];
type SchemaStudioProps = {schema?:SchemaDoc;initialTab?:'overview'|'design'|'source'|'xml'|'json';onClose:()=>void;onSave:(s:SchemaDoc, signal?:AbortSignal)=>void|Promise<void>;validateName?:(name:string)=>string;navigation?:NavigationActions};

export default function SchemaStudio(props: SchemaStudioProps) {
  const schema = props.schema;
  return schema && (schema.sample || !isXsdSchema(schema.content) && !/\.xsd$/i.test(schema.name))
    ? <DocumentSchemaStudio {...props} schema={schema}/>
    : <XsdSchemaStudio {...props}/>;
}

function DocumentSchemaStudio({schema, onClose, onSave, validateName, navigation}: SchemaStudioProps & {schema: SchemaDoc}) {
  const [name, setName] = useState(schema.name), [source, setSource] = useState(schema.content), [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [showPreview, setShowPreview] = useState(true);
  const [wrapLines, setWrapLines] = useState(true);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const close = () => { request.current?.abort(); onClose(); };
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
      {navigation && !saving && <EditorNavigation actions={navigation} isDirty={() => name !== schema.name || source !== schema.content}/>}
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

function XsdSchemaStudio({schema,initialTab='design',onClose,onSave,validateName,navigation}: SchemaStudioProps){const[tab,setTab]=useState(initialTab),[name,setName]=useState(schema?.name||'NewSchema.xsd'),[root,setRoot]=useState('root'),[fields,setFields]=useState<Field[]>([{id:'1',name:'id',type:'xs:string',min:'1',max:'1'}]),[source,setSource]=useState(schema?.content||fieldsToXsd('root',[{id:'1',name:'id',type:'xs:string',min:'1',max:'1'}])),[sample,setSample]=useState(''),[message,setMessage]=useState('');const filtered=useMemo(()=>suggestions.filter(x=>x.toLowerCase().includes((source.match(/[\w:"=-]+$/)?.[0]||'').toLowerCase())).slice(0,6),[source]);
 const originalDraft=useRef({name,root,fields,source,sample});
 const activate=(next:typeof tab)=>{if(tab==='design')setSource(fieldsToXsd(root,fields));setTab(next);setMessage('')},generate=(kind:'xml'|'json')=>{try{const x=kind==='xml'?xmlToXsd(sample):jsonToXsd(sample);setSource(x);setTab('source');setMessage('Schema generated successfully. Review and save it.')}catch(e:any){setMessage(e.message)}},validate=()=>{const error=validateXsd(tab==='design'?fieldsToXsd(root,fields):source);setMessage(error||'Schema is well formed and contains an XSD element declaration.')},save=()=>{const content=tab==='design'?fieldsToXsd(root,fields):source,candidate=schemaObjectName(name,schema?.name),error=validateName?.(candidate)||validateXsd(content);if(!candidate||error){setMessage(error||'Enter a schema name.');return}onSave({id:schema?.id||`schema-${Date.now()}`,name:candidate,content})};
 return <ModalLayer className="schema-backdrop"><div className="schema-studio"><header><div><CodeXml/><b>XSD Schema Studio</b><small>{schema?'Edit existing schema':'Create a reusable XML schema'}</small></div><label>Schema file<input value={name} onChange={e=>setName(e.target.value)}/></label>{navigation && <EditorNavigation actions={navigation} isDirty={() => JSON.stringify({name,root,fields,source,sample}) !== JSON.stringify(originalDraft.current)}/>}<button title="Close" onClick={onClose}><X/></button></header><nav>{([['overview','Schema Structure'],['design','Visual Designer'],['source','XSD Source'],['xml','From XML Sample'],['json','From JSON Sample']]as const).map(([id,label])=><button className={tab===id?'active':''} onClick={()=>activate(id)} key={id}>{id==='design'?<Braces/>:id==='source'?<CodeXml/>:id==='xml'?<Sparkles/>:<FileJson/>}{label}</button>)}</nav><main>
 {tab==='overview'&&<section className="schema-source"><b>{name}</b><XsdStructurePicker label="Default structure" text={source} onChange={setSource}/><p>Select the entry structure for this schema. Each activity can choose its own structure. Use XSD Source when you want to edit the document.</p></section>}
 {tab==='design'&&<div className="schema-design"><aside><b>Schema outline</b><div><CodeXml/> xs:schema</div><div className="schema-indent"><Braces/> {root||'root'}</div>{fields.map(f=><div className="schema-indent2" key={f.id}>◇ {f.name||'field'}</div>)}</aside><section><div className="schema-section-title"><div><b>Visual element designer</b><small>Define the root and child sequence without writing XSD.</small></div><button onClick={()=>setFields(x=>[...x,{id:String(Date.now()),name:'field',type:'xs:string',min:'0',max:'1'}])}><Plus/> Add element</button></div><label>Root element name<input value={root} onChange={e=>setRoot(e.target.value)}/></label><div className="schema-grid heading"><b>Element name</b><b>Data type</b><b>Min</b><b>Max</b><span/></div>{fields.map((f,i)=><div className="schema-grid" key={f.id}><input value={f.name} onChange={e=>setFields(x=>x.map((v,j)=>j===i?{...v,name:e.target.value}:v))}/><select value={f.type} onChange={e=>setFields(x=>x.map((v,j)=>j===i?{...v,type:e.target.value}:v))}>{['xs:string','xs:boolean','xs:integer','xs:decimal','xs:date','xs:dateTime','xs:anyURI'].map(t=><option key={t}>{t}</option>)}</select><input value={f.min} onChange={e=>setFields(x=>x.map((v,j)=>j===i?{...v,min:e.target.value}:v))}/><input value={f.max} onChange={e=>setFields(x=>x.map((v,j)=>j===i?{...v,max:e.target.value}:v))}/><button onClick={()=>setFields(x=>x.filter((_,j)=>j!==i))}><Trash2/></button></div>)}</section></div>}
 {tab==='source'&&<div className="schema-source"><div className="editor-title"><b>Interactive XSD source editor</b><small>Suggestions update as you type. Click one to insert it.</small></div><div className="code-shell"><div className="line-rail">{source.split('\n').map((_,i)=><span key={i}>{i+1}</span>)}</div><textarea spellCheck={false} value={source} onChange={e=>setSource(e.target.value)}/></div><div className="schema-suggestions"><b>Dynamic suggestions</b>{filtered.map(s=><button key={s} onClick={()=>setSource(x=>`${x}${x.endsWith('\n')?'':'\n'}  ${s}`)}><code>{s}</code></button>)}</div></div>}
 {tab==='xml'&&<Sample title="Generate XSD from sample XML" placeholder={'<customer>\n  <id>1001</id>\n  <active>true</active>\n</customer>'} value={sample} setValue={setSample} onGenerate={()=>generate('xml')}/>} 
 {tab==='json'&&<Sample title="Generate XSD from sample JSON" placeholder={'{\n  "customer": {\n    "id": 1001,\n    "active": true\n  }\n}'} value={sample} setValue={setSample} onGenerate={()=>generate('json')}/>} 
 </main><footer><span role="status" className={message&&/well formed|successfully/.test(message)?'ok':'notice'}>{message&&<><CheckCircle2/>{message}</>}</span><button onClick={validate}>Validate</button><button onClick={onClose}>Cancel</button><button className="primary" onClick={save}>Save schema</button></footer></div></ModalLayer>}
function Sample({title,placeholder,value,setValue,onGenerate}:{title:string;placeholder:string;value:string;setValue:(v:string)=>void;onGenerate:()=>void}){return <div className="schema-sample"><div><b>{title}</b><p>Paste a representative payload. The generator infers elements, complex types, arrays, occurrence rules, and primitive XSD data types.</p><ul><li>Use a complete, well-formed sample.</li><li>Review inferred optionality and numeric types.</li><li>The generated XSD opens in the source editor.</li></ul></div><section><textarea value={value} onChange={e=>setValue(e.target.value)} placeholder={placeholder} spellCheck={false}/><button onClick={onGenerate}><Sparkles/> Generate XSD</button></section></div>}
