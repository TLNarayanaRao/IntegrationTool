import { ArrowDown, ArrowUp, Copy, ExternalLink, Layers, Trash2 } from "lucide-react";
import { facetLabels, type Command, type Facets, type NodePatch, type SchemaFormat, type SchemaModel } from "./model";
import { canCount, CountSelect, DraftField, groupName, isGroup, TypeSelect, type Row } from "./SchemaTree";

/** Everything about the selected part. Each change is applied at once and can be undone. */
export default function Properties({ row, model, format, set, name, run, open, remove }: {
  row: Row; model: SchemaModel; format: SchemaFormat; set: (row: Row, patch: NodePatch) => void; name: (row: Row, text: string | null, next: boolean) => void; run: (command: Command) => void; open: (name: string) => void; remove: (row: Row) => void;
}) {
  const { info } = row, group = isGroup(info), counted = canCount(info, format), document = row.path === "[]";
  const change = (patch: NodePatch) => set(row, patch), uses = info.global ? model.usages(row.path) : 0;
  const facet = (key: keyof Facets, value: string) => change({ facets: { ...info.facets, [key]: key === "enum" ? value.split("\n").map(item => item.trim()).filter(Boolean) : value } });
  const target = info.shared || (info.type.startsWith("#") ? info.type.slice(1) : "");
  const valued = !group && !info.container && ["element", "attribute"].includes(info.kind) || !group && info.facetNames.length > 0 && info.kind !== "simple";
  const kinds = format === "xsd" ? ["sequence", "choice", "all"] as const : ["choice", "anyOf", "all"] as const;
  return <div className="xs-props" role="group" aria-label="Properties">
    <h3>{group ? groupName(info, format) : info.name}</h3>
    {info.locked && <p className="xs-note">{info.locked}</p>}
    {target && <p className="xs-note"><span>The content comes from <b>{target}</b>. Changes to its fields apply everywhere it is used.</span><button type="button" onClick={() => open(target)}><ExternalLink/> Open {target}</button></p>}
    {uses > 0 && <p className="xs-note">Used in {uses} {uses === 1 ? "place" : "places"}. Changes here apply to all of them.</p>}
    {group ? <label>Fields<select value={info.kind} onChange={event => change({ kind: event.target.value as typeof info.kind })}>{kinds.map(kind => <option key={kind} value={kind}>{groupName({ ...info, kind }, format)}</option>)}</select></label>
      : <>
        {!info.locked && <label>{document ? "Title" : "Name"}<DraftField label="Name" value={document && info.name === "Document" ? "" : info.name} onDone={text => name(row, text, false)}/></label>}
        {!["type", "group", "any"].includes(info.kind) && <label>{info.kind === "simple" ? "Based on" : info.max === 1 ? "Type" : "Type of each item"}<TypeSelect info={info} types={model.types()} onChange={type => change({ type })}/></label>}
      </>}
    {counted && <label>Occurs<CountSelect info={info} onChange={change}/></label>}
    {counted && format === "xsd" && info.kind !== "attribute" && <div className="xs-pair">
      <label>At least<DraftField label="Smallest count" value={String(info.min)} onDone={text => /^\d+$/.test(text.trim()) && change({ min: Number(text) })}/></label>
      <label>At most<DraftField label="Largest count" placeholder="no limit" value={info.max === null ? "" : String(info.max)} onDone={text => /^\d*$/.test(text.trim()) && change({ max: text.trim() ? Number(text) : null })}/></label>
    </div>}
    {info.kind !== "any" && !(group && format === "json") && <label>Description<DraftField label="Description" lines={3} value={info.doc} onDone={doc => change({ doc })}/></label>}
    {info.facetNames.length > 0 && <fieldset><legend>Restrictions</legend>{info.facetNames.map(key => <label key={key}>{facetLabels[key]}
      {key === "enum" ? <DraftField label={facetLabels.enum} lines={3} placeholder="One value per line" value={(info.facets.enum || []).join("\n")} onDone={value => facet(key, value)}/>
        : <DraftField label={facetLabels[key]} value={String(info.facets[key] ?? "")} onDone={value => facet(key, value.trim())}/>}</label>)}</fieldset>}
    {valued && <fieldset><legend>Value</legend>
      <label>{info.fixed ? "Always this value" : "Default value"}<DraftField label="Value" value={info.value} onDone={value => change({ value })}/></label>
      {info.value && <label className="xs-check"><input type="checkbox" checked={info.fixed} onChange={event => change({ fixed: event.target.checked })}/> It can only be this value</label>}
    </fieldset>}
    {info.kind === "element" && !info.locked && !(format === "json" && !["string", "integer", "number", "boolean", "object", "date", "dateTime", "time", "email", "uuid", "anyURI"].includes(info.type)) && <label className="xs-check"><input type="checkbox" checked={info.nillable} onChange={event => change({ nillable: event.target.checked })}/> May be empty (null)</label>}
    <div className="xs-props-actions">
      {!info.global && <><button type="button" title="Move up (Alt+Up)" aria-label="Move up" onClick={() => run({ do: "move", path: row.path, by: -1 })}><ArrowUp/></button>
        <button type="button" title="Move down (Alt+Down)" aria-label="Move down" onClick={() => run({ do: "move", path: row.path, by: 1 })}><ArrowDown/></button></>}
      {!document && <button type="button" title="Duplicate (Ctrl+D)" aria-label="Duplicate" onClick={() => run({ do: "duplicate", path: row.path })}><Copy/></button>}
      {!group && !document && !["type", "simple", "group", "any"].includes(info.kind) && !target && <button type="button" title="Turn this structure into a type that other fields can use" onClick={() => run({ do: "makeType", path: row.path })}><Layers/> Share as type</button>}
      {!document && <button type="button" className="xs-danger" title="Delete" aria-label="Delete" onClick={() => remove(row)}><Trash2/></button>}
    </div>
  </div>;
}
