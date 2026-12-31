import { errorText } from "./apiError";
import { useContext, useEffect, useId, useMemo, useRef, useState, type DragEvent, type KeyboardEvent, type ReactNode } from "react";
import { CircleHelp, Filter, FunctionSquare, GitBranch, Layers, Link2, Repeat, Type, X } from "lucide-react";
import MappingExpressionInput from "./MappingExpressionInput";
import FunctionHelpDialog from "./FunctionHelpDialog";
import { functionSuggestions } from "./functionSuggestions";
import { mapperFunctionCatalog, mapperFunctionCategories } from "./mapper-functions";
import {
  chooseRule, conditionExpression, conditionOperators, describeMapping, functionCall, functionDefaults, functionParameters, ifRule,
  loopRule, missingArguments, parseCondition, previewRule, relativeKey, slotExpression,
  type ConditionPart, type FunctionParameter, type GuidedCondition,
} from "./mappingAssistBuilders";
import { lastRunText, openPlaceholder, previewProperties, previewText, sourceReferences, tryDocument } from "./mappingPreview";
import { validateMapping } from "./mappingValidation";
import { PropertyContext } from "./PropertyField";

// Values typed to try a mapping stay while the Studio is open, so the next field that reads the same source has them.
const triedValues = new Map<string, string>();
// A larger sample is only run on request: the result is calculated while typing.
const AUTOMATIC_SAMPLE = 200_000;

// Reads the current loop item (focus paths and loop functions).
const loopFocusPattern = /(?:^|[^\w.$])(?:\.\.?\/|current\(\)|current-group\(\)|current-grouping-key\(\)|current-element\(\)|parent-item\(\)|position\(\))/;

export type AssistSource = { expression: string; label: string; type?: string; repeating?: boolean; group?: boolean };
export type AssistChange =
  | { kind: "expression"; value: string }
  | { kind: "constant"; value: any }
  | { kind: "rule"; value: any }
  | { kind: "structure"; source: string }
  | { kind: "clear" };
type Action = "map" | "fixed" | "if" | "choose" | "repeat" | "group" | "function";

export type MappingAssistProps = {
  label: string; type?: string; repeating?: boolean; structural?: boolean; required?: boolean; duplicateRoot?: boolean;
  value: any; paths: string[]; sources: AssistSource[]; customFunctions?: Array<{ name: string; parameters: string[]; description?: string }>;
  /** Names the task input is read by, to start its values from the last run. */
  inputRoots?: string[];
  sample?: string; autoMapsChildren?: boolean; apply: (change: AssistChange) => void; onClose: () => void;
};

const actionInfo: Record<Action, { label: string; icon: ReactNode; summary: string }> = {
  map: { label: "Map a field", icon: <Link2 aria-hidden="true"/>, summary: "Copy a value from the source data." },
  fixed: { label: "Fixed value", icon: <Type aria-hidden="true"/>, summary: "Always write the same value." },
  if: { label: "Only if…", icon: <Filter aria-hidden="true"/>, summary: "Write the value only when a condition is true. Otherwise the field is left out." },
  choose: { label: "If / else", icon: <GitBranch aria-hidden="true"/>, summary: "Pick one of several values: the first true condition wins, else the Otherwise value." },
  repeat: { label: "Repeat for each…", icon: <Repeat aria-hidden="true"/>, summary: "Create one target item for every item of a repeating source." },
  group: { label: "Group…", icon: <Layers aria-hidden="true"/>, summary: "Create one target item per group of source items with the same key." },
  function: { label: "Use a function…", icon: <FunctionSquare aria-hidden="true"/>, summary: "Transform values with a built-in or project function." },
};

const statementOf = (value: any) => value && typeof value === "object" ? value.$rule || value.operator : undefined;
const plainSource = (value: any): string => {
  if (value === undefined || value === null) return "";
  if (typeof value !== "object") return typeof value === "string" ? value : JSON.stringify(value);
  if (value.constant !== undefined) return JSON.stringify(value.constant);
  const statement = statementOf(value);
  if (statement === "choose") return "";
  const source = value.select ?? value.source ?? "";
  return typeof source === "string" ? source : JSON.stringify(source);
};
const dropped = (event: DragEvent) => {
  const value = event.dataTransfer.getData("expression");
  if (value.startsWith("__mina_constant__:")) return value.slice("__mina_constant__:".length);
  return value;
};

