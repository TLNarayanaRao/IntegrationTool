import { ChevronDown, ChevronRight, Plus } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent, type ReactNode } from "react";
import { parseField } from "./shape";
import { range, SchemaEditError, type NodeInfo, type NodePatch, type SchemaFormat, type SchemaModel, type TypeOption } from "./model";

export type Row = { key: string; path: string; info: NodeInfo; open: boolean; parent?: Row; kids: Row[]; hasKids: boolean; again: boolean; inner: boolean };
export type Where = "inside" | "before" | "after";
const GROUPS = ["sequence", "choice", "all", "anyOf"];
export const isGroup = (info: NodeInfo) => GROUPS.includes(info.kind);
export const MOST = 2500;

/** What the designer shows. Keys follow names, so opened parts stay open while fields around them change. */
export function buildRows(model: SchemaModel, start: string, opened: ReadonlyMap<string, boolean>): { root?: Row; rows: Row[]; cut: boolean } {
  const rows: Row[] = [];
  let cut = false;
  const visit = (path: string, key: string, level: number, above: string[], parent?: Row): Row | undefined => {
    const info = model.info(path);
    if (!info) return undefined;
    if (rows.length >= MOST) { cut = true; return undefined; }
    const paths = model.children(path), again = paths.some(item => above.includes(item)), group = isGroup(info);
    const row: Row = { key, path, info, parent, kids: [], hasKids: !!paths.length, again, open: false,
      // The one main sequence of a structure says nothing new in the grid.
      inner: info.kind === "sequence" && info.min === 1 && info.max === 1 && !!parent && !isGroup(parent.info) };
    row.open = row.hasKids && (opened.get(key) ?? (!again && (group || level < 3)));
    rows.push(row);
    if (row.open) {
      const seen = new Map<string, number>();
      for (const item of paths) {
        const child = model.info(item), name = `${child?.kind}:${isGroup(child || info) ? "" : child?.name}`, count = seen.get(name) || 0;
        seen.set(name, count + 1);
        const made = visit(item, `${key}/${name}${count ? `#${count}` : ""}`, group ? level : level + 1, [...above, ...paths], row);
        if (made) row.kids.push(made);
      }
    }
    return row;
  };
  const info = model.info(start), root = info && visit(start, `${info.kind}:${info.global && start === "[]" ? "" : info.name}`, 0, [start]);
  return { root, rows, cut };
}

/** The quick notation gives everything at once: quantity: integer(1..99)? */
export function typedPatch(text: string, format: SchemaFormat, types: TypeOption[]): NodePatch {
  const plain = text.trim();
  if (!/:|[?*+\]}]$/.test(plain.replace(/^"[^"]*"/, "")) || /^"[^"]*"$/.test(plain)) return { name: plain.replace(/^"(.*)"$/, "$1") };
  const own = plain.match(/^(.*?):\s*([\p{L}_][\p{L}\p{N}._-]*)\s*([?*+]|\[\])?$/u), shared = own && types.find(item => item.value === `#${own[2]}`);
  const field = parseField(shared ? `${own[1]}: string${own[3] || ""}` : plain.replace(/^@/, ""));
  if (field.choice) throw new SchemaEditError("Use “Choice” to add a group of alternatives.");
  const typed = /:/.test(plain.replace(/^"[^"]*"/, "")), counted = /[?*+\]}]$/.test(plain) || /^\S+?[?*+]\s*:/.test(plain);
  const asJson: Record<string, string> = { decimal: "number", double: "number", int: "integer", long: "integer", short: "integer", positiveInteger: "integer", nonNegativeInteger: "integer", token: "string", duration: "string", base64Binary: "string" };
  const type = shared ? shared.value : format === "json" ? asJson[field.type] || field.type : { email: "string", uuid: "string" }[field.type] || field.type;
  return { name: field.name, ...(typed ? { type } : {}), ...(counted || typed ? { min: field.min, max: field.max } : {}), ...(field.doc ? { doc: field.doc } : {}), ...(field.facets && typed ? { facets: field.facets } : {}) };
}

const Symbol = ({ kind }: { kind: string }) => <svg className="xs-symbol" viewBox="0 0 34 18" aria-hidden="true">
  {kind === "sequence" ? <><path d="M3 9h28"/><circle cx="9" cy="9" r="2.6"/><circle cx="17" cy="9" r="2.6"/><circle cx="25" cy="9" r="2.6"/></>
    : kind === "all" ? <><path d="M3 9h5m18 0h5M8 3v12M26 3v12M8 3h4M8 9h4M8 15h4M22 3h4M22 9h4M22 15h4"/><circle cx="17" cy="3" r="2"/><circle cx="17" cy="9" r="2"/><circle cx="17" cy="15" r="2"/></>
      : <><path d="M3 9h7l7-5M24 9h7M24 3v12"/><circle cx="21" cy="3.5" r="2"/><circle cx="21" cy="9" r="2"/><circle cx="21" cy="14.5" r="2"/></>}
</svg>;
export const groupNames: Record<string, string> = { sequence: "In this order", choice: "One of these", all: "In any order", anyOf: "Any of these" };
export const groupName = (info: NodeInfo, format: SchemaFormat) => format === "json" && info.kind === "all" ? "All of these" : groupNames[info.kind];
export const count = (info: NodeInfo) => info.min === 1 && info.max === 1 ? "" : range(info.min, info.max);

/** The name being typed. Each new entry has its own number, so a finished field never takes the next name. */
export type Naming = { fresh: boolean; more?: boolean; turn: number; text?: string };
export type TreeProps = {
  root: Row; format: SchemaFormat; types: TypeOption[]; selected: string; naming?: Naming & { key: string };
  select: (row: Row) => void; toggle: (row: Row) => void; rename: (row: Row) => void; name: (row: Row, text: string | null, next: boolean) => void;
  set: (row: Row, patch: NodePatch) => void; add: (row: Row, where: Where) => void; move: (from: Row, to: Row, where: Where) => void; zoom: number;
};

export function NameField({ row, naming: { fresh, more, text: typed }, done }: { row: Row; naming: Naming; done: TreeProps["name"] }) {
  const input = useRef<HTMLInputElement>(null), finished = useRef(false), [text, setText] = useState(typed ?? (fresh ? "" : row.info.name));
  useEffect(() => { input.current?.focus(); input.current?.select(); }, []);
  const finish = (value: string | null, next: boolean) => { if (!finished.current) { finished.current = true; done(row, value, next); } };
  return <input ref={input} className="xs-name-field" value={text} placeholder="name: type" aria-label={fresh ? "Name of the new field" : `Rename ${row.info.name}`} title="Type a name, or name: type with ? for optional and * for a list"
    onChange={event => setText(event.target.value)} onClick={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}
    onBlur={() => finish(text.trim() ? text : null, false)}
    onKeyDown={event => {
      event.stopPropagation();
      if (event.nativeEvent.isComposing) return;
      if (event.key === "Enter" || event.key === "Tab" && (fresh || more) && text.trim()) { event.preventDefault(); finish(text.trim() ? text : null, (fresh || !!more) && !!text.trim()); }
      if (event.key === "Escape") { event.preventDefault(); finish(null, false); }
    }}/>;
}

/** Drag a field onto another: near its edge to go beside it, on its middle to go inside. */
function useDrop(row: Row, move: TreeProps["move"], dragged: React.RefObject<Row | null>) {
  const [over, setOver] = useState<Where | "">("");
  const place = (event: DragEvent) => {
    const box = event.currentTarget.getBoundingClientRect(), part = (event.clientY - box.top) / box.height;
    const inside = row.info.container || isGroup(row.info);
    return row.info.global ? "inside" : inside ? part < .28 ? "before" : part > .72 ? "after" : "inside" : part < .5 ? "before" : "after";
  };
  return { over, props: {
    draggable: !row.info.global,
    onDragStart: (event: DragEvent) => { dragged.current = row; event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", row.info.name); event.stopPropagation(); },
    onDragEnd: () => { dragged.current = null; },
    onDragOver: (event: DragEvent) => { if (!dragged.current || dragged.current.path === row.path) return; event.preventDefault(); setOver(place(event)); },
    onDragLeave: () => setOver(""),
    onDrop: (event: DragEvent) => { event.preventDefault(); setOver(""); const from = dragged.current; dragged.current = null; if (from && from.path !== row.path) move(from, row, place(event)); },
  } };
}

function Box({ row, tree, dragged }: { row: Row; tree: TreeProps; dragged: React.RefObject<Row | null> }) {
  const { info } = row, group = isGroup(info), active = tree.selected === row.key, drop = useDrop(row, tree.move, dragged);
  const naming = tree.naming?.key === row.key;
  return <div className="xs-branch" role="treeitem" id={`xs-${row.key}`} aria-selected={active} aria-expanded={row.hasKids ? row.open : undefined} aria-label={group ? groupName(info, tree.format) : `${info.name}, ${info.typeText}`}>
    <div className={`xs-box${group ? " xs-group" : ""}${info.kind === "attribute" ? " xs-attribute" : ""}${info.min === 0 ? " xs-optional" : ""}${info.max !== 1 ? " xs-many" : ""}${active ? " active" : ""}${drop.over ? ` xs-drop-${drop.over}` : ""}`}
      {...drop.props} title={info.doc || undefined} onClick={() => tree.select(row)} onDoubleClick={() => !group && !info.locked && tree.rename(row)}>
      {group ? <Symbol kind={info.kind}/> : naming ? <NameField key={tree.naming!.turn} row={row} naming={tree.naming!} done={tree.name}/> : <><b>{info.kind === "attribute" ? "@" : ""}{info.name}</b><span>{info.typeText}</span>{info.doc && <small>{info.doc}</small>}</>}
      {count(info) && <em>{count(info)}</em>}
    </div>
    {row.hasKids && <button type="button" tabIndex={-1} className="xs-toggle" aria-label={`${row.open ? "Collapse" : "Expand"} ${group ? "group" : info.name}`} title={row.again ? "This part contains itself. Open one more level" : row.open ? "Collapse" : "Expand"} onClick={() => tree.toggle(row)}>{row.open ? "−" : "+"}</button>}
    {!row.hasKids && active && (info.container || group) && <button type="button" tabIndex={-1} className="xs-toggle xs-add" aria-label={`Add a field inside ${info.name}`} title="Add a field inside" onClick={() => tree.add(row, "inside")}><Plus/></button>}
    {row.open && <div className="xs-kids" role="group">{row.kids.map(kid => <Box key={kid.key} row={kid} tree={tree} dragged={dragged}/>)}</div>}
  </div>;
}
export function Diagram(tree: TreeProps) {
  const dragged = useRef<Row | null>(null);
  return <div className="xs-diagram" style={{ zoom: tree.zoom }}><Box row={tree.root} tree={tree} dragged={dragged}/></div>;
}

export const TypeSelect = ({ info, types, onChange }: { info: NodeInfo; types: TypeOption[]; onChange: (type: string) => void }) => {
  const known = types.some(item => item.value === info.type), groups = [...new Set(types.map(item => item.group))];
  return <select aria-label={`Type of ${info.name}`} disabled={!!info.locked} value={known ? info.type : ""} onChange={event => event.target.value && onChange(event.target.value)}>
    {!known && <option value="">{info.typeText || "structure"}</option>}
    {groups.map(group => <optgroup key={group} label={group}>{types.filter(item => item.group === group && (info.kind !== "simple" && info.kind !== "attribute" || !["object", "any"].includes(item.value))).map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</optgroup>)}
  </select>;
};
/** Where a count makes sense: not on shared parts, options and list items. */
export const canCount = (info: NodeInfo, format: SchemaFormat) => !info.global && (format === "xsd" || (JSON.parse(info.path) as unknown[]).slice(-2)[0] === "properties");
export const CountSelect = ({ info, onChange }: { info: NodeInfo; onChange: (patch: NodePatch) => void }) => {
  const value = `${Math.min(info.min, 1)}${info.max === 1 ? "" : "*"}`, exact = info.min > 1 || info.max !== null && info.max !== 1;
  return <select aria-label={`How often ${info.name} occurs`} value={exact ? "exact" : value} onChange={event => { const next = event.target.value; if (next !== "exact") onChange({ min: Number(next[0]), max: next[1] ? null : 1 }); }}>
    <option value="1">Required</option><option value="0">Optional</option>
    {info.kind !== "attribute" && <><option value="1*">Required list</option><option value="0*">Optional list</option></>}
    {exact && <option value="exact">{range(info.min, info.max)}</option>}
  </select>;
};
/** A text field that applies its value when the person leaves it or presses Enter. */
export function DraftField({ value, label, onDone, lines, placeholder, disabled }: { value: string; label: string; onDone: (value: string) => void; lines?: number; placeholder?: string; disabled?: boolean }) {
  const [draft, setDraft] = useState(value), [known, setKnown] = useState(value), skip = useRef(false);
  if (known !== value) { setKnown(value); setDraft(value); }
  const props = { "aria-label": label, value: draft, placeholder, disabled, spellCheck: !!lines,
    onChange: (event: { target: { value: string } }) => setDraft(event.target.value),
    onBlur: () => { if (skip.current) skip.current = false; else if (draft !== value) { onDone(draft); setDraft(value); } },
    onKeyDown: (event: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      if (event.nativeEvent.isComposing) return;
      if (event.key === "Enter" && (!lines || event.ctrlKey)) { event.preventDefault(); event.stopPropagation(); if (draft !== value) onDone(draft); }
      if (event.key === "Escape" && draft !== value) { event.preventDefault(); event.stopPropagation(); skip.current = true; setDraft(value); event.currentTarget.blur(); }
    } };
  return lines ? <textarea {...props} rows={lines}/> : <input {...props}/>;
}

export function Grid(tree: TreeProps) {
  const dragged = useRef<Row | null>(null);
  const lines: ReactNode[] = [];
  const visit = (row: Row, depth: number) => {
    if (!row.inner) lines.push(<GridRow key={row.key} row={row} depth={depth} tree={tree} dragged={dragged}/>);
    row.kids.forEach(kid => visit(kid, row.inner ? depth : depth + 1));
  };
  visit(tree.root, 0);
  return <table className="xs-grid"><thead><tr><th>Name</th><th>Type</th><th>Occurs</th><th>Description</th><th><span className="xs-hidden">Actions</span></th></tr></thead><tbody>{lines}</tbody></table>;
}
function GridRow({ row, depth, tree, dragged }: { row: Row; depth: number; tree: TreeProps; dragged: React.RefObject<Row | null> }) {
  const { info } = row, group = isGroup(info), drop = useDrop(row, tree.move, dragged), naming = tree.naming?.key === row.key, { draggable, onDragStart, onDragEnd, ...over } = drop.props;
  return <tr id={`xs-${row.key}`} className={`${tree.selected === row.key ? "active" : ""}${drop.over ? ` xs-drop-${drop.over}` : ""}`} onClick={() => tree.select(row)} {...over}>
    <td><div style={{ paddingInlineStart: `${depth * 1.15}rem` }}>
      {row.hasKids ? <button type="button" className="xs-fold" aria-label={`${row.open ? "Collapse" : "Expand"} ${info.name}`} aria-expanded={row.open} onClick={() => tree.toggle(row)}>{row.open ? <ChevronDown/> : <ChevronRight/>}</button> : <i className="xs-fold"/>}
      <span className={`xs-dot xs-dot-${group ? "group" : info.kind}`} draggable={draggable} onDragStart={onDragStart} onDragEnd={onDragEnd} title={draggable ? "Drag to move" : undefined}>{group ? <Symbol kind={info.kind}/> : info.kind === "attribute" ? "@" : info.container && row.hasKids ? "▣" : "◦"}</span>
      {naming ? <NameField key={tree.naming!.turn} row={row} naming={tree.naming!} done={tree.name}/> : group ? <b>{groupName(info, tree.format)}</b>
        : info.locked ? <b>{info.name}</b> : <DraftField label={`Name of ${info.name}`} value={info.name} onDone={text => tree.name(row, text, false)}/>}
    </div></td>
    <td>{!group && !["type", "group", "any"].includes(info.kind) && <TypeSelect info={info} types={tree.types} onChange={type => tree.set(row, { type })}/>}{info.kind === "type" && info.typeText}</td>
    <td>{canCount(info, tree.format) && <CountSelect info={info} onChange={patch => tree.set(row, patch)}/>}</td>
    <td>{!group && <DraftField label={`Description of ${info.name}`} value={info.doc} onDone={doc => tree.set(row, { doc })}/>}</td>
    <td>{(info.container || group) && <button type="button" className="xs-fold" title="Add a field inside" aria-label={`Add a field inside ${info.name}`} onClick={() => tree.add(row, "inside")}><Plus/></button>}</td>
  </tr>;
}
