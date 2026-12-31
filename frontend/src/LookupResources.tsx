import { errorText } from "./apiError";
import {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState} from "react";
import ModalLayer from "./ModalLayer";
import {Entries} from "./LookupTableEditor";
import {lookupUsages, renameLookupReferences} from "./lookupReferences";
import {askToDelete} from "./deletePrompt";
import "./lookup-resources.css";

type EntriesMap = Record<string,unknown>;
export type Resources = Record<string,Record<string,EntriesMap>>;
export const LookupContext = createContext<Record<string,EntriesMap>>({});
export const useLookups = () => useContext(LookupContext);
export function resolvedTables(project:Resources|undefined, profile:string, local?:Record<string,EntriesMap>) {
  return {...Object.fromEntries(Object.entries(project || {}).map(([name,layers])=>[name,{...layers["*"],...layers[profile]}])),...local};
}

export default function LookupResources({project,initialTable,save,close:onClose}:any) {
  const [ready,setReady]=useState(false);
  useEffect(()=>{
    const controller = new AbortController();
    fetch("/api/lookups/status",{signal:controller.signal,cache:"no-store"})
      .then(response=>response.json()).then(status=>setReady(status.projectTables===true)).catch(()=>{});
    return ()=>controller.abort();
  },[]);
  const [original]=useState<Resources>(project.lookup_tables || {});
  const [tables,setTables]=useState<Resources>(original);
  const [functions,setFunctions]=useState<any[]>(project.custom_functions || []);
  const [tasks,setTasks]=useState<any[]>(project.tasks);
  const [layer,setLayer]=useState("*"), [draft,setDraft]=useState(""), [selected,setSelected]=useState<string>(initialTable || "");
  const [naming,setNaming]=useState<{action:"rename"|"duplicate";name:string}|null>(null),[replaceKeys,setReplaceKeys]=useState(false);
  const typed=useRef(""), pending=useCallback((key:string)=>{typed.current=key},[]);
  const [message,notify]=useState(""),[busy,setBusy]=useState(false);
  const local=useMemo(()=>tasks.flatMap((t,ti)=>t.library_origin?[]:t.activities.flatMap((a:any,ai:number)=>
    Object.keys(a.config?.lookupTables || {}).map(name=>({ti,ai,name,label:t.name+" / "+a.name+" / "+name,entries:a.config.lookupTables[name]})))),[tasks]);
  const names=Object.keys(tables).sort();
  const active=names.includes(selected)?selected:names[0];
  const entries=active?tables[active][layer] || {}:{};
  const replace=(next:EntriesMap)=>{setTables({...tables,[active]:{...tables[active],[layer]:next}});notify("")};
  const own=(value:object,key:string)=>Object.prototype.hasOwnProperty.call(value,key);
  const usages=useMemo(()=>active?lookupUsages({tasks,custom_functions:functions},active):[],[tasks,functions,active]);
  const usedBy=usages.slice(0,5).map(row=>`${row.name} (${row.detail})`).join(", ")+(usages.length>5?` and ${usages.length-5} more`:"");
  const close=()=>{
    if((tables!==original||tasks!==project.tasks||typed.current)&&!window.confirm("Discard your changes to the lookup tables?"))return;
    onClose();
  };
  const invalidName=(name:string)=>!/^[a-z_][a-z0-9_.-]{0,119}$/i.test(name)
    ? "Use 1–120 letters, digits, dots, underscores or hyphens. Start with a letter or underscore."
    : own(tables,name) ? "That table already exists." : "";
  const applyName=()=>{
    if(!naming||!active)return;
    const name=naming.name.trim(),problem=invalidName(name);
    if(problem){notify(problem);return}
    if(naming.action==="duplicate"){
      setTables({...tables,[name]:structuredClone(tables[active])});
      notify("Created "+name+" as a copy of "+active+". Save to apply.");
    }else{
      const library=usages.find(row=>row.library);
      if(library){notify("The library Subtask "+library.detail+" uses "+active+" and cannot be changed, so the table keeps its name.");return}
      const next=renameLookupReferences({tasks,custom_functions:functions},active,name);
      setTables(Object.fromEntries(Object.entries(tables).map(([key,value])=>[key===active?name:key,value])));
      if(next.tasks.some((task,index)=>task!==tasks[index]))setTasks(next.tasks);
      setFunctions(next.custom_functions);
      notify("Renamed "+active+" to "+name+(usages.length?" and updated "+usages.length+" place"+(usages.length===1?"":"s")+" that use it":"")+". Save to apply.");
    }
    setSelected(name);setNaming(null);
  };
  const add=(name:string,rows:EntriesMap={})=>{
    const problem=invalidName(name);
    if(problem){notify(problem);return false}
    setTables({...tables,[name]:{"*":rows}});setSelected(name);setLayer("*");setDraft("");notify("");return true;
  };
  async function transfer(file?:File,fmt="json"){
    const data=new FormData();
    data.append("file",file || new File([JSON.stringify(entries)],"table.json"));
    setBusy(true);notify("");
    try{
      const response=await fetch("/api/lookups/"+(file?"import":"export?fmt="+fmt),{method:"POST",body:data});
      if(!response.ok)throw Error(errorText(await response.json().catch(()=>null),"Lookup transfer failed"));
      if(!file){
        const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");
        link.href=url;link.download=active+"." +fmt;link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);return;
      }
      const next=await response.json();
      const duplicates=Object.keys(next).filter(k=>own(entries,k));
      if(duplicates.length&&!replaceKeys)throw Error("Key "+duplicates[0]+(duplicates.length>1?" and "+(duplicates.length-1)+" more":"")+" already exist"+(duplicates.length>1?"":"s")+". No entries imported. Choose Replace existing keys to update them.");
      if(Object.keys({...entries,...next}).length>5000)throw Error("A layer supports 5,000 entries.");
      replace({...entries,...next});notify("Imported "+Object.keys(next).length+" entries"+(duplicates.length?", "+duplicates.length+" of them replaced":"")+". Save to apply.");
    }catch(e){notify((e as Error).message)}finally{setBusy(false)}
  }
  return <ModalLayer onEscape={close}><section className="lookup-resources" role="dialog" aria-modal="true" aria-label="Lookup tables">
    <header><strong>Resources / Lookup tables</strong><button type="button" onClick={close} aria-label="Close">×</button></header>
    <main>{!ready && <p role="alert">Waiting for lookup support. If this message remains, restart the Studio backend and reopen this window before editing.</p>}<fieldset disabled={busy || !ready}>
      <div className="lookup-controls">
        <label>New table name<input placeholder="Countries" value={draft} onChange={e=>setDraft(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"){e.preventDefault();add(draft.trim())}}}/></label>
        <button type="button" onClick={()=>add(draft.trim())}>Create table</button>
      </div>
      {active && <>
        <div className="lookup-controls">
          <label>Lookup table<select value={active} onChange={e=>{setSelected(e.target.value);setNaming(null);notify("")}}>{names.map(n=><option key={n}>{n}</option>)}</select></label>
          <label>Environment<select value={layer} onChange={e=>{setLayer(e.target.value);notify("")}}>
            <option value="*">All environments</option>
            {Object.keys(project.properties).map(n=><option key={n} value={n}>{n} overrides</option>)}
          </select></label>
          <button type="button" onClick={()=>{setNaming({action:"rename",name:active});notify("")}}>Rename</button>
          <button type="button" onClick={()=>{setNaming({action:"duplicate",name:active+"_copy"});notify("")}}>Duplicate</button>
          <button type="button" onClick={async ()=>{
            if(!await askToDelete({title:"Delete the lookup table “"+active+"”?",message:"Its entries for every environment are deleted when you save.",
              references:usages,consequence:"Those lookups will fail without it."}))return;
            const next={...tables};delete next[active];setTables(next);setNaming(null);notify("");
          }}>Delete table</button>
        </div>
        {naming && <div className="lookup-controls">
          <label>{naming.action==="rename"?"New name for "+active:"Name of the copy"}<input autoFocus value={naming.name} onChange={e=>setNaming({...naming,name:e.target.value})}
            onKeyDown={e=>{if(e.key==="Enter"){e.preventDefault();applyName()}}}/></label>
          <button type="button" onClick={applyName}>{naming.action==="rename"?"Rename and update references":"Create copy"}</button>
          <button type="button" onClick={()=>{setNaming(null);notify("")}}>Cancel</button>
        </div>}
        <p>{usages.length?"Used by "+usedBy+".":"Not used by any expression yet."}</p>
        <p>Keys are case-sensitive. Environment entries override matching common keys. Remove an override to inherit the common value.</p>
        <div className="lookup-controls">
          <label>Import into this layer<input type="file" accept=".csv,.xlsx,.json" onChange={e=>{const file=e.target.files?.[0];e.target.value="";if(file)void transfer(file)}}/></label>
          <label className="lookup-check"><input type="checkbox" checked={replaceKeys} onChange={e=>setReplaceKeys(e.target.checked)}/>Replace existing keys</label>
          {["csv","xlsx","json"].map(fmt=><button type="button" key={fmt} onClick={()=>void transfer(undefined,fmt)}>Export {fmt.toUpperCase()}</button>)}
        </div>
        <p>Use a JSON object or Key and Value columns in CSV or the first Excel worksheet. Imported rows are added; an existing key is only changed when Replace existing keys is selected.</p>
        <Entries key={active+":"+layer} name={active} table={entries} inherited={layer==="*"?undefined:tables[active]["*"]} save={replace} onPending={pending}/>
      </>}
      {!!local.length && <section><h3>Existing activity tables</h3>
        <p>Local values take precedence. Move a table to make it available throughout the project. Existing expressions keep their names.</p>
        {local.map(({name,label,ti,ai,entries},i)=><details key={label+i}><summary>{label}</summary>
          <button type="button" onClick={()=>{
            if(Object.prototype.hasOwnProperty.call(tables,name)){
              if(JSON.stringify(tables[name])!==JSON.stringify({"*":entries})){notify("A different project table uses this name. The local table was kept.");return}
            }else if(!add(name,entries))return;
            const next=structuredClone(tasks);delete next[ti].activities[ai].config.lookupTables[name];setTasks(next);
          }}>Move to project</button>
          <Entries name={name} table={entries} save={values=>{const next=structuredClone(tasks);next[ti].activities[ai].config.lookupTables[name]=values;setTasks(next)}}/>
        </details>)}
      </section>}

    </fieldset></main>
    <footer><span role="status">{message}</span><button type="button" onClick={close}>Cancel</button><button type="button" className="primary" disabled={busy || !ready} onClick={()=>{
      if(typed.current){notify("Add or clear "+typed.current+" first. It is not in the table yet.");return}
      if(new Blob([JSON.stringify(tables)]).size>8*1024*1024){notify("Project tables exceed 8 MiB.");return}
      save(tables,tasks,functions);
    }}>Save tables</button></footer>
  </section></ModalLayer>
}
