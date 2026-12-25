import { AlertTriangle, AtSign, CheckCircle2, CodeXml, FileJson, FlaskConical, GitFork, List, Minus, Network, Plus, Redo2, RefreshCw, Sparkles, Undo2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import EditorNavigation from "../EditorNavigation";
import ModalLayer from "../ModalLayer";
import type { SchemaStudioProps } from "../SchemaStudio";
import { schemaObjectName } from "../studioObjectName";
import XsdStructurePicker from "../XsdStructurePicker";
import { checkSchema, type CheckResult } from "./checkSchema";
import CodeBox from "./CodeBox";
import CreatePane from "./CreatePane";
import type { Command, NodeKind, NodePatch, Problem, SchemaFormat, SchemaModel } from "./model";
import Properties from "./Properties";
import { buildRows, Diagram, DraftField, Grid, isGroup, typedPatch, type Naming, type Row, type TreeProps, type Where } from "./SchemaTree";
import { convert, emptySchema, openModel } from "./shape";
import TestPane from "./TestPane";
import "./xsd-studio.css";

type Tab = "create" | "design" | "source" | "test";
const tabs: [Tab, string, typeof Network][] = [["design", "Design", Network], ["source", "Source", CodeXml], ["create", "Quick create", Sparkles], ["test", "Example & test", FlaskConical]];
const said = (error: unknown) => error instanceof Error ? error.message : String(error);
const formatOf = (text: string): SchemaFormat => text.trimStart().startsWith("<") ? "xsd" : "json";
const newId = () => `schema-${Date.now()}`;

/** Design XSD and JSON Schema files. The text is always the truth; the designer changes only the part being edited. */
export default function XsdStudio({ schema, onClose, onSave, validateName, navigation, assets = [] }: SchemaStudioProps) {
  const crlf = !!schema?.content.includes("\r\n"), original = useMemo(() => (schema?.content || "").replace(/\r\n/g, "\n"), [schema]);
  const [text, setText] = useState(original), [name, setName] = useState(schema?.name || "NewSchema.xsd"), [copyId, setCopyId] = useState("");
  const [format, setFormat] = useState<SchemaFormat>(original ? formatOf(original) : /\.json$/i.test(name) ? "json" : "xsd");
  const [past, setPast] = useState<string[]>([]), [future, setFuture] = useState<string[]>([]), typing = useRef(0);
  const [tab, setTab] = useState<Tab>(original.trim() ? "design" : "create"), [view, setView] = useState<"diagram" | "grid">("diagram"), [zoom, setZoom] = useState(1);
  const [focus, setFocus] = useState<{ kind: NodeKind; name: string }>(), [pick, setPick] = useState({ path: "", key: "" }), [opened, setOpened] = useState<ReadonlyMap<string, boolean>>(new Map());
  const [naming, showNaming] = useState<{ path: string; key?: string } & Naming>(), [filter, setFilter] = useState("");
  const [message, setMessage] = useState<{ text: string; good?: boolean }>(), [listed, setListed] = useState(false), [jump, setJump] = useState<{ line: number; at: number }>(), [saving, setSaving] = useState(false);
  const [server, setServer] = useState<{ text: string; result?: CheckResult }>(), [sample, setSample] = useState("");
  const request = useRef<AbortController | null>(null), canvas = useRef<HTMLDivElement>(null), finder = useRef<HTMLInputElement>(null);
  const dirty = text !== original || name !== (schema?.name || "NewSchema.xsd") || !!copyId;
  // A new schema that nobody has changed yet: nothing to lose, and the format can still be chosen.
  const blank = !text.trim() || !original.trim() && text === emptySchema(format);
  const isDirty = () => dirty && !(!schema && blank);
  useEffect(() => () => request.current?.abort(), []);

  const opening = useMemo<{ model?: SchemaModel; error?: string; line?: number }>(() => {
    if (!text.trim()) return { error: "This schema is empty. Start designing, or use Quick create." };
    try { return { model: openModel(format, text) }; } catch (error) { return { error: said(error), line: (error as { line?: number }).line }; }
  }, [format, text]);
  const model = opening.model, types = useMemo(() => model?.types() || [], [model]), globals = useMemo(() => model?.globals() || [], [model]);
  const shown = globals.find(item => item.name === focus?.name && item.kind === focus.kind) || (focus?.kind === "root" ? globals[0] : undefined) || globals.find(item => item.kind === "element") || globals[0];
  const { root, rows, cut } = useMemo(() => model && shown ? buildRows(model, shown.path, opened) : { root: undefined, rows: [] as Row[], cut: false }, [model, shown, opened]);
  const selected = rows.find(row => row.key === pick.key && (!pick.path || row.path === pick.path)) || rows.find(row => row.path === pick.path) || root;
  const turn = useRef(0), setNaming = (next?: { path: string; key?: string; fresh: boolean; more?: boolean; text?: string }) => { turn.current += 1; showNaming(next && { ...next, turn: turn.current }); };
  const namingRow = naming && (rows.find(row => row.key === naming.key && row.path === naming.path) || rows.find(row => row.path === naming.path));

  // Checks: this window at once, the Studio server a moment later.
  // An XSD with very many optional fields takes long to compile, so it is checked only on save.
  const large = useMemo(() => format === "xsd" && (text.match(/minOccurs="0"|maxOccurs="unbounded"/g) || []).length > 700, [format, text]);
  const asset = useMemo(() => ({ id: schema?.id, name, source_path: copyId ? undefined : schema?.source_path }), [schema, name, copyId]);
  useEffect(() => {
    if (!model || large) return;
    const controller = new AbortController(), timer = setTimeout(() => {
      checkSchema(text, asset, assets, undefined, controller.signal).then(result => setServer({ text, result }), () => {});
    }, 500);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [model, text, asset, assets, large]);
  const problems = useMemo<Problem[]>(() => {
    if (!model) return text.trim() ? [{ message: opening.error!, line: opening.line }] : [];
    const own = model.problems();
    return own.length ? own : server?.text === text ? server.result?.problems || [] : [];
  }, [model, opening, server, text]);
  const checked = server?.text === text, offline = checked && !server.result;

  // Changes -------------------------------------------------------------------
  const commit = useCallback((next: string, typed = false) => {
    if (next === text) return;
    const now = Date.now();
    // Typing in Source is one step per pause, not one per letter.
    if (!typed || now - typing.current > 900) setPast(list => [...list.slice(-199), text]);
    typing.current = typed ? now : 0;
    setFuture([]); setText(next); setMessage(undefined);
  }, [text]);
  const step = (from: string[], back: boolean) => {
    if (!from.length) return;
    (back ? setFuture : setPast)(list => [...list, text]);
    (back ? setPast : setFuture)(from.slice(0, -1));
    typing.current = 0;
    const next = from[from.length - 1];
    if (/^\s*[<{]/.test(next)) setFormat(formatOf(next));
    setText(next); setNaming(undefined); setMessage(undefined);
  };
  const run = (command: Command, near?: Row): string | undefined => {
    try {
      const edit = openModel(format, text).apply(command), next = openModel(format, edit.text), at = edit.select, info = at === undefined ? undefined : next.info(at);
      commit(edit.text);
      if (command.do === "namespace") return undefined;
      if (info?.global) setFocus({ kind: info.kind, name: info.path === "[]" ? "Document" : info.name });
      setPick({ path: at ?? "", key: at === undefined ? "" : near?.key ?? "" });
      return at;
    } catch (error) { setMessage({ text: said(error) }); return undefined; }
  };
  const openRow = (row: Row, value = true) => setOpened(list => new Map(list).set(row.key, value));
  const set = (row: Row, patch: NodePatch) => { run({ do: "set", path: row.path, patch }, row); };
  const add = (row: Row, where: Where, kind?: NodeKind) => {
    const inside = where === "inside" || row.info.global, group = !!kind && !["element", "attribute"].includes(kind);
    const at = run({ do: "add", path: row.path, field: { name: group ? "" : kind === "attribute" ? "attribute" : "field", type: "string", kind }, where: inside ? "inside" : where });
    if (at === undefined) return;
    if (inside && !(isGroup(row.info) && row.open)) openRow(row);
    if (!group) setNaming({ path: at, fresh: true });
  };
  const finishName = (row: Row, value: string | null, next: boolean) => {
    const fresh = !!naming?.fresh && naming.path === row.path;
    setNaming(undefined);
    if (value === null || !value.trim() && row.path !== "[]") {
      // An empty name ends quick entry: take the unnamed field away again.
      if (fresh) {
        const kids = row.parent?.kids || [], near = kids[kids.indexOf(row) - 1] || row.parent;
        step(past, true); setFuture(list => list.slice(0, -1));
        setPick({ path: near?.path ?? "", key: near?.key ?? "" });
      }
      canvas.current?.focus({ preventScroll: true });
      return;
    }
    try {
      const patch = row.info.global && row.info.kind !== "element" ? { name: value.trim() } : typedPatch(value, format, types);
      const edit = openModel(format, text).apply({ do: "set", path: row.path, patch }), after = openModel(format, edit.text), at = edit.select ?? row.path, info = after.info(at);
      if (info?.global) setFocus({ kind: info.kind, name: row.path === "[]" ? "Document" : info.name });
      // Adding and naming a field is one step to undo.
      if (!next) { if (fresh) { setText(edit.text); setMessage(undefined); } else commit(edit.text); setPick({ path: at, key: "" }); canvas.current?.focus({ preventScroll: true }); return; }
      const more = after.apply({ do: "add", path: at, field: { name: row.info.kind === "attribute" ? "attribute" : "field", type: "string", kind: row.info.kind }, where: row.info.global ? "inside" : "after" });
      setPast(list => [...list.slice(-199), ...(fresh ? [] : [text]), edit.text]); setFuture([]); setText(more.text); setMessage(undefined);
      setPick({ path: more.select!, key: "" }); setNaming({ path: more.select!, fresh: true });
    } catch (error) {
      setMessage({ text: said(error) });
      setNaming({ path: row.path, key: row.key, fresh, more: next, text: value });
    }
  };
  const remove = (row: Row) => {
    const uses = row.info.global && model ? model.usages(row.path) : 0;
    if (uses) { setMessage({ text: `"${row.info.name}" is still used in ${uses} ${uses === 1 ? "place" : "places"}. Change those fields first.` }); return; }
    run({ do: "remove", path: row.path }, row.parent);
  };
  const openName = (wanted: string) => {
    const found = globals.find(item => item.name === wanted && ["type", "simple"].includes(item.kind)) || globals.find(item => item.name === wanted);
    if (found) { setFocus(found); setPick({ path: found.path, key: "" }); }
  };
  const goTo = (problem: Problem) => {
    setListed(false);
    if (problem.path !== undefined && model) {
      const top = format === "xsd" ? problem.path.split(".")[0] : JSON.stringify((JSON.parse(problem.path) as string[]).slice(0, ["$defs", "definitions"].includes((JSON.parse(problem.path) as string[])[0]) ? 2 : 0));
      const owner = globals.find(item => item.path === top);
      if (owner) { setFocus(owner); setPick({ path: problem.path, key: "" }); setTab("design"); return; }
    }
    if (problem.line) { setTab("source"); setJump({ line: problem.line, at: Date.now() }); }
  };
  const create = (next: string, notes: string[]) => {
    commit(next); setFocus(undefined); setPick({ path: "", key: "" }); setOpened(new Map()); setTab("design");
    requestAnimationFrame(() => canvas.current?.focus({ preventScroll: true }));
    setMessage(notes.length ? { text: notes.length === 1 ? notes[0] : `Created. ${notes[0]} (${notes.length - 1} more)` } : { text: "Created. Select a part to change it, or press Enter to add a field.", good: true });
  };
  /** Design an empty schema: the root is there, and its name is ready to be typed. */
  const startDesign = (next = format) => {
    const start = emptySchema(next), first = openModel(next, start).globals()[0];
    setText(start); setFuture([]); setFocus(undefined); setOpened(new Map()); setPick({ path: first.path, key: "" }); setTab("design");
    setNaming({ path: first.path, fresh: false, more: true });
    setMessage({ text: "Type a name and press Enter, then add fields such as price: decimal?", good: true });
  };
  const changeFormat = (next: SchemaFormat) => {
    setFormat(next); setPast([]); setFuture([]);
    if (tab === "design") startDesign(next); else setText("");
    if (/^NewSchema\./.test(name)) setName(next === "json" ? "NewSchema.schema.json" : "NewSchema.xsd");
  };
  const makeCopy = () => {
    if (!model) return;
    const other = format === "xsd" ? "json" : "xsd";
    if (dirty && !window.confirm(`Convert to ${other === "json" ? "JSON Schema" : "XSD"}? The current version has unsaved changes, and only the converted schema stays open.`)) return;
    try {
      const made = convert(model, other), base = name.replace(/\.schema\.json$|\.[^.]+$/i, "");
      setFormat(other); setText(made.text); setPast([]); setFuture([]); setCopyId(copyId || newId()); setName(base + (other === "json" ? ".schema.json" : ".xsd"));
      setFocus(undefined); setPick({ path: "", key: "" }); setOpened(new Map()); setTab("design"); setSample("");
      setMessage({ text: `This is a new ${other === "json" ? "JSON Schema" : "XSD"}.${schema ? ` ${schema.name} stays as it is.` : ""}${made.notes.length ? ` Please review: ${made.notes[0]}` : ""}`, good: !made.notes.length });
    } catch (error) { setMessage({ text: said(error) }); }
  };
  const tidy = () => { try { commit((openModel(format, text) as { pretty(): string } & SchemaModel).pretty()); } catch (error) { setMessage({ text: said(error) }); } };

  const close = () => { if (saving || isDirty() && !window.confirm("Close the schema and discard your changes?")) return; request.current?.abort(); onClose(); };
  const save = async () => {
    const extension = format === "json" && !/\.(?:json|schema)$/i.test(name) ? "x.schema.json" : format === "xsd" ? "x.xsd" : name;
    const candidate = format === "json" && extension === "x.schema.json" ? name.trim() && schemaObjectName(name, "x.json").replace(/\.json$/i, ".schema.json") : schemaObjectName(name, schema && !copyId ? schema.name : extension);
    const conflict = candidate && validateName?.(candidate);
    if (!candidate || conflict) { setMessage({ text: conflict || "Enter a name for the schema file." }); return; }
    if (!model) { setMessage({ text: `The schema cannot be saved yet. ${opening.error}` }); if (opening.line) goTo({ message: "", line: opening.line }); return; }
    const controller = new AbortController();
    request.current = controller;
    setSaving(true); setMessage(undefined);
    try {
      let found = problems;
      if (!found.length && !checked) {
        const timer = setTimeout(() => controller.abort(), 15000), result = await checkSchema(text, asset, assets, undefined, controller.signal).catch(() => undefined);
        clearTimeout(timer);
        if (request.current !== controller) return;
        setServer({ text, result }); found = result?.problems || [];
      }
      if (found.length && !window.confirm(`This schema has ${found.length} ${found.length === 1 ? "problem" : "problems"}: ${found[0].message}\n\nSave it anyway?`)) { setListed(true); return; }
      const signal = new AbortController(), content = text === original ? schema!.content : crlf ? text.replace(/\n/g, "\r\n") : text;
      request.current = signal;
      await onSave({ ...(schema && !copyId ? schema : { package_path: schema?.package_path }), id: copyId || schema?.id || newId(), name: candidate, content }, signal.signal);
    } catch (error) { setMessage({ text: said(error) }); }
    finally { setSaving(false); }
  };

  // Keyboard ------------------------------------------------------------------
  const shortcut = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase(), target = event.target as HTMLElement, source = tab === "source" && target.tagName === "TEXTAREA";
    if (key === "s") { event.preventDefault(); if (!saving) void save(); }
    if (key === "f" && tab === "design") { event.preventDefault(); finder.current?.focus(); }
    if (!source && target.matches("input:not([type=checkbox]), textarea")) return;
    if (key === "z" && !event.shiftKey) { event.preventDefault(); step(past, true); }
    if (key === "y" || key === "z" && event.shiftKey) { event.preventDefault(); step(future, false); }
  };
  const treeKeys = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!selected || (event.target as HTMLElement).matches("input, select, textarea")) return;
    if ((event.target as HTMLElement).matches("button") && ["Enter", " "].includes(event.key)) return;
    const index = rows.indexOf(selected), go = (row?: Row) => row && setPick({ path: row.path, key: row.key }), mod = event.ctrlKey || event.metaKey;
    const actions: Record<string, () => void> = {
      ArrowDown: () => event.altKey ? run({ do: "move", path: selected.path, by: 1 }) : go(rows[index + 1]), ArrowUp: () => event.altKey ? run({ do: "move", path: selected.path, by: -1 }) : go(rows[index - 1]),
      ArrowLeft: () => selected.open ? openRow(selected, false) : go(selected.parent), ArrowRight: () => selected.hasKids && !selected.open ? openRow(selected) : go(selected.kids[0]),
      Home: () => go(rows[0]), End: () => go(rows[rows.length - 1]),
      Enter: () => add(selected, mod || isGroup(selected.info) ? "inside" : "after"), Insert: () => add(selected, "inside"),
      F2: () => !isGroup(selected.info) && !selected.info.locked && setNaming({ path: selected.path, key: selected.key, fresh: false }), Delete: () => selected.path !== "[]" && remove(selected),
    };
    if (mod && event.key.toLowerCase() === "d") { event.preventDefault(); run({ do: "duplicate", path: selected.path }); return; }
    if (!actions[event.key] || mod && event.key !== "Enter") return;
    event.preventDefault(); actions[event.key]();
  };
  const active = tab === "design" ? selected?.key : undefined;
  useEffect(() => { if (active) document.getElementById(`xs-${active}`)?.querySelector(":scope > .xs-box, :scope > td")?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [active, view, text]);

  const tree: TreeProps | undefined = root && { root, format, types, zoom, selected: selected?.key || "", naming: namingRow && { ...naming!, key: namingRow.key },
    select: row => setPick({ path: row.path, key: row.key }), toggle: row => openRow(row, !row.open), rename: row => setNaming({ path: row.path, key: row.key, fresh: false }), name: finishName, set, add,
    move: (from, to, where) => { run({ do: "moveTo", path: from.path, to: to.path, where }); if (where === "inside") openRow(to); } };
  const expand = (value: boolean) => setOpened(new Map(rows.filter(row => row.hasKids && !(value && row.again)).map(row => [row.key, value || row === root])));
  const wanted = filter.trim().toLowerCase(), groups = [...new Set(globals.map(item => item.group))];
  const newType = (kind: "element" | "type" | "simple", start: string) => { const at = run({ do: "addGlobal", kind, name: start }); if (at !== undefined) { setTab("design"); setNaming({ path: at, fresh: false }); } };
  const status = !text.trim() ? "" : problems.length ? `${problems.length} ${problems.length === 1 ? "problem" : "problems"}` : large && !checked ? "Large schema: fully checked when you save" : !model || !checked ? "Checking…" : offline ? "Basic checks passed" : "Valid";

  return <ModalLayer className="schema-backdrop" onEscape={close}><div className="xs-studio" role="dialog" aria-modal="true" aria-label="Schema Studio" onKeyDown={shortcut}>
    <div className="xs-head">
      {format === "xsd" ? <CodeXml/> : <FileJson/>}<b>Schema Studio</b><span className="xs-badge">{format === "xsd" ? "XSD" : "JSON Schema"}</span>
      <label>Schema file<input value={name} disabled={saving} onChange={event => { setName(event.target.value); setMessage(undefined); }}/></label>
      <button type="button" aria-label="Undo" title="Undo (Ctrl+Z)" disabled={!past.length || saving} onClick={() => step(past, true)}><Undo2/></button>
      <button type="button" aria-label="Redo" title="Redo (Ctrl+Y)" disabled={!future.length || saving} onClick={() => step(future, false)}><Redo2/></button>
      {navigation && !saving && <EditorNavigation actions={navigation} isDirty={isDirty}/>}
      <button type="button" aria-label="Close schema" title="Close" onClick={close}><X/></button>
    </div>
    <div className="xs-tabs" role="tablist" aria-label="Schema views">
      {tabs.map(([id, label, Icon]) => <button type="button" role="tab" key={id} aria-selected={tab === id} disabled={!text.trim() && id === "test"} title={!text.trim() && id === "test" ? "Add some fields first" : undefined} onClick={() => { if (id === "design" && !text.trim()) { startDesign(); return; } setTab(id); setNaming(undefined); }}><Icon/>{label}</button>)}
      <span/>
      <button type="button" disabled={!model || saving} title={`Create a ${format === "xsd" ? "JSON Schema" : "XSD"} with the same fields. This schema is kept.`} onClick={makeCopy}><RefreshCw/>Convert to {format === "xsd" ? "JSON Schema" : "XSD"}</button>
    </div>
    <div className="xs-main" inert={saving}>
      {tab === "create" && <CreatePane fresh={blank} format={format} setFormat={blank ? changeFormat : undefined} use={create} start={() => startDesign()}/>}
      {tab === "source" && <div className="xs-source">
        <div className="xs-create-bar"><span>Suggestions open while you type, or with Ctrl+Space.</span><button type="button" disabled={!model} onClick={tidy}>Format</button></div>
        <CodeBox label="Schema source" format={format} value={text} onChange={value => { if (blank && value.trim()) setFormat(formatOf(value)); commit(value, true); }} model={model || lastModel(format)} jump={jump} marks={problems.flatMap(item => item.line ? [item.line] : [])}/>
      </div>}
      {tab === "test" && (model ? <TestPane model={model} value={sample} onChange={setSample} check={instance => checkSchema(text, asset, assets, instance)}/> : <Broken/>)}
      {tab === "design" && (!model ? <Broken/> : <div className="xs-design">
        <div className="xs-side" role="group" aria-label="Contents">
          {blank && <div className="xs-switch" role="group" aria-label="Schema format">{(["xsd", "json"] as const).map(item => <button type="button" key={item} aria-pressed={format === item} onClick={() => { if (item !== format) changeFormat(item); }}>{item === "xsd" ? "XSD" : "JSON Schema"}</button>)}</div>}
          <input ref={finder} type="search" aria-label="Find an element or type" placeholder="Find an element or type" value={filter} onChange={event => setFilter(event.target.value)}/>
          <div className="xs-list">
            {groups.map(group => { const items = globals.filter(item => item.group === group && item.name.toLowerCase().includes(wanted)); return items.length > 0 && <div key={group} role="group" aria-label={group}><h3>{group}</h3>
              {items.map(item => <button type="button" key={item.path} aria-pressed={item === shown} title={item.name} onClick={() => { setFocus(item); setPick({ path: item.path, key: "" }); setNaming(undefined); }}>{item.name}</button>)}</div>; })}
            {!globals.some(item => item.name.toLowerCase().includes(wanted)) && <p>{wanted ? "Nothing found." : "Add an element to begin."}</p>}
          </div>
          <div className="xs-new">
            {format === "xsd" && <button type="button" onClick={() => newType("element", "root")}><Plus/> Element</button>}
            <button type="button" title="A structure that several fields can use" onClick={() => newType("type", "NewType")}><Plus/> Type</button>
            <button type="button" title="A value with restrictions that several fields can use" onClick={() => newType("simple", "NewValue")}><Plus/> Value type</button>
          </div>
          {format === "xsd" && <><XsdStructurePicker label="Default structure" text={text} onChange={value => { try { commit(value); } catch (error) { setMessage({ text: said(error) }); } }}/>
            <label>Target namespace<DraftField label="Target namespace" value={model.namespace} placeholder="none" onDone={value => run({ do: "namespace", value })}/></label></>}
        </div>
        <div className="xs-centre">
          <div className="xs-tools" role="toolbar" aria-label="Design tools">
            <div className="xs-switch" role="group" aria-label="View"><button type="button" aria-pressed={view === "diagram"} onClick={() => setView("diagram")}><Network/> Diagram</button><button type="button" aria-pressed={view === "grid"} onClick={() => setView("grid")}><List/> Grid</button></div>
            <button type="button" disabled={!selected} title="Add a field after the selected one (Enter)" onClick={() => selected && add(selected, isGroup(selected.info) ? "inside" : "after")}><Plus/> Field</button>
            <button type="button" disabled={!selected || !selected.info.container} title="Add a field inside the selected one (Insert)" onClick={() => selected && add(selected, "inside")}><Plus/> Inside</button>
            {format === "xsd" && <button type="button" disabled={!selected} title="Add an attribute" onClick={() => selected && add(selected, "inside", "attribute")}><AtSign/> Attribute</button>}
            <button type="button" disabled={!selected || !selected.info.container} title="Add a group where one of several fields is used" onClick={() => selected && add(selected, "inside", "choice")}><GitFork/> Choice</button>
            <span/>
            <button type="button" onClick={() => expand(true)}>Expand all</button><button type="button" onClick={() => expand(false)}>Collapse all</button>
            {view === "diagram" && <div className="xs-switch" role="group" aria-label="Zoom"><button type="button" aria-label="Zoom out" disabled={zoom <= .5} onClick={() => setZoom(value => Math.max(.5, Math.round((value - .1) * 10) / 10))}><Minus/></button>
              <button type="button" title="Back to normal size" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button><button type="button" aria-label="Zoom in" disabled={zoom >= 1.6} onClick={() => setZoom(value => Math.min(1.6, Math.round((value + .1) * 10) / 10))}><Plus/></button></div>}
          </div>
          <div className="xs-canvas" ref={canvas} tabIndex={0} role={view === "diagram" ? "tree" : "group"} aria-label="Schema structure" aria-activedescendant={view === "diagram" && selected ? `xs-${selected.key}` : undefined} onKeyDown={treeKeys}>
            {tree && (view === "diagram" ? <Diagram {...tree}/> : <Grid {...tree}/>)}
            {cut && <p className="xs-note">Only the first parts are shown. Collapse some, or open a type from the list.</p>}
          </div>
        </div>
        {selected && <Properties key={shown?.name} row={selected} model={model} format={format} set={set} name={finishName} run={run} open={openName} remove={remove}/>}
      </div>)}
    </div>
    {listed && problems.length > 0 && <ul className="xs-problems" aria-label="Problems">{problems.map((problem, index) => <li key={index}><button type="button" onClick={() => goTo(problem)}>{problem.line ? <b>Line {problem.line}</b> : null} {problem.message}</button></li>)}</ul>}
    <div className="xs-foot">
      {status && (problems.length ? <button type="button" className="xs-error" aria-expanded={listed} onClick={() => setListed(!listed)}><AlertTriangle/>{status}</button>
        : <span className={checked ? "xs-good" : ""} title={offline ? "Restart MINA Studio to turn on the full check." : undefined}>{checked && <CheckCircle2/>}{status}</span>)}
      <span role="status" className={message?.good ? "xs-good" : "xs-message"} title={message?.text}>{saving ? "Saving…" : message?.text}</span>
      <button type="button" onClick={close}>Cancel</button><button type="button" className="primary" disabled={saving || !text.trim()} title="Save (Ctrl+S)" onClick={save}>Save schema</button>
    </div>
  </div></ModalLayer>;

  function Broken() {
    return <div className="xs-broken"><AlertTriangle/><p>{opening.error}</p>{!text.trim() && <button type="button" className="primary" onClick={() => startDesign()}>Start designing</button>}<button type="button" onClick={() => opening.line ? goTo({ message: "", line: opening.line }) : setTab("source")}>{opening.line ? `Go to line ${opening.line}` : "Open Source"}</button>{past.length > 0 && <button type="button" onClick={() => step(past, true)}>Undo the last change</button>}</div>;
  }
}

/** Suggestions still know the built-in types while the text is not complete. */
const empty: Partial<Record<SchemaFormat, SchemaModel>> = {};
const lastModel = (format: SchemaFormat) => empty[format] ||= openModel(format, format === "xsd" ? '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>' : "{}");
