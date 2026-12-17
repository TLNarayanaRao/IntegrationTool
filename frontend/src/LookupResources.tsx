import {createContext, useContext, useEffect, useMemo, useState} from "react";
import ModalLayer from "./ModalLayer";
import {Entries} from "./LookupTableEditor";
import "./lookup-resources.css";

type EntriesMap = Record<string,unknown>;
export type Resources = Record<string,Record<string,EntriesMap>>;
export const LookupContext = createContext<Record<string,EntriesMap>>({});
export const useLookups = () => useContext(LookupContext);
export function resolvedTables(project:Resources|undefined, library:Resources|undefined, profile:string, local?:Record<string,EntriesMap>) {
  const all:Resources={...project,...library};
  return {...Object.fromEntries(Object.entries(all).map(([name,layers])=>[name,{...layers["*"],...layers[profile]}])),...local};
}

export default function LookupResources({project,save,close}:any) {
  const [ready,setReady]=useState(false);
  useEffect(()=>{
    const controller = new AbortController();
    fetch("/api/lookups/status",{signal:controller.signal,cache:"no-store"})
      .then(response=>response.json()).then(status=>setReady(status.projectTables===true)).catch(()=>{});
    return ()=>controller.abort();
  },[]);
  const [tables,setTables]=useState<Resources>(project.lookup_tables || {});
  const [tasks,setTasks]=useState<any[]>(project.tasks);
  const library:Resources=project.library_lookup_tables || {};
  const [layer,setLayer]=useState("*"), [draft,setDraft]=useState(""), [selected,setSelected]=useState("");
  const [message,notify]=useState(""),[busy,setBusy]=useState(false);
  const local=useMemo(()=>tasks.flatMap((t,ti)=>t.library_origin?[]:t.activities.flatMap((a:any,ai:number)=>
    Object.keys(a.config?.lookupTables || {}).map(name=>({ti,ai,name,label:t.name+" / "+a.name+" / "+name,entries:a.config.lookupTables[name]})))),[tasks]);
  const names=Object.keys(tables).sort();
  const active=names.includes(selected)?selected:names[0];
  const entries=active?tables[active][layer] || {}:{};
  const replace=(next:EntriesMap)=>{setTables({...tables,[active]:{...tables[active],[layer]:next}});notify("")};
  const add=(name:string,rows:EntriesMap={})=>{
    if(!/^[a-z_][a-z0-9_.-]{0,119}$/i.test(name)) {notify("Use 1–120 letters, digits, dots, underscores or hyphens. Start with a letter or underscore.");return false}
    if(Object.prototype.hasOwnProperty.call(tables,name)){notify("That table already exists.");return false}
    setTables({...tables,[name]:{"*":rows}});setSelected(name);setLayer("*");setDraft("");notify("");return true;
  };
  async function transfer(file?:File,fmt="json"){
    const data=new FormData();
    data.append("file",file || new File([JSON.stringify(entries)],"table.json"));
    setBusy(true);notify("");
    try{
      const response=await fetch("/api/lookups/"+(file?"import":"export?fmt="+fmt),{method:"POST",body:data});
      if(!response.ok)throw Error((await response.json()).detail || "Lookup transfer failed");
      if(!file){
        const url=URL.createObjectURL(await response.blob()),link=document.createElement("a");
        link.href=url;link.download=active+"." +fmt;link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);return;
      }
      const next=await response.json();
      const duplicate=Object.keys(next).find(k=>Object.prototype.hasOwnProperty.call(entries,k));
      if(duplicate)throw Error("Duplicate key "+duplicate+". No entries imported.");
      if(Object.keys(next).length+Object.keys(entries).length>5000)throw Error("A layer supports 5,000 entries.");
      replace({...entries,...next});notify("Imported "+Object.keys(next).length+" entries. Save to apply.");
    }catch(e){notify((e as Error).message)}finally{setBusy(false)}
  }
  return <ModalLayer><section className="lookup-resources" role="dialog" aria-modal="true" aria-label="Lookup tables">
    <header><strong>Resources / Lookup tables</strong><button onClick={close} aria-label="Close">×</button></header>
    <main>{!ready && <p role="alert">Waiting for lookup support. If this message remains, restart the Studio backend and reopen this window before editing.</p>}<fieldset disabled={busy || !ready}>
      <div className="lookup-controls">
        <label>New table name<input placeholder="Countries" value={draft} onChange={e=>setDraft(e.target.value)}/></label>
        <button onClick={()=>add(draft.trim())}>Create table</button>
      </div>
      {active && <>
        <div className="lookup-controls">
          <label>Lookup table<select value={active} onChange={e=>{setSelected(e.target.value);notify("")}}>{names.map(n=><option key={n}>{n}</option>)}</select></label>
          <label>Environment<select value={layer} onChange={e=>{setLayer(e.target.value);notify("")}}>
            <option value="*">All environments</option>
            {Object.keys(project.properties).map(n=><option key={n} value={n}>{n} overrides</option>)}
          </select></label>
          <button onClick={()=>{
            if(!window.confirm("Delete "+active+" and all overrides? Existing references will need updating."))return;
            const next={...tables};delete next[active];setTables(next);notify("");
          }}>Delete table</button>
        </div>
        <p>Keys are case-sensitive. Environment entries override matching common keys. Remove an override to inherit the common value.</p>
        <div className="lookup-controls">
          <label>Import into this layer<input type="file" accept=".csv,.xlsx,.json" onChange={e=>{const file=e.target.files?.[0];e.target.value="";if(file)void transfer(file)}}/></label>
          {["csv","xlsx","json"].map(fmt=><button key={fmt} onClick={()=>void transfer(undefined,fmt)}>Export {fmt.toUpperCase()}</button>)}
        </div>
        <p>Use a JSON object or Key and Value columns in CSV or the first Excel worksheet. Imported rows are added without replacing existing keys.</p>
        <Entries key={active+":"+layer} name={active} table={entries} save={replace}/>
      </>}
      {!!local.length && <section><h3>Existing activity tables</h3>
        <p>Local values take precedence. Move a table to make it available throughout the project. Existing expressions keep their names.</p>
        {local.map(({name,label,ti,ai,entries},i)=><details key={label+i}><summary>{label}</summary>
          <button onClick={()=>{
            if(Object.prototype.hasOwnProperty.call(tables,name)){
              if(JSON.stringify(tables[name])!==JSON.stringify({"*":entries})){notify("A different project table uses this name. The local table was kept.");return}
            }else if(!add(name,entries))return;
            const next=structuredClone(tasks);delete next[ti].activities[ai].config.lookupTables[name];setTasks(next);
          }}>Move to project</button>
          <Entries name={name} table={entries} save={values=>{const next=structuredClone(tasks);next[ti].activities[ai].config.lookupTables[name]=values;setTasks(next)}}/>
        </details>)}
      </section>}
      {!!Object.keys(library).length && <section><h3>Integration Libraries · read only</h3>{Object.keys(library).map(name=><details key={name}><summary>{name}</summary><pre>{JSON.stringify(library[name],null,2)}</pre></details>)}</section>}
    </fieldset></main>
    <footer><span role="status">{message}</span><button onClick={close}>Cancel</button><button className="primary" disabled={busy || !ready} onClick={()=>{
      if(new Blob([JSON.stringify(tables)]).size>8*1024*1024){notify("Project tables exceed 8 MiB.");return}
      save(tables,tasks);
    }}>Save tables</button></footer>
  </section></ModalLayer>
}