/** An expression slot that accepts typing, completion and dropped data fields. */
function Slot({ label, value, onChange, paths, placeholder }: { label: string; value: string; onChange: (value: string) => void; paths: string[]; placeholder?: string }) {
  const [over, setOver] = useState(false);
  return <div className={`mapping-assist-slot ${over ? "drop-over" : ""}`} title={placeholder || "Type, pick from the list, or drop a field from Data"}
    onDragOver={event => { event.preventDefault(); event.stopPropagation(); event.dataTransfer.dropEffect = "copy"; setOver(true); }}
    onDragLeave={() => setOver(false)}
    onDrop={event => { event.preventDefault(); event.stopPropagation(); setOver(false); const next = dropped(event); if (next) onChange(next); }}>
    <MappingExpressionInput label={label} value={value} paths={paths} onChange={onChange} onCommit={() => true} placeholder={placeholder || "Type, pick, or drop a field"}/>
  </div>;
}

function ConditionEditor({ value, onChange, paths, label }: { value: string; onChange: (value: string) => void; paths: string[]; label: string }) {
  const parsed = useMemo(() => parseCondition(value, paths), []); // eslint-disable-line react-hooks/exhaustive-deps
  const [guided, setGuided] = useState<GuidedCondition | null>(parsed);
  const [raw, setRaw] = useState(!parsed);
  const update = (next: GuidedCondition) => { setGuided(next); onChange(conditionExpression(next, paths)); };
  const patch = (index: number, change: Partial<ConditionPart>) => guided && update({ ...guided, parts: guided.parts.map((part, current) => current === index ? { ...part, ...change } : part) });
  const toGuided = () => {
    const next = parseCondition(value, paths);
    if (next) { setGuided(next); setRaw(false); }
  };
  if (raw || !guided) return <div className="mapping-assist-condition">
    <Slot label={`${label} expression`} value={value} onChange={onChange} paths={paths}/>
    <div className="mapping-assist-row-actions">
      <button type="button" onClick={toGuided} disabled={!parseCondition(value)} title={parseCondition(value) ? undefined : "This expression uses syntax the guided builder cannot show. Clear it to start again."}>Use guided builder</button>
      <button type="button" onClick={() => { const next = { parts: [{ field: "", operator: "equals" as const, value: "" }], join: "and" as const }; setGuided(next); setRaw(false); onChange(""); }}>Start over</button>
    </div>
  </div>;
  return <div className="mapping-assist-condition" role="group" aria-label={label}>
    {guided.parts.map((part, index) => {
      const operator = conditionOperators.find(item => item.id === part.operator)!;
      const name = guided.parts.length > 1 ? `${label}, part ${index + 1}` : label;
      return <div className="mapping-assist-condition-part" key={index}>
        {index > 0 && <span className="mapping-assist-join">{guided.join === "and" ? "and" : "or"}</span>}
        <Slot label={`${name} field`} value={part.field} paths={paths} onChange={field => patch(index, { field })} placeholder="Field to test (drop or type)"/>
        <select aria-label={`${name} operator`} value={part.operator} onChange={event => patch(index, { operator: event.target.value as ConditionPart["operator"] })}>
          {conditionOperators.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
        {operator.needsValue ? <Slot label={`${name} value`} value={part.value} paths={paths} onChange={next => patch(index, { value: next })} placeholder={operator.hint || "Value or field"}/> : <span/>}
        <button type="button" className="mapping-assist-icon" aria-label={`Remove ${name.toLowerCase()}`} disabled={guided.parts.length < 2}
          onClick={() => update({ ...guided, parts: guided.parts.filter((_, current) => current !== index) })}><X aria-hidden="true"/></button>
      </div>;
    })}
    <div className="mapping-assist-row-actions">
      <button type="button" disabled={guided.parts.length >= 12} onClick={() => update({ ...guided, parts: [...guided.parts, { field: "", operator: "equals", value: "" }] })}>+ Add condition</button>
      {guided.parts.length > 1 && <label>Match<select value={guided.join} onChange={event => update({ ...guided, join: event.target.value as GuidedCondition["join"] })}>
        <option value="and">all conditions (and)</option><option value="or">any condition (or)</option></select></label>}
      <button type="button" onClick={() => setRaw(true)}>Edit as expression</button>
    </div>
  </div>;
}

function SourceList({ sources, choose, selected, empty, label }: { sources: AssistSource[]; choose: (expression: string) => void; selected?: string; empty: string; label: string }) {
  const [query, setQuery] = useState("");
  const text = query.trim().toLowerCase();
  const visible = sources.filter(source => !text || `${source.label} ${source.expression}`.toLowerCase().includes(text)).slice(0, 80);
  return <div className="mapping-assist-sources">
    <input type="search" aria-label={`Search ${label}`} placeholder={`Search ${label}…`} value={query} onChange={event => setQuery(event.target.value)}/>
    <div role="listbox" aria-label={label} className="mapping-assist-source-list">
      {visible.map(source => <button type="button" role="option" aria-selected={selected === source.expression} key={source.expression}
        className={selected === source.expression ? "selected" : ""} onClick={() => choose(source.expression)}>
        <b>{source.label.split(".").pop()}</b><small>{source.expression}</small>{source.type && <code>{source.type}{source.repeating && !/\[\]|array/i.test(source.type) ? "[]" : ""}</code>}
      </button>)}
      {!visible.length && <p>{empty}</p>}
    </div>
  </div>;
}

function FunctionPicker({ initial, paths, customFunctions, setResult }: {
  initial: string; paths: string[]; customFunctions: MappingAssistProps["customFunctions"];
  setResult: (expression: string, missing: string[]) => void;
}) {
  const [query, setQuery] = useState(""), [category, setCategory] = useState("All");
  const [selected, setSelected] = useState<string>("");
  const [args, setArgs] = useState<string[]>([]);
  const [help, setHelp] = useState(false);
  const definitions = useMemo(() => [
    ...(customFunctions || []).map(fn => ({ name: `custom:${fn.name}`, category: "Project", signature: `custom:${fn.name}(${fn.parameters.join(", ")})`,
      description: fn.description || "Project function.", template: `custom:${fn.name}(${fn.parameters.map(() => "").join(", ")})` })),
    ...mapperFunctionCatalog,
  ], [customFunctions]);
  const text = query.trim().toLowerCase();
  const visible = definitions.filter(fn => (category === "All" || fn.category === category) &&
    (!text || `${fn.name} ${fn.signature} ${fn.description}`.toLowerCase().includes(text))).slice(0, 120);
  const definition = definitions.find(fn => fn.name === selected);
  const parameters: FunctionParameter[] = useMemo(() => definition ? functionParameters(definition.signature) : [], [definition]);
  const pick = (name: string) => {
    const next = definitions.find(fn => fn.name === name);
    if (!next) return;
    const params = functionParameters(next.signature), defaults = functionDefaults(next.template);
    const values = params.filter(param => !param.variadic).map((_, index) => defaults[index] ?? "");
    if (params.length && initial) values[0] = initial;
    setSelected(name); setArgs(values);
  };
  const expressions = args.map(arg => slotExpression(arg, { paths }));
  useEffect(() => {
    if (!definition) { setResult("", ["function"]); return; }
    setResult(functionCall(definition.name, expressions, parameters), missingArguments(expressions, parameters));
  }, [definition, args.join("\u0000"), parameters]); // eslint-disable-line react-hooks/exhaustive-deps
  const variadic = parameters.some(param => param.variadic);
  const catalogDefinition = mapperFunctionCatalog.find(fn => fn.name === selected);
  return <div className="mapping-assist-functions">
    <div className="mapping-assist-function-search">
      <input type="search" aria-label="Search functions" placeholder="Search functions, e.g. date, trim, round…" value={query} onChange={event => setQuery(event.target.value)}/>
      <select aria-label="Function category" value={category} onChange={event => setCategory(event.target.value)}>
        {["All", ...(customFunctions?.length ? ["Project"] : []), ...mapperFunctionCategories].map(name => <option key={name}>{name}</option>)}
      </select>
    </div>
    <div className="mapping-assist-function-body">
      <div role="listbox" aria-label="Functions" className="mapping-assist-function-list">
        {visible.map(fn => <button type="button" role="option" aria-selected={selected === fn.name} key={fn.name} className={selected === fn.name ? "selected" : ""}
          onClick={() => pick(fn.name)} title={fn.description}><b>{fn.name}</b><small>{fn.description}</small></button>)}
        {!visible.length && <p>No function matches this search.</p>}
      </div>
      <div className="mapping-assist-function-detail">
        {definition ? <>
          <header><code>{definition.signature}</code>{catalogDefinition && <button type="button" className="mapping-assist-icon" aria-label={`Help for ${definition.name}`} title="Examples and a try-it panel" onClick={() => setHelp(true)}><CircleHelp aria-hidden="true"/></button>}</header>
          <p>{definition.description}</p>
          {parameters.length === 0 && <p className="mapping-assist-note">This function takes no arguments.</p>}
          {args.map((arg, index) => {
            const parameter = parameters[index] || parameters[parameters.length - 1];
            return <label key={index} className="mapping-assist-argument"><span>{parameter?.name || `argument ${index + 1}`}{parameter?.optional ? " (optional)" : ""}</span>
              <Slot label={`${definition.name} ${parameter?.name || index + 1}`} value={arg} paths={paths} onChange={value => setArgs(args.map((current, i) => i === index ? value : current))}/></label>;
          })}
          {variadic && <button type="button" disabled={args.length >= 20} onClick={() => setArgs([...args, ""])}>+ Add another value</button>}
        </> : <p className="mapping-assist-note">Pick a function. Its inputs appear here; drop data fields onto them or type values.</p>}
      </div>
    </div>
    {help && catalogDefinition && <FunctionHelpDialog {...catalogDefinition} onClose={() => setHelp(false)}/>}
  </div>;
}

export default function MappingAssist(props: MappingAssistProps) {
  const { label, type = "any", repeating, structural, required, duplicateRoot, value, paths, sources, apply, onClose, sample, autoMapsChildren = true } = props;
  const headingId = useId();
  const root = useRef<HTMLElement>(null);
  const statement = statementOf(value);
  const leaf = !structural;
  const available: Record<Action, string> = {
    map: "",
    fixed: leaf ? "" : "Fixed values apply to single fields. Expand this structure and set its child fields.",
    if: !leaf ? "Apply conditions to the child fields of this structure." : duplicateRoot ? "Apply conditions to child mappings within a duplicate." : required ? "This field is required, so it cannot be left out. Use If / else with an Otherwise value." : "",
    choose: !leaf ? "Apply conditions to the child fields of this structure." : duplicateRoot ? "Apply conditions to child mappings within a duplicate." : "",
    repeat: repeating || structural || statement === "for-each" ? "" : "This field holds a single value. Repeat for each applies to repeating fields (marked * or +).",
    group: repeating || structural || statement === "for-each-group" ? "" : "This field holds a single value. Grouping applies to repeating fields (marked * or +).",
    function: leaf ? "" : "Functions apply to single fields. Use them on child fields of this structure.",
  };
  const initialAction: Action = statement === "if" ? "if" : statement === "choose" || statement === "when-otherwise" ? "choose"
    : statement === "for-each" ? "repeat" : statement === "for-each-group" ? "group"
    : value && typeof value === "object" && value.constant !== undefined ? "fixed"
    : repeating && structural ? "repeat" : "map";
  const [action, setAction] = useState<Action>(available[initialAction] ? "map" : initialAction);
  const current = plainSource(value);
  const fieldSources = useMemo(() => sources.filter(source => !source.group), [sources]);
  const structureSources = useMemo(() => sources.filter(source => source.group && !!source.repeating === !!repeating), [sources, repeating]);
  const repeatingSources = useMemo(() => sources.filter(source => source.repeating), [sources]);

  // Per-action drafts survive switching between actions.
  const [mapValue, setMapValue] = useState(statement ? (["for-each", "for-each-group", "choose"].includes(statement) ? "" : current) : current);
  const [structureSource, setStructureSource] = useState("");
  const [fixed, setFixed] = useState(value && typeof value === "object" && value.constant !== undefined
    ? (typeof value.constant === "string" ? value.constant : JSON.stringify(value.constant))
    : typeof value === "string" && /^"(?:[^"\\]|\\.)*"$/.test(value) ? JSON.parse(value) : "");
  const [condition, setCondition] = useState(statement === "if" || statement === "when-otherwise" ? value.condition || "" : "");
  const [ifValue, setIfValue] = useState(statement === "choose" ? "" : current);
  const [branches, setBranches] = useState<Array<{ condition: string; value: string; id: number }>>(() => {
    const whens = statement === "choose" ? value.whens || (() => { try { return JSON.parse(value.source || "[]"); } catch { return []; } })()
      : statement === "when-otherwise" ? [{ condition: value.condition, source: value.source }] : [];
    return whens.length ? whens.map((branch: any, index: number) => ({ condition: branch.condition || "", value: plainSource(branch.source), id: index }))
      : [{ condition: statement === "if" ? value.condition || "" : "", value: current, id: 0 }];
  });
  const [otherwise, setOtherwise] = useState(statement === "choose" || statement === "when-otherwise" ? plainSource(value.otherwise) : "");
  const [loopSource, setLoopSource] = useState(statement === "for-each" || statement === "for-each-group" ? current : "");
  const [groupBy, setGroupBy] = useState(statement === "for-each-group" ? value.groupBy || "" : "");
  const [sortBy, setSortBy] = useState(statement === "for-each" || statement === "for-each-group" ? value.sortBy || "" : "");
  const [sortOrder, setSortOrder] = useState(value?.sortOrder || "ascending");
  const [fn, setFn] = useState<{ expression: string; missing: string[] }>({ expression: "", missing: ["function"] });
  const [preview, setPreview] = useState<{ key: string; text?: string; kind?: string; error?: string } | null>(null);
  const [tried, setTried] = useState<Record<string, string>>({});
  const project = useContext(PropertyContext);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => { root.current?.scrollIntoView({ block: "nearest" }); root.current?.querySelector<HTMLElement>("[role=tab][aria-selected=true]")?.focus({ preventScroll: true }); }, []);

  const constantValue = () => {
    const text = String(fixed);
    if (/^(?:number|integer|int|long|short|byte|decimal|double|float)$/i.test(type.replace(/^xs[d]?:/, "")) && text.trim() && Number.isFinite(Number(text))) return Number(text);
    if (/^(?:xs[d]?:)?boolean$/i.test(type) && /^(true|false)$/.test(text.trim())) return text.trim() === "true";
    return text;
  };
  const childFields = (source: string) => {
    const base = source.replace(/^\$\{|\}$/g, "");
    return sources.filter(item => !item.group && item.expression.startsWith("${" + base + ".")).map(item => ({ ...item, key: relativeKey(source, item.expression) }));
  };
  const loopChildren = useMemo(() => loopSource ? childFields(loopSource) : [], [loopSource, sources]); // eslint-disable-line react-hooks/exhaustive-deps

  const result = (): { change?: AssistChange; error?: string; expression?: string } => {
    if (action === "map") {
      if (structural && !statement) {
        if (!structureSource) return { error: "Pick the source structure whose matching child fields should be mapped." };
        return { change: { kind: "structure", source: structureSource }, expression: `${structureSource} → matching child fields` };
      }
      const expression = slotExpression(mapValue, { paths, type });
      return expression ? { change: { kind: "expression", value: expression }, expression } : { error: "Pick, drop or type the source value." };
    }
    if (action === "fixed") return { change: { kind: "constant", value: constantValue() }, expression: JSON.stringify(constantValue()) };
    if (action === "if") {
      const expression = slotExpression(ifValue, { paths, type });
      if (!condition.trim()) return { error: "Complete the condition." };
      if (!expression) return { error: "Enter the value to write when the condition is true." };
      return { change: { kind: "rule", value: ifRule(condition, expression, value) }, expression: `if ${condition} → ${expression}` };
    }
    if (action === "choose") {
      const whens = branches.map(branch => ({ condition: branch.condition.trim(), value: slotExpression(branch.value, { paths, type }) }));
      if (whens.some(branch => !branch.condition)) return { error: "Complete every condition, or remove the empty one." };
      if (whens.some(branch => !branch.value)) return { error: "Enter a value for every condition." };
      const fallback = slotExpression(otherwise, { paths, type });
      return { change: { kind: "rule", value: chooseRule(whens, fallback || undefined, value) },
        expression: whens.map((branch, index) => `${index ? "else if" : "if"} ${branch.condition} → ${branch.value}`).join("\n") + (fallback ? `\notherwise → ${fallback}` : "\notherwise → (leave field out)") };
    }
    if (action === "repeat" || action === "group") {
      const source = slotExpression(loopSource, { paths });
      if (!source) return { error: "Pick the repeating source to loop over." };
      const kind = action === "group" ? "for-each-group" : "for-each";
      const key = relativeKey(source, groupBy);
      if (kind === "for-each-group" && !key) return { error: "Pick the field that groups the items." };
      const sortKey = relativeKey(source, sortBy);
      const rule = loopRule(kind, source, { groupBy: key, sortBy: sortKey, sortOrder }, value);
      return { change: { kind: "rule", value: rule }, expression: `${kind} ${source}${kind === "for-each-group" ? ` group by ${key}` : ""}${sortKey ? ` sort by ${sortKey} ${sortOrder}` : ""}` };
    }
    if (!fn.expression) return { error: "Pick a function." };
    if (fn.missing.length) return { error: `Fill in: ${fn.missing.join(", ")}.`, expression: fn.expression };
    return { change: { kind: "expression", value: fn.expression }, expression: fn.expression };
  };
  const outcome = result();
  const commit = () => { if (outcome.change) { apply(outcome.change); onClose(); } };
  const loop = action === "repeat" || action === "group";
  const sampled = sample !== undefined && sample.trim() !== "";
  const rule = outcome.change && (outcome.change.kind === "expression" || outcome.change.kind === "rule") ? previewRule(outcome.change as any, sampled ? type : "any") : undefined;
  const reads = rule && !sampled && !loop ? sourceReferences(rule).slice(0, 12) : [];
  const typeOf = (path: string) => sources.find(source => source.expression === "${" + path + "}")?.type;
  const triedText = (path: string) => tried[path] ?? triedValues.get(path) ?? lastRunText(path, project.lastInput, props.inputRoots || []);
  // Either the reason there is no result yet, or the request that calculates it.
  const plan = (): { hint?: string; literal?: string; url?: string; body?: string } => {
    if (!rule || loop && !sampled) return {};
    const expression = outcome.change!.kind === "expression" ? String(outcome.change!.value) : "";
    if (!loop && loopFocusPattern.test(outcome.expression || "")) return { hint: "This value reads the current loop item, so it only has a value inside its loop. Use Map & Test or Debug to see it for each item." };
    if (/^"(?:[^"\\]|\\.)*"$/.test(expression)) {
      const typedText = mapValue.trim();
      const named = action === "map" && /^[\w:-]+$/.test(typedText) && functionSuggestions(typedText, { functions: project.functions }).length > 0;
      return { literal: JSON.parse(expression), hint: named ? "This is saved as text. To use a function, pick it from the list." : undefined };
    }
    const placeholder = openPlaceholder(expression);
    if (placeholder) return { hint: `Replace ${placeholder} with a field or a value.` };
    const problem = expression && validateMapping(expression, "any", paths);
    if (problem) return { hint: problem };
    const needed = previewProperties(rule, project.properties);
    if (needed.secret.length) return { hint: `Reads the password property ${needed.secret.join(", ")}, so the result is not shown.` };
    if (needed.missing.length) return { hint: `No property named ${needed.missing.join(", ")} in ${project.environment ? `the ${project.environment} environment` : "this environment"}.` };
    if (sampled) return { url: "/api/mapper/test", body: JSON.stringify({ ...(sample!.trimStart().startsWith("<") ? { input: sample!.trimStart() } : { inputJson: sample }), properties: needed.used,
      mappings: [rule], options: { onMappingError: "fail", customFunctions: props.customFunctions || [] } }) };
    const filled = reads.map(path => ({ path, type: typeOf(path), text: triedText(path) })).filter(item => item.text !== "");
    if (reads.length && !filled.length) return { hint: `Enter a value for ${reads.join(", ")} under Try with to see the result.` };
    return { url: "/api/mapper/evaluate", body: JSON.stringify({ rule, document: tryDocument(filled), properties: needed.used, customFunctions: props.customFunctions || [] }) };
  };
  const planned = plan();
  const evaluationKey = planned.body || "";
  const evaluate = async (url: string, body: string) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    try {
      const response = await fetch(url, { method: "POST", signal: controller.signal, headers: { "content-type": "application/json" }, body });
      const output = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(errorText(output, "The value could not be calculated.").replace(/^Mapping failed: (?:value: )?/, ""));
      if (controller.signal.aborted) return;
      const present = sampled ? !!output.output && typeof output.output === "object" && "value" in output.output : output.present;
      const mapped = sampled ? output.output?.value : output.value;
      setPreview({ key: body, ...(!present ? { text: loop ? "No items for this sample." : "No value: the field is left out." }
        : loop && Array.isArray(mapped) ? { text: `${mapped.length} ${action === "group" ? "group" : "item"}${mapped.length === 1 ? "" : "s"}${action === "group" ? `: ${mapped.map(key => JSON.stringify(key)).join(", ")}` : ""}` }
        : previewText(mapped)) });
    } catch (error) {
      if (!controller.signal.aborted) setPreview({ key: body, error: error instanceof Error ? error.message : String(error) });
    }
  };
  const automatic = !!planned.url && (!sampled || sample!.length <= AUTOMATIC_SAMPLE);
  useEffect(() => {
    request.current?.abort();
    if (!automatic || !planned.url || !evaluationKey) return;
    const url = planned.url, timer = setTimeout(() => void evaluate(url, evaluationKey), 300);
    return () => clearTimeout(timer);
  }, [evaluationKey, automatic]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = preview && preview.key === evaluationKey ? preview : null;
  const actions = Object.keys(actionInfo) as Action[];
  const tabKey = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const enabled = actions.filter(item => !available[item]);
    const index = enabled.indexOf(action);
    const next = event.key === "Home" ? enabled[0] : event.key === "End" ? enabled[enabled.length - 1]
      : enabled[(index + (event.key === "ArrowRight" ? 1 : enabled.length - 1)) % enabled.length];
    setAction(next);
    requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`[data-action="${next}"]`)?.focus());
  };

  return <section ref={root} className="mapping-assist" role="region" aria-labelledby={headingId}
    onClick={event => event.stopPropagation()} onContextMenu={event => event.stopPropagation()}
    onKeyDownCapture={event => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); event.stopPropagation(); commit(); }
    }}
    onKeyDown={event => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault(); event.stopPropagation();
      // Esc in a text field only leaves the field, so a dismissed completion list never discards the draft.
      if ((event.target as HTMLElement).closest("input, textarea")) root.current?.querySelector<HTMLElement>("[role=tab][aria-selected=true]")?.focus();
      else onClose();
    }}>
    <header>
      <span><b id={headingId}>Mapping assistant · {label}</b><small>{type}{repeating ? " · repeating" : ""}{required ? " · required" : ""} · Now: {describeMapping(value)}</small></span>
      <button type="button" className="mapping-assist-icon" aria-label="Close mapping assistant" title="Close (Esc)" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <div className="mapping-assist-tabs" role="tablist" aria-label="What should this field do?">
      {actions.map(item => <button type="button" role="tab" key={item} data-action={item} aria-selected={action === item} tabIndex={action === item ? 0 : -1}
        disabled={!!available[item]} title={available[item] || actionInfo[item].summary} onKeyDown={tabKey} onClick={() => setAction(item)}>
        {actionInfo[item].icon}<span>{actionInfo[item].label}</span>
      </button>)}
    </div>
    <div className="mapping-assist-body" role="tabpanel" aria-label={actionInfo[action].label}>
      <p className="mapping-assist-note">{actionInfo[action].summary}</p>
      {action === "map" && (structural && !statement
        ? <SourceList label="source structures" sources={structureSources} selected={structureSource} choose={setStructureSource}
            empty={repeating ? "No repeating source structure is available. Use Repeat for each instead." : "No source structure is available."}/>
        : <>
          <label className="mapping-assist-field"><span>Source value</span><Slot label="Source value" value={mapValue} onChange={setMapValue} paths={paths} placeholder="Drop a field here, pick one below, or type"/></label>
          <SourceList label="source fields" sources={fieldSources} selected={mapValue} choose={setMapValue} empty="No source field matches."/>
        </>)}
      {action === "fixed" && <label className="mapping-assist-field"><span>Value ({type})</span>
        <input aria-label="Fixed value" value={fixed} onChange={event => setFixed(event.target.value)} placeholder={/bool/i.test(type) ? "true or false" : /int|num|dec|double|float|long/i.test(type) ? "0" : "Text"}/></label>}
      {action === "if" && <>
        <div className="mapping-assist-field"><span>Only when</span><ConditionEditor label="Condition" value={condition} onChange={setCondition} paths={paths}/></div>
        <label className="mapping-assist-field"><span>Then write</span><Slot label="Value when true" value={ifValue} onChange={setIfValue} paths={paths}/></label>
      </>}
      {action === "choose" && <>
        {branches.map((branch, index) => <fieldset key={branch.id} className="mapping-assist-branch">
          <legend>{index === 0 ? "If" : "Else if"}</legend>
          <ConditionEditor label={`Condition ${index + 1}`} value={branch.condition} paths={paths}
            onChange={next => setBranches(items => items.map(item => item.id === branch.id ? { ...item, condition: next } : item))}/>
          <label className="mapping-assist-field"><span>Write</span><Slot label={`Value ${index + 1}`} value={branch.value} paths={paths}
            onChange={next => setBranches(items => items.map(item => item.id === branch.id ? { ...item, value: next } : item))}/></label>
          <button type="button" disabled={branches.length < 2} onClick={() => setBranches(items => items.filter(item => item.id !== branch.id))}>Remove this condition</button>
        </fieldset>)}
        <button type="button" disabled={branches.length >= 50} onClick={() => setBranches(items => [...items, { condition: "", value: "", id: Math.max(...items.map(item => item.id)) + 1 }])}>+ Add another condition</button>
        <fieldset className="mapping-assist-branch"><legend>Otherwise</legend>
          <label className="mapping-assist-field"><span>Write</span><Slot label="Otherwise value" value={otherwise} onChange={setOtherwise} paths={paths} placeholder="Leave empty to leave the field out"/></label>
        </fieldset>
      </>}
      {(action === "repeat" || action === "group") && <>
        <label className="mapping-assist-field"><span>For each item in</span><Slot label="Repeating source" value={loopSource} onChange={setLoopSource} paths={paths} placeholder="Drop a repeating field or pick one below"/></label>
        <SourceList label="repeating sources" sources={repeatingSources} selected={loopSource} choose={setLoopSource} empty="No repeating source field (marked [] or array) is available."/>
        {action === "group" && <label className="mapping-assist-field"><span>Group items by</span>
          <select aria-label="Group items by" value={groupBy} onChange={event => setGroupBy(event.target.value)}>
            <option value="">Choose a field…</option>
            {loopChildren.map(child => <option key={child.expression} value={child.key}>{child.key}</option>)}
            {groupBy && !loopChildren.some(child => child.key === groupBy) && <option value={groupBy}>{groupBy}</option>}
          </select></label>}
        <div className="mapping-assist-field mapping-assist-sort"><span>Sort by (optional)</span>
          <select aria-label="Sort by" value={sortBy} onChange={event => setSortBy(event.target.value)}>
            <option value="">Keep source order</option>
            {loopChildren.map(child => <option key={child.expression} value={child.key}>{child.key}</option>)}
            {sortBy && !loopChildren.some(child => child.key === sortBy) && <option value={sortBy}>{sortBy}</option>}
          </select>
          <select aria-label="Sort order" value={sortOrder} disabled={!sortBy} onChange={event => setSortOrder(event.target.value)}>
            <option value="ascending">A → Z, 0 → 9</option><option value="descending">Z → A, 9 → 0</option>
          </select>
        </div>
        <p className="mapping-assist-note">{autoMapsChildren ? "Child fields whose names match are mapped automatically. " : "Then map each child field, for example by dragging fields of the repeating source onto them. "}Inside the loop, fields of the current item map once per item. Use the right-click menu for loop variables.</p>
      </>}
      {action === "function" && <FunctionPicker initial={current} paths={paths} customFunctions={props.customFunctions}
        setResult={(expression, missing) => setFn(previous => previous.expression === expression && previous.missing.join() === missing.join() ? previous : { expression, missing })}/>}
      {reads.length > 0 && <fieldset className="mapping-assist-try"><legend>Try with</legend>
        {reads.map(path => <label key={path}><span title={path}>{path === "last" ? "Previous output (XML)" : path}</span>
          <input aria-label={`Value of ${path} to try`} value={triedText(path)} placeholder={typeOf(path) || "Value"} spellCheck={false}
            onChange={event => { const text = event.target.value; triedValues.set(path, text); setTried(values => ({ ...values, [path]: text })); }}/></label>)}
        <small>Only used to show the result here. The mapping is not changed.</small></fieldset>}
    </div>
    <footer>
      <div className="mapping-assist-preview" aria-live="polite">
        {(planned.literal !== undefined || planned.url) && <div className={`mapping-assist-test ${shown?.error ? "error" : ""}`} role="status">
          <small>Result{planned.literal !== undefined ? " · text" : shown?.kind ? ` · ${shown.kind}` : ""}</small>
          {planned.literal !== undefined ? <pre>{planned.literal || "(empty)"}</pre>
            : shown ? shown.error ? <p>{shown.error}</p> : <pre>{shown.text}</pre>
            : <p>{automatic ? "Calculating…" : "Select Test with sample data to calculate it."}</p>}</div>}
        {outcome.expression && <><small>Mapping</small><code>{outcome.expression}</code></>}
        {(outcome.error || planned.hint) && <small className="mapping-assist-hint">{outcome.error || planned.hint}</small>}
      </div>
      <div className="mapping-assist-actions">
        <button type="button" className="danger" disabled={value === undefined || value === null || value === ""} title="Remove this mapping" onClick={() => { apply({ kind: "clear" }); onClose(); }}>Clear</button>
        {sampled && <button type="button" disabled={!planned.url} onClick={() => { setPreview(null); void evaluate(planned.url!, evaluationKey); }}
          title="Run only this field against the DataCompose test data">Test with sample data</button>}
        <button type="button" onClick={onClose}>Cancel</button>
        <button type="button" className="primary" disabled={!outcome.change} title="Apply (Ctrl+Enter)" onClick={commit}>Apply</button>
      </div>
    </footer>
  </section>;
}
