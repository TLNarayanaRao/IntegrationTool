import { avroMappingSchema, isAvroSchemaAsset, isXsdSchema, projectSchemaContract } from "./schemaAssets";
import XPathFunctionPalette, {XPathFunctionHelp} from "./XPathFunctionPalette";
import FunctionHelpDialog, {ProjectFunctionExample} from "./FunctionHelpDialog";
import {bundledXPathFunctions, designerXPathFunctions} from "./xpathPalette";
import XsdStructurePicker from "./XsdStructurePicker";
import {selectXsdStructure, selectedSchemaText} from "./xsdSelection";
import ModalLayer from "./ModalLayer";
import { editMapperXsd } from "./mapperXsd";
import EndpointSchemaPicker, { savedSchemaChoice, schemaChoiceName } from "./EndpointSchemaPicker";
import HttpContentTypePicker, { HttpContentTypeCheckboxes, savedContentTypes } from "./HttpContentTypePicker";
import HttpRequestParameters, { type RequestParameter } from "./HttpRequestParameters";
import SharedConnectionSelect, { type SharedConnection } from "./SharedConnectionSelect";
import type { SharedVariable, TaskVariable } from "./TaskVariablesDialog";
import { PropertiesIcon, SharedVariableIcon, TaskVariableIcon } from "./VariableIcons";
import { synchronousGroupDataEdges } from "./groupDesigner";
import { bindSharedVariableConfig, isSharedVariableActivity, legacySharedVariableScope, literalVariableBinding, sharedVariableForConfig, sharedVariableKey } from "./sharedVariableResources";
import { CallTaskRoutingEditor, CatchAIEditor, SchedulerEditor, ScriptTransformScriptEditor, ScriptTransformTestEditor, TransformPoliciesEditor } from "./ActivityPanels";
import React, { Suspense, lazy, useEffect, useId, useMemo, useRef, useState } from "react";
const TransformMapTestEditor = lazy(() => import("./TransformMapTestEditor"));
const ActivityDocumentation = lazy(() => import("./ActivityDocumentationTab"));
import { MappingAssistPanel, MappingAssistTrigger, mappingAssistSources, type AssistChange } from "./MappingAssistSlot";
import { MappingHistoryButtons, useMappingHistory } from "./mappingHistory";
import { createPortal } from "react-dom";
import ViewportMenu from "./ViewportMenu";
import {
  ArrowRight,
  ExternalLink,
  CheckCircle2,
  Database,
  FlaskConical,
  Plus,
  Pencil,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  WandSparkles,
  X,
} from "lucide-react";
import MapperStudio from "./MapperStudio";
import MappingExpressionInput from "./MappingExpressionInput";
import {mappingSchemaDefinition} from "./mapperSchemaSample";
import {activeDataComposeRules, dataComposeRuleList, activityMappingRules, activityMappingsFromRules, autoMapLoopChildren, emptyRepeatOccurrence, mapActivityRepeatingDrop, mapComplexSubtree, mapRepeatingDrop, remainingComplexFields, relativeLoopExpression, expandLoopExpression, removeRepeatOccurrence, removeMappingSubtree, XML_ORDER_FIELD, type ComplexDropReport, type RepeatingDropMode, type XmlChoice} from "./mapperLoopMappings";
import { hasInputValue, missingRequiredInputs } from "./requiredInputMappings";
import InputTargetSearch, { useInputTargetSearch } from "./InputTargetSearch";
import { removedInputTargetKey, type InputTarget } from "./inputTargetNavigation";
import { isEventActivity } from "./taskEntry";
import { activityGuidance } from "./activityGuidance";
import { integrationToolkitContracts } from "./activities/integrationToolkit";
import { messageStoreContracts } from "./activities/messageStores";
import { activityCircuitDefaults, activityCircuitErrors, supportsActivityCircuit, supportsOutboundRetry } from "./activityResilience";
import { mappingTreeRows, MappingTreeRow } from "./mappingTree";
import { inheritedMapping, mappingOrigin, mappingReferences, mappingSteps, sourceCertainty, taskInputCallers } from "./mappingSourceTrace";
import { ConnectedMappingItem, ExactSourceButton, MappingConnections, usePreciseDrops } from "./MappingConnections";
import { markOpenPaths, openPathsOf, validateMapping } from "./mappingValidation";
import { booleanFieldValue } from "./fieldDefaults";
import DataNodeIcon from "./DataNodeIcon";
import ActivityIcon from "./ActivityIcon";
import { activityReferenceName, reservedReferenceNames, newStudioId, resolveWorkspaceSubtask } from "./studioObjectName";
import { functionExpression, mapperFunctionCatalog, mapperFunctionCategories } from "./mapper-functions";
import {useLookups} from "./LookupResources";
const Braces = DataNodeIcon;

export { activityReferenceName };

type Field = {
  key: string;
  label: string;
  type?:
    | "text"
    | "number"
    | "boolean"
    | "select"
    | "methods"
    | "requestParameters"
    | "textarea"
    | "schema"
    | "dataFormat"
    | "mediaType"
    | "mediaTypes"
    | "resource"
    | "artifact"
    | "idoc"
    | "snowflake_entity"
    | "taskVariable"
    | "task";
  options?: string[];
  resourceType?: string;
  resourceTypes?: string[];
  artifactType?: "java" | "python";
  required?: boolean;
  help?: string;
  propertyBrowse?: boolean;
  /** Key material: bind to a protected property; never an Input mapping or a shown value. */
  secret?: boolean;
  readOnly?: boolean;
  when?: (config: any) => boolean;
};
type DataField = {
  minOccurs?: string;
  maxOccurs?: string;
  repeating?: boolean;
  validationType?: string;
  xmlNamespace?: string;
  xmlName?: string;
  xmlChoices?: readonly XmlChoice[];
  key: string;
  label: string;
  type: string;
  required?: boolean;
  help?: string;
};
type DataTreeRow = DataField & { path: string; name: string; depth: number; group: boolean; explicit: boolean };
type Contract = {
  configuration: Field[];
  input: DataField[];
  output: DataField[];
  errors: { type: string; description: string }[];
};
const f = (
  key: string,
  label: string,
  type: Field["type"] = "text",
  help = "",
): Field => ({ key, label, type, help });
const d = (
  key: string,
  label: string,
  type = "string",
  required = false,
  help = "",
): DataField => ({ key, label, type, required, help });
const commonErrors = [
  {
    type: "CONNECTIVITY",
    description: "The configured shared connection is unavailable.",
  },
  {
    type: "RETRY_EXHAUSTED",
    description: "The reconnection or retry policy was exhausted.",
  },
  {
    type: "VALIDATION",
    description: "Required input or mapped data is invalid.",
  },
];

function httpRequestFields(output = false): DataField[] {
  const root = output ? "RestOutputResponse" : "RestInputRequest";
  const field = (path: string, type = "string", repeating = false) => ({...d(`${root}.${path}`, path.split(".").slice(-1)[0], type), minOccurs:"0", maxOccurs:repeating ? "unbounded" : "1", repeating});
  const mime: DataField[] = [];
  let envelope = "mimeEnvelopeElement";
  // The transport accepts the top envelope plus eight nested envelopes.
  for (let depth = 0; depth <= (output ? 0 : 8); depth++) {
    const part = `${envelope}.mimePart`;
    mime.push(field(envelope, "object"), field(part, "object[]", true), field(`${part}.mimeHeaders`, "object"),
      ...["content-type","content-transfer-encoding","content-id","content-disposition"].map(name => field(`${part}.mimeHeaders.${name}`)),
      field(`${part}.binaryContent`), field(`${part}.textContent`), field(`${part}.fileName`));
    envelope = `${part}.mimeEnvelopeElement`;
  }
  const customHeaders = output ? "Headers.DynamicHeaders" : "CustomHeaders";
  const headers = [field("Headers", "object"),...(output ? ["Allow","Content-Type","Content-Length","Content-Encoding","Date","Location","Set-Cookie","Pragma"] : ["accept","content-type","Accept-Charset","Accept-Encoding","Cookie","pragma"]).map(name => field(`Headers.${name}`, output && ["Allow","Set-Cookie"].includes(name) ? "string[]" : "string", output && ["Allow","Set-Cookie"].includes(name))),
    field(customHeaders, "object[]", true),field(`${customHeaders}.name`),field(`${customHeaders}.value`)];
  return [{...d(root,root,"object",output),minOccurs:output ? "1" : "0",maxOccurs:"1"},...(output ? [field("statusLine","object"),field("statusLine.httpVersion"),field("statusLine.statusCode","integer"),field("statusLine.reasonPhrase"),field("body","any"),field("asciiContent"),field("binaryContent")] : [field("Config","object"),
    field("Config.host"),field("Config.port","integer"),field("Config.scheme"),field("Config.requestURI"),field("Config.Method"),field("Config.RequestBody","any"),field("Config.bodyFormat"),
    field("Config.QueryParameters","object"),field("Config.URIParameters","object"),field("Config.QueryString"),field("Config.FilePath"),
    field("Config.timeout","integer"),field("Config.activityTimeoutSeconds","number"),field("Config.followRedirects","boolean"),field("Config.raiseForStatus","boolean"),
    field("Config.streamRequest","boolean"),field("Config.responseFile"),field("Config.overwriteResponseFile","boolean"),field("Config.responseBodyMode"),
    field("Config.multipartPartHeaders","object"),
    field("Config.callbackUrl"),
    ...["openApiDocument","openApiReferenceDocuments","requestSchema","responseSchema"].map(name => field(`Config.${name}`,"any")),
    ...["openApiBaseUrl","openApiAllowedRefOrigins","operationId"].map(name => field(`Config.${name}`)),
    field("Config.validateRequest","boolean"),field("Config.validateResponse","boolean"),
    ...["requestEntityProcessing","sendBodyMode","successStatusCodes"].map(name => field(`Config.${name}`))]),...headers,...mime];
}

function httpInputMappings(config: any, defaults: Field[] = []): any {
  // Keep configured defaults separate from explicit mappings when editing the request tree.
  if (defaults.length) {
    config = {...config};
    for (const field of defaults) delete config[field.key];
  }
  const customRoot = "RestInputRequest.CustomHeaders";
  const legacyRoot = "RestInputRequest.Headers.DynamicHeaders";
  const saved = Object.entries(config.inputMappings || {});
  const isUnder = (key: string, root: string) => key === root || key.startsWith(`${root}.`);
  const hasCustomHeaders = saved.some(([key]) => isUnder(key, customRoot));
  const mappings = saved.flatMap(([key, value]): [string, unknown][] => {
    if (!isUnder(key, legacyRoot)) return [[key, value]];
    return hasCustomHeaders ? [] : [[customRoot + key.slice(legacyRoot.length), value]];
  });
  const aliases: Record<string,string> = {host:"host",port:"port",scheme:"scheme",url:"requestURI",method:"Method",body:"RequestBody",bodyType:"bodyFormat",query:"QueryParameters",pathParameters:"URIParameters",activityTimeoutSeconds:"activityTimeoutSeconds",followRedirects:"followRedirects",requestEntityProcessing:"requestEntityProcessing",sendBodyMode:"sendBodyMode",successStatusCodes:"successStatusCodes",raiseForStatus:"raiseForStatus",socketTimeoutMs:"timeout"};
  for (const key of ["openApiDocument","openApiBaseUrl","openApiReferenceDocuments","openApiAllowedRefOrigins","operationId","validateRequest","requestSchema","validateResponse","responseSchema"]) aliases[key]=key;
  const convert = (key:string) => key === "headers" || key.startsWith("headers.") ? `RestInputRequest.Headers${key.slice(7)}` : key === "accept" ? "RestInputRequest.Headers.accept" : key === "contentType" ? "RestInputRequest.Headers.content-type" : aliases[key] ? `RestInputRequest.Config.${aliases[key]}` : key;
  const literal = (value:any) => typeof value === "string" && value.startsWith("${") ? value : JSON.stringify(value);
  const result:any = {};
  const standard:Record<string,string>={accept:"accept","content-type":"content-type","accept-charset":"Accept-Charset","accept-encoding":"Accept-Encoding",cookie:"Cookie",pragma:"pragma"};
  const custom = new Map<string,number>();
  let nextIndex=Math.max(-1,...mappings.map(([key])=>Number(key.match(/^RestInputRequest\.CustomHeaders\.(\d+)(?:\.|$)/)?.[1] ?? -1)))+1;
  const header=(name:string,value:any,mapped=false) => {
    const known=standard[name.toLowerCase()];
    if(known) {result[`RestInputRequest.Headers.${known}`]=mapped ? value : literal(value);return;}
    const index=custom.get(name.toLowerCase()) ?? nextIndex++;
    custom.set(name.toLowerCase(),index);
    const prefix=`${customRoot}.${index}`;
    result[prefix]='{}';result[`${prefix}.name`]=JSON.stringify(name);result[`${prefix}.value`]=mapped ? value : literal(value);
  };
  for (const key of [...Object.keys(aliases),"accept","contentType"]) if (config[key] !== undefined) result[convert(key)] = literal(config[key]);
  if(config.headers && typeof config.headers==='object') for(const [name,value] of Object.entries(config.headers)) header(name,value);
  else if(config.headers) result['RestInputRequest.Headers']=literal(config.headers);
  if (config.timeout !== undefined) result["RestInputRequest.Config.timeout"] = typeof config.timeout === 'number' ? String(config.timeout*1000) : `multiply(${literal(config.timeout)}, 1000)`;
  for (const [key,value] of mappings) {
    if(key.startsWith('headers.')) header(key.slice(8),value,true);
    else result[convert(key)] = value;
  }
  return result;
}

function httpRequestOccurrences(fields: DataField[], mappings: any): DataField[] {
  let result=fields;
  const occurrences = new Map<string, Set<string>>();
  for (const key of Object.keys(mappings || {})) {
    const segments = key.split(".");
    for (let i = 1; i < segments.length; i++) {
      if (!/^\d+$/.test(segments[i])) continue;
      const root = segments.slice(0, i).join(".");
      if (root !== "RestInputRequest.CustomHeaders" && root !== "DynamicHTTPHeaders.Headers" &&
          !/^RestInputRequest(?:\.mimeEnvelopeElement\.mimePart(?:\.\d+)?)+$/.test(root)) continue;
      const entries = occurrences.get(root) || new Set<string>();
      entries.add(segments[i]);
      occurrences.set(root, entries);
    }
  }
  if (!occurrences.size) return result;
  const template = [...occurrences.keys()].some(root => root.startsWith("RestInputRequest.")) ? httpRequestFields() : [];
  for (const [root, entries] of [...occurrences].sort(([a], [b]) => a.length - b.length)) {
    const index = result.findIndex(field => field.key === root);
    if (index < 0) continue;
    const indices = [...entries].sort((a,b) => Number(a) - Number(b));
    const canonical = root.replace(/\.\d+(?=\.|$)/g, "");
    const children = (root === "DynamicHTTPHeaders.Headers" ? activityContract({type:"http_response",config:{}}).input : template)
      .filter(field => field.key.startsWith(`${canonical}.`));
    result=result.filter(field => !field.key.startsWith(`${root}.`));
    result=[...result.slice(0,index+1),...indices.flatMap(number => [{...d(`${root}.${number}`,`${root.split('.').slice(-1)[0]} [${Number(number)+1}]`,"object"),minOccurs:"1",maxOccurs:"1"},...children.map(field => ({...field,key:`${root}.${number}${field.key.slice(canonical.length)}`}))]),...result.slice(index+1)];
  }
  return result;
}
export const HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"];
const isMapperActivity = (type: string) => ["mapper", "transform", "ai_transform"].includes(type);
type MappingWhen = { condition: string; source: any };
type StructuredMapping = { $rule: "for-each" | "for-each-group" | "if" | "when-otherwise" | "choose"; source?: any; select?: string; groupBy?: string; condition?: string; otherwise?: any; whens?: MappingWhen[]; duplicateOf?: string };
const mappingSource = (value: any): any => {
  if (value && typeof value === "object" && ("$rule" in value || "operator" in value || ("target" in value && ("source" in value || "constant" in value)))) {
    return value.constant !== undefined ? JSON.stringify(value.constant) : mappingSource(value.select || value.source || "");
  }
  return value;
};

function cardinalitySymbol(field: { type?: string; validationType?: string; repeating?: boolean; required?: boolean; minOccurs?: string; maxOccurs?: string }): string {
  const repeating = field.repeating || field.maxOccurs === 'unbounded' || Number(field.maxOccurs) > 1 || /array|\[\]/i.test(field.validationType || field.type || '');
  const minimum = field.minOccurs != null ? Number(field.minOccurs) : field.required ? 1 : 0;
  return repeating ? minimum > 0 ? '+' : '*' : minimum === 0 ? '?' : '';
}

function defaultGroupedLoopSource(row: MappingTreeRow, rows: MappingTreeRow[]) {
  const insideGroup = rows.some(parent => (parent.kind === 'loop' || parent.duplicateRoot) && parent.key !== row.loopKey
    && (parent.rule?.operator || parent.rule?.$rule) === 'for-each-group' && row.ancestors.includes(parent.key));
  return insideGroup ? 'current-group()' : undefined;
}

function mappingChildOptions(row: MappingTreeRow, rows: MappingTreeRow[], allowCustom: boolean) {
  const loop = ['for-each','for-each-group'].includes(row.rule?.operator);
  if (row.rule?.itemExpression || (!loop && mappingSource(row.rule))) return {};
  const prefix = row.field.path + '.';
  const children = rows.filter(child => child.kind === 'field' && child.occurrenceId === row.occurrenceId && child.field.path.startsWith(prefix));
  return {
    childPaths: children.filter(child => !child.hasChildren && !child.rule).map(child => child.field.path),
    openChildren: allowCustom && (row.field.acceptsCustomChildren ?? (children.every(child => child.rule?.customChild) && /^(?:object|any)(?:\[\])?$/i.test(row.field.type || ''))),
    existingChildren: children.map(child => child.field.path.slice(prefix.length)),
    revealKeys: [...row.ancestors, row.loopKey, `${row.occurrenceId || 'primary'}:${row.field.path}`].filter(Boolean),
  };
}

function MappingContextMenu({ menu, value, close, change, remove, duplicate, addChild, canDuplicate = false, canDelete = !!value }: any) {
  const [whenCount, setWhenCount] = useState<string | null>(null);
  const [tools, setTools] = useState<"sort" | "variables" | "child" | null>(null);
  useEffect(() => { setWhenCount(null); setTools(null); }, [menu]);
  const source = String(mappingSource(value) || "");
  if (!menu) return null;
  const apply = (next: StructuredMapping) => { change(next); close(); };
  const loop = menu.visualTools !== false && ['for-each', 'for-each-group'].includes(value?.$rule || value?.operator);
  if (tools) return <MappingToolsDialog mode={tools} menu={menu} rule={value} close={close} save={patch => {
    apply({...value, $rule:value.$rule || value.operator, ...patch});
  }} addChild={(path, expression, custom) => { addChild(path, expression, custom); close(); }}/>;
  return <ViewportMenu className="mapping-context-menu" aria-label="Mapping commands" role="group" x={menu.x} y={menu.y} close={close}>
    <header><DataNodeIcon/><span><b>{menu.label}</b></span></header>
    <ConnectedMappingItem close={close}/>
    {menu.assist && <button className="mapping-menu-assist" onClick={() => { menu.assist(); close(); }}>Mapping assistant (guided)…</button>}
    <button onClick={() => apply({...(value && typeof value === 'object' ? value : {}), $rule:'for-each', operator:'for-each', source:mappingSource(value) || menu.defaultLoopSource || '', select:undefined, constant:undefined})}>For Each…</button>
    <button onClick={() => apply({...(value && typeof value === 'object' ? value : {}), $rule:'for-each-group', operator:'for-each-group', source:mappingSource(value) ?? '', select:undefined, constant:undefined, groupBy:value?.groupBy || ''})}>For Each Group…</button>
    <button disabled={!loop} onClick={() => setTools("sort")}>Sort…</button>
    <button disabled={!loop} onClick={() => setTools("variables")}>Add variable…</button>
    <button disabled={!addChild || (!menu.childPaths?.length && !menu.openChildren)} onClick={() => setTools("child")}>Add child…</button>
    <button disabled={menu.required || menu.duplicateRoot} title={menu.duplicateRoot ? "Apply conditions to child mappings within a duplicate" : menu.required ? "Required target fields cannot be wrapped in If" : undefined} onClick={() => {
      const previous = value && typeof value === 'object' ? value : {};
      const mappedValue = previous.constant !== undefined ? JSON.stringify(previous.constant) : mappingSource(value) ?? '';
      apply({...previous, $rule:'if', operator:'if', source:mappedValue, select:undefined, constant:undefined,
        condition:(previous.$rule || previous.operator) === 'if' ? previous.condition || '' : ''});
    }}>If…</button>
    <button disabled={menu.duplicateRoot} onClick={() => setWhenCount(String(value?.whens?.length || 1))}>When / Otherwise…</button>
    {whenCount !== null && <section className="mapping-rule-editor">
      <label>How many When conditions?<input autoFocus type="number" min="1" max="100" step="1" value={whenCount} onChange={event => setWhenCount(event.target.value)}/></label>

      <div><button onClick={() => setWhenCount(null)}>Cancel</button><button className="apply" disabled={!Number.isInteger(Number(whenCount)) || Number(whenCount) < 1 || Number(whenCount) > 100} onClick={() => {
        const previous = value?.whens || ((value?.$rule || value?.operator) === 'when-otherwise' ? [{condition: value.condition, source: value.source}] : []);
        const branches = Array.from({length: Number(whenCount)}, (_, index) => previous[index] || {condition: '', source: index === 0 && !previous.length ? source : ''});
        apply({$rule: 'choose', source: JSON.stringify(branches), whens: branches, otherwise: value?.otherwise ?? ''});
      }}>Create branches</button></div>
    </section>}
    <button disabled={duplicate ? !canDuplicate : !value} onClick={() => { if (duplicate) duplicate(); else change(typeof value === "object" ? { ...value, duplicateOf: `${menu.path}-${Date.now()}` } : { $rule: "if", source: value, condition: "true()", duplicateOf: `${menu.path}-${Date.now()}` }); close(); }}>Duplicate mapping</button>
    <button disabled={!canDelete} className="danger" onClick={() => { remove(); close(); }}>Delete mapping</button>
  </ViewportMenu>;
}

function MappingToolsDialog({mode, menu, rule, close, save, addChild}: {
  mode: "sort" | "variables" | "child"; menu: any; rule: any; close: () => void;
  save: (patch: object) => void; addChild: (path: string, expression: string, custom: boolean) => void;
}) {
  const [sortBy, setSortBy] = useState(rule?.sortBy || "");
  const [sortOrder, setSortOrder] = useState(rule?.sortOrder || "ascending");
  const [variables, setVariables] = useState<Array<{name:string; expression:string}>>(() =>
    rule?.loopVariables?.length ? rule.loopVariables : [{name:"", expression:""}]);
  const [child, setChild] = useState<string>(menu.childPaths?.[0] || "");
  const [customName, setCustomName] = useState("");
  const [expression, setExpression] = useState("");
  const [error, setError] = useState("");
  const heading = mode === "sort" ? "Sort loop" : mode === "variables" ? "Mapping variables" : "Add child mapping";
  const focus = [".", "..", "current()", "position()", "current-group()", "current-grouping-key()"];
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (mode === "sort") { save({sortBy:sortBy.trim() || undefined, sortOrder:sortOrder}); return; }
    if (mode === "variables") {
      const bindings = variables.map(item => ({name:item.name.trim(), expression:item.expression.trim()}));
      const names = new Set(["current", "currentGroup", "groupKey", "currentElement", "currentIndex"]);
      for (const binding of bindings) {
        if (!/^[A-Za-z_][\w-]*$/.test(binding.name) || names.has(binding.name) || !binding.expression) {
          setError("Use a unique variable name and enter a value for every variable."); return;
        }
        names.add(binding.name);
      }
      save({loopVariables:bindings.length ? bindings : undefined}); return;
    }
    const custom = !!menu.openChildren && !child;
    const name = customName.trim();
    if (!expression.trim() || !(custom ? /^[A-Za-z_][\w-]*$/.test(name) : menu.childPaths.includes(child))) {
      setError("Choose or name a child field and enter its mapping expression."); return;
    }
    if (custom && menu.existingChildren.includes(name)) { setError("A child field already has this name."); return; }
    addChild(custom ? `${menu.path}.${name}` : child, expression.trim(), custom);
  };
  return <ModalLayer className="modal-backdrop" role="presentation"><form className="runtime-modal mapping-tools-dialog" role="dialog" aria-modal="true" aria-label={heading} onSubmit={submit} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); close(); } }}>
    <header><b>{heading} · {menu.label}</b><button type="button" aria-label="Close" onClick={close}>×</button></header>
    <main>{mode === "sort" ? <>
      <label>Sort key<MappingExpressionInput label="Sort key" paths={focus} value={sortBy} onChange={setSortBy}/></label>
      <label>Direction<select value={sortOrder} onChange={event => setSortOrder(event.target.value)}><option value="ascending">Ascending</option><option value="descending">Descending</option></select></label>
    </> : mode === "variables" ? <>
      {variables.map((item,index) => <div key={index} className="mapping-variable-row">
        <label>Name<input value={item.name} onChange={event => setVariables(variables.map((entry,i) => i === index ? {...entry,name:event.target.value} : entry))}/></label>
        <label>Value<MappingExpressionInput label={`Variable ${index+1} value`} paths={[...focus,...variables.slice(0,index).map(entry => `vars.${entry.name}`)]} value={item.expression} onChange={(expression:string) => setVariables(variables.map((entry,i) => i === index ? {...entry,expression} : entry))}/></label>
        <button type="button" aria-label={`Remove variable ${index+1}`} onClick={() => setVariables(variables.filter((_,i) => i !== index))}>×</button>
      </div>)}
      <button type="button" disabled={variables.length >= 32} onClick={() => setVariables([...variables,{name:"",expression:""}])}>Add variable</button>
    </> : <>
      {menu.childPaths.length > 0 && <label>Child field<select value={child} onChange={event => setChild(event.target.value)}>{menu.openChildren && <option value="">New field…</option>}{menu.childPaths.map((path:string) => <option key={path} value={path}>{path.slice(menu.path.length+1)}</option>)}</select></label>}
      {menu.openChildren && !child && <label>Child name<input autoFocus value={customName} onChange={event => setCustomName(event.target.value)}/></label>}
      <label>Value<MappingExpressionInput label="Child value" paths={focus} value={expression} onChange={setExpression}/></label>
    </>}{error && <p role="alert">{error}</p>}</main>
    <footer><button type="button" onClick={close}>Cancel</button><button type="submit" className="primary">Apply</button></footer>
  </form></ModalLayer>;
}

function dataTreeRows(fields: DataField[]): DataTreeRow[] {
  type Node = { name: string; path: string; children: Map<string, Node>; field?: DataField };
  const root: Node = { name: "", path: "", children: new Map() };
  fields.forEach((field) => {
    let parent = root;
    field.key.split(".").filter(Boolean).forEach((name, index, parts) => {
      const path = parts.slice(0, index + 1).join(".");
      if (!parent.children.has(name)) parent.children.set(name, { name, path, children: new Map() });
      parent = parent.children.get(name)!;
      if (index === parts.length - 1) parent.field = field;
    });
  });
  const rows: DataTreeRow[] = [];
  const walk = (node: Node, depth: number) => {
    const group = node.children.size > 0, field = node.field;
    rows.push({
      key: node.path, path: node.path, name: node.name,
      label: field?.label || node.name.replace(/([a-z])([A-Z])/g, "$1 $2"),
      type: field?.type || "object", required: field?.required, help: field?.help,
      validationType: field?.validationType, xmlNamespace: field?.xmlNamespace, xmlName: field?.xmlName, xmlChoices: field?.xmlChoices,
      minOccurs: field?.minOccurs, maxOccurs: field?.maxOccurs, repeating: field?.repeating,
      depth, group, explicit: !!field,
    });
    node.children.forEach((child) => walk(child, depth + 1));
  };
  root.children.forEach((child) => walk(child, 0));
  return rows;
}

function parentTreePaths(path: string): string[] {
  const parts = path.split(".").filter(Boolean);
  return parts.slice(0, -1).map((_, index) => parts.slice(0, index + 1).join("."));
}
function hasTreeChildren(rows: Array<{ path: string; depth: number }>, row: { path: string; depth: number }): boolean {
  return rows.some((candidate) => candidate.depth === row.depth + 1 && candidate.path.startsWith(`${row.path}.`));
}
function useTreeCollapse(initialCollapsed: string[] = []) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set(initialCollapsed));
  const toggle = (path: string) => setCollapsed((current) => {
    const next = new Set(current);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  const reveal = React.useCallback((keys: string[]) => setCollapsed(current => {
    if (!keys.some(key => current.has(key))) return current;
    const next = new Set(current);
    keys.forEach(key => next.delete(key));
    return next;
  }), []);
  return {
    collapsed,
    collapseAll: (paths:string[]) => setCollapsed(new Set(paths)),
    expandAll: () => setCollapsed(new Set()),
    reveal,
    toggle,
    visible: (path: string) => parentTreePaths(path).every((parent) => !collapsed.has(parent)),
  };
}
function TreeToggle({ path, label, collapsed, toggle }: { path: string; label: string; collapsed: boolean; toggle: (path: string) => void }) {
  return <span className={`tree-toggle ${collapsed ? "collapsed" : "expanded"}`} role="button" tabIndex={0} aria-label={`${collapsed ? "Expand" : "Collapse"} ${label}`} aria-expanded={!collapsed} title={`${collapsed ? "Expand" : "Collapse"} ${label}`} onClick={(event) => { event.preventDefault(); event.stopPropagation(); toggle(path); }} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); event.stopPropagation(); toggle(path); } }}><i aria-hidden="true">{collapsed ? "+" : "−"}</i></span>;
}

export function activityContract(n: any): Contract {
  const stream = n.config || {};
  const op = stream.operation || "",
    base: Contract = {
      configuration: [],
      input: [],
      output: [],
      errors: [
        { type: "RUNTIME", description: "The activity could not complete." },
      ],
    };
  if (n.type === "start")
    return {
      ...base,
      input: [d("payload", "Starter payload", "object")],
      output: [d("payload", "Initial task payload", "object")],
      errors: [],
    };
  if (n.type === "end")
    return {
      ...base,
      input: [d("result", "Task result", "object")],
      output: [d("result", "Task output", "object")],
      errors: [],
    };
  if (n.type === "timer")
    return {
      configuration: [
        { ...f("scheduleMode", "Schedule mode", "select"), options: ["dateTime", "cron"] },
        f("scheduledDateTime", "Scheduled date and time"),
        f("cronExpression", "Cron expression"),
        { ...f("timezone", "Time zone", "select"), options: ["local", "UTC"] },
        f("repeatEnabled", "Repeat after first run", "boolean"),
        f("interval", "Interval", "number"),
        {
          ...f("unit", "Unit", "select"),
          options: ["seconds", "minutes", "hours", "days"],
        },
        f("runOnceOnLocalStart", "Run once immediately when started locally", "boolean"),
      ],
      input: [],
      output: [
        d("scheduledTime", "Scheduled time", "dateTime"),
        d("actualTime", "Actual fire time", "dateTime"),
        d("sequence", "Sequence", "integer"),
      ],
      errors: [
        {
          type: "SCHEDULER",
          description: "The schedule expression or interval is invalid.",
        },
      ],
    };
  if (n.type === "call_task")
    return {
      configuration: [
        { ...f("taskId", "Sub Task", "task"), required: true },
        f("dynamicTaskId", "Dynamic Sub Task ID/name expression", "text", "Resolved for every invocation. Use a literal Sub Task ID/name or an expression such as ${properties.routing.targetTask}; the selected Sub Task remains the fallback."),
        f("spawn", "Spawn without waiting", "boolean"),
      ],
      input: [d("payload", "Sub Task input", "object")],
      output: [
        d("taskId", "Invoked task ID"),
        d("output", "Sub Task output", "object"),
        d("spawned", "Spawn status", "boolean"),
      ],
      errors: [
        {
          type: "TASK_NOT_FOUND",
          description: "The selected or dynamic Sub Task does not exist.",
        },
        {
          type: "SUBTASK_ERROR",
          description: "The invoked Sub Task returned an error.",
        },
        ...commonErrors.slice(2),
      ],
    };
  if (n.type === "confirm")
    return {
      configuration: [
        f("ackId", "Acknowledgement handle", "text", "Map a broker acknowledgement handle, or place this activity after an SAP IDoc Parser to confirm the SAP tRFC early."),
        f("failIfMissing", "Fail when handle is missing", "boolean"),
      ],
      input: [d("ackId", "Acknowledgement handle", "string", false, "Optional for SAP IDoc early confirmation; otherwise map the client acknowledgement handle."), d("ackIds", "Multiple acknowledgement handles", "array")],
      output: [d("confirmed", "Confirmation status", "boolean"), d("count", "Confirmed message count", "integer"), d("technologies", "Confirmed transports", "array")],
      errors: [
        { type: "ACKNOWLEDGEMENT_NOT_FOUND", description: "The acknowledgement handle is missing, expired, or was already confirmed." },
        { type: "SAP_EARLY_CONFIRM_FAILED", description: "SAP rejected the early IDoc confirmation." },
        { type: "ACKNOWLEDGEMENT_FAILED", description: "The transport rejected the message confirmation." },
      ],
    };
  if (n.type === "catch")
    return {
      configuration: [{ ...f("catchAll", "Catch all unhandled exceptions", "boolean") }, f("errorType", "Exception type", "text", "Used when Catch All is false; for example XMLParseException."), f("errorCode", "Error code filter")],
      input: [],
      output: [d("type", "Exception type"), d("code", "Error code"), d("message", "Error message"), d("stackTrace", "Stack trace"), d("activityId", "Failed activity ID"), d("details", "Fault details", "object"), d("cause", "Original cause", "object")],
      errors: [],
    };
  if (n.type === "throw")
    return {
      configuration: [f("errorType", "Exception type"), f("code", "Error code"), f("message", "Error message"), f("details", "Fault details (JSON)", "textarea")],
      input: [d("message", "Error message", "string", true), d("code", "Error code"), d("type", "Exception type"), d("stackTrace", "Stack trace"), d("details", "Fault details", "object")],
      output: [],
      errors: [{ type: "UserDefinedException", description: "The configured business fault is raised to the nearest matching handler." }],
    };
  if (n.type === "rethrow")
    return {
      configuration: [], input: [d("error", "Current caught exception", "object")], output: [],
      errors: [{ type: "RethrowException", description: "The current caught fault is propagated to the next available handler or calling task." }],
    };
  if (n.type === "file") {
    const path = f("path", "Filename / directory", "text", "Absolute paths and project-property expressions are supported.");
    const common = [path, f("omitTimestamp", "Omit last-modified metadata", "boolean")];
    if (op.startsWith("read_batch_")) {
      const settings: Field[] = [];
      if (op === "read_batch_delimited") {
        settings.push(f("delimiter", "Delimiter character", "text", "Defaults to a comma. Enter Tab for tab-delimited files."),
          f("hasHeader", "First row contains column names", "boolean", "Enable to return objects keyed by column name instead of arrays of column values."));
      } else if (op === "read_batch_xml") {
        settings.push(f("recordElement", "XML record element", "text", "A local name or {namespace}name. Blank selects each direct child of the document root."));
      } else if (op === "read_batch_json") {
        settings.push({ ...f("jsonLayout", "JSON file layout", "select"), options: ["Array", "JSON Lines"] });
      }
      return {
        configuration: [path, ...settings, f("batchSize", "Maximum records per batch", "number"),
          f("maxBatchBytes", "Maximum record bytes per batch", "number"), f("maxRecordBytes", "Maximum bytes per record", "number")],
        input: [d("path", "Filename", "string", true), d("batchSize", "Maximum records per batch", "integer"),
          d("maxBatchBytes", "Maximum record bytes per batch", "integer"),
          d("maxRecordBytes", "Maximum bytes per record", "integer"), d("restartReader", "Restart from beginning", "boolean")],
        output: [d("records", "Records in this batch", "array"), d("count", "Batch record count", "integer"),
          d("startRecord", "Zero-based first record offset", "integer"), d("endOfFile", "End of file", "boolean"), d("path", "Filename")],
        errors: [{ type: "FILE_BATCH_READ", description: "Invalid file content (the message names the failing record and, for delimited files, the line), non-UTF-8 text, a size limit exceeded, or an input file changed during the read." }],
      };
    }
    if (op === "path_parts") return {
      configuration: [path, { ...f("pathStyle", "Path style", "select"), options: ["Auto", "Windows", "POSIX"] }],
      input: [d("path", "File path", "string", true)],
      output: [d("path", "Input path"), d("parent", "Parent directory"), d("name", "Filename"), d("stem", "Filename without final extension"),
        d("extension", "Final extension without a dot"), d("drive", "Windows drive or share"), d("absolute", "Absolute path", "boolean"), d("pathStyle", "Resolved path style")],
      errors: [],
    };
    const requireChecksum = ["true", "1", "yes", "on"].includes(String(n.config.failOnChecksumMismatch).trim().toLowerCase());
    const configs: Record<string, Field[]> = {
      read: [...common, { ...f("readAs", "Read as", "select"), options: ["Text", "Binary"] }, f("excludeFileContent", "Exclude file content", "boolean"), f("encoding", "Text encoding", "text", "Defaults to UTF-8. Text keeps the file's CR/LF line endings; a leading byte-order mark is removed."),{...f("compression","Compression","select"),options:["None","GZip"]}],
      write: [...common, { ...f("writeAs", "Write as", "select"), options: ["Text", "Binary"] }, f("encoding", "Text encoding"), f("append", "Append to existing file", "boolean"), f("overwrite", "Overwrite existing file", "boolean"), f("createDirectories", "Create non-existing directories", "boolean"), f("addLineSeparator", "Add line separator", "boolean"), { ...f("compression", "Compression", "select"), options: ["None", "GZip"] }],
      list: [...common, f("pattern", "File name pattern / wildcard"), f("recursive", "Recursive", "boolean"), { ...f("listType", "List", "select"), options: ["Files and Directories", "Only Files", "Only Directories"] }, { ...f("sortBy", "Sort by", "select"), options: ["Name", "Size", "Last Modified"] }, { ...f("sortOrder", "Sort order", "select"), options: ["Ascending", "Descending"] }],
      delete: [path, f("recursive", "Remove non-empty directory recursively", "boolean"), f("ignoreMissing", "Ignore missing file", "boolean")],
      rename: [...common, f("destination", "To filename"), f("overwrite", "Overwrite existing file", "boolean"), f("createDirectories", "Create non-existing directories", "boolean")],
      copy: [...common, f("destination", "Destination filename / directory"), f("overwrite", "Overwrite existing file", "boolean"), f("createDirectories", "Create non-existing directories", "boolean"), f("preserveAttributes", "Preserve file attributes", "boolean")],
      compare_content: [path, f("comparisonPath", "Comparison file path")],
      checksum: [path, { ...f("checksumAlgorithm", "Checksum algorithm", "select"), options: ["SHA-256", "SHA-384", "SHA-512"] },
        f("failOnChecksumMismatch", "Fail on checksum mismatch", "boolean", "Requires an expected checksum on the Input tab. Routes mismatches through the error transition.")],
      mkdir: [...common, f("createDirectories", "Create missing parent directories", "boolean"),
        f("allowExisting", "Allow an existing directory", "boolean")],
      exists: common,
      poll: [...common, f("maxEntries","Maximum listed entries (0 = unlimited)","number"), f("pattern", "File name pattern / wildcard"), { ...f("eventType", "Change type", "select"), options: ["Created", "Modified", "Deleted", "Any"] }, f("pollInterval", "Poll interval (seconds)", "number"), f("includeExisting", "Include existing files", "boolean"), f("recursive", "Recursive", "boolean")],
    };
    const cfg = configs[op] || common;
    const inputs: Record<string, DataField[]> = {
      read: [d("path", "Filename", "string", true), d("encoding", "Text encoding"),d("maxReadBytes","Maximum decompressed read bytes (0 = unlimited)","integer")],
      write: [d("path", "Filename", "string", true), d("textContent", "Text content", "string"), d("binaryContent", "Binary content", "base64"), d("encoding", "Text encoding"), d("addLineSeparator", "Add line separator", "boolean")],
      list: [d("path", "Directory / wildcard", "string", true), d("recursive", "Recursive", "boolean"),d("maxEntries","Maximum listed entries (0 = unlimited)","integer")],
      delete: [d("path", "Filename / directory", "string", true), d("recursive", "Recursive", "boolean")],
      rename: [d("path", "From filename", "string", true), d("destination", "To filename", "string", true)],
      copy: [d("path", "Source filename / directory", "string", true), d("destination", "Destination filename / directory", "string", true)],
      compare_content: [d("path", "Source file path", "string", true), d("comparisonPath", "Comparison file path", "string", true)],
      checksum: [d("path", "Filename", "string", true), d("maxReadBytes", "Maximum bytes to hash (0 = unlimited)", "integer"),
        d("expectedChecksum", "Expected checksum (hexadecimal)", "string", requireChecksum)],
      mkdir: [d("path", "Directory path", "string", true), d("createDirectories", "Create missing parent directories", "boolean"),
        d("allowExisting", "Allow an existing directory", "boolean")],
      exists: [d("path", "File or directory path", "string", true)],
      poll: [],
    };
    const outputs =
      op === "read"
        ? [
            d("textContent", "Text file content", "string"), d("binaryContent", "Binary file content", "base64"),
            d("fileInfo.fullName", "Full filename"), d("fileInfo.fileName", "Filename"), d("fileInfo.location", "Location"), d("fileInfo.type", "File type"), d("fileInfo.readProtected", "Read protected", "boolean"), d("fileInfo.writeProtected", "Write protected", "boolean"), d("fileInfo.size", "Size", "integer"), d("fileInfo.lastModified", "Last modified", "dateTime"),
          ]
        : op === "compare_content"
          ? [d("path", "Source file path"), d("comparisonPath", "Comparison file path"), d("identical", "File contents match", "boolean"),
            d("sourceBytes", "Source file size in bytes", "integer"), d("comparisonBytes", "Comparison file size in bytes", "integer"),
            d("firstDifferenceOffset", "First differing byte offset", "integer")]
        : op === "checksum"
          ? [d("path", "File path"), d("algorithm", "Checksum algorithm"), d("checksum", "Hexadecimal checksum"),
            d("bytesRead", "Bytes hashed", "integer"), d("checksumMatched", "Matches expected checksum", "boolean")]
          : op === "mkdir"
            ? [d("path","Directory path"),d("created","Created a new directory","boolean"),d("success","Operation result","boolean"),
              d("fileInfo","Directory metadata","object"),d("fileInfo.fullName","Full directory path")]
          : op === "exists"
            ? [d("path","Checked path"),d("exists","Path exists","boolean"),d("fileInfo","Metadata when present","object"),
              d("fileInfo.fullName","Full path"),d("fileInfo.type","File or directory"),d("fileInfo.size","Size","integer"),
              d("fileInfo.lastModified","Last modified","dateTime")]
          : op === "list" || op === "poll"
          ? [
            d("files", "Matched file information", "array"),
            d("count", "File count", "integer"),
            d("files.fullName", "Full path"), d("files.fileName", "Filename"),
            d("files.type", "File or directory"), d("files.size", "Size", "integer"),
            d("files.lastModified", "Last modified", "dateTime"),
            ...(op === "poll" ? [d("eventType", "Selected change filter"), d("files.eventType", "Change for this file")] : []),
            ]
          : [
              d("path", "Affected path"),
              d("success", "Operation result", "boolean"),
              ...(["write", "copy", "rename"].includes(op) ? [
                d("fileInfo", "File metadata", "object"), d("fileInfo.fullName", "Full path"),
                d("fileInfo.type", "File or directory"), d("fileInfo.size", "Size", "integer"),
                d("fileInfo.lastModified", "Last modified", "dateTime"),
              ] : []),
            ];
    return {
      configuration: cfg,
      input: inputs[op] || [d("path", "Filename / directory", "string", true)],
      output: outputs,
      errors: [
        ...(op === "checksum" ? [{
          type: "FileChecksumMismatchError",
          description: "The file digest differs from the expected checksum and Fail on checksum mismatch is enabled.",
        }] : []),
        { type: "FileNotFoundError", description: "The configured source path or destination folder does not exist." },
        { type: "FileExistsError", description: "The destination exists and overwrite is disabled." },
        { type: "PermissionError", description: "The runtime lacks filesystem permission." },
        { type: "OSError", description: "The runtime cannot read, write, move, or delete the file." },
        { type: "ValueError", description: "Invalid settings, a size limit exceeded, or text that does not match the selected encoding (the message gives the byte offset)." },
      ],
    };
  }
  if (n.type === "ftp" || n.type === "sftp")
    return {
      configuration: [
        {
          ...f("resourceId", "Shared connection", "resource"),
          resourceType: n.type,
        },
        f(
          "remotePath",
          op === "change_dir" ? "Target directory" : "Remote path",
        ),
        f("workingDirectory", "Working directory"),
        f("binary", "Binary transfer", "boolean"),
        f("timeout", "Timeout seconds", "number"),
        ...(n.type === "sftp"
          ? [f("verifyHostKey", "Verify host key", "boolean")]
          : []),
      ],
      input:
        op === "put"
          ? [
              d("content", "Content (or provide local path)", "binary|string"),
              d("remotePath", "Remote path", "string", true),
              d("localPath","Local file to upload","string"),d("atomicUpload","Publish upload by remote rename","boolean"),d("overwrite","Allow atomic SFTP replacement","boolean"),
            ]
          : [d("remotePath", "Remote path", "string", op !== "dir"), ...(op === "dir" ? [d("maxEntries","Maximum listed entries (0 = unlimited)","integer")] : []), ...(op === "get" ? [d("maxDownloadBytes", "Maximum download bytes (0 = unlimited)", "integer"),d("localPath","Download directly to local file","string"),d("overwrite","Overwrite local file","boolean"),d("createDirectories","Create local directories","boolean")] : [])],
      output:
        op === "get"
          ? [
              d("contentBase64", "Downloaded content", "base64"),
              d("localPath","Downloaded local file","string"),
              d("size", "Size", "integer"),
            ]
          : op === "dir"
            ? [
                d("entries", "Directory entries", "array"),
                d("directory", "Current directory"),
              ]
            : [
                d("remotePath", "Remote path"),
                d("success", "Operation result", "boolean"),
              ],
      errors: [
        {
          type: "AUTHENTICATION",
          description: "Remote authentication failed.",
        },
        {
          type: "REMOTE_NOT_FOUND",
          description: "The remote path does not exist.",
        },
        { type: "TRANSFER", description: "The remote transfer failed." },
        ...commonErrors.slice(0, 2),
      ],
    };
  if (n.type === "http_listener")
    return {
      configuration: [
        {
          ...f("resourceId", "HTTP shared connection", "resource"),
          resourceType: "http",
        },
        f("path", "Listener path"),
        f("methods", "Allowed HTTP methods", "methods", "Select every HTTP method accepted by this listener."),
        f("requestParameters", "Request parameters", "requestParameters", "Declare typed URI parameters, query parameters, and custom headers."),
        f("requestContentTypes", "Request content types", "mediaTypes", "Select the accepted request media types. A selected XSD applies to XML and a JSON Schema applies to JSON when several formats are selected."),
        f("responseContentTypes", "Response content types", "mediaTypes", "Select the offered response media types. With multiple selections, the Accept header selects the format; the first selected type is the default."),
        f("validateRequest", "Validate request schema", "boolean"),
        f("requestSchema", "Request schema", "schema", "Optional contract for the incoming request body. Select a project schema or browse for an XSD or JSON Schema file."),
        f("validateResponse", "Validate response schema", "boolean"),
        f("responseSchema", "Response schema", "schema", "Optional contract for the response body. Select or browse for a schema to make its fields available in HTTP Send Response."),
        f("activityTimeoutSeconds", "Request execution timeout (seconds)", "number"),
        f("keepRawBody", "Keep raw request text", "boolean", "Adds rawBody, the exact text of a JSON, XML, text or form request. Enable it for Verify Webhook Signature, which must check the bytes the sender signed."),
      ],
      input: [],
      output: [
        d("body", "Request body", "any"),
        d("rawBody", "Raw request text", "string", false, "Exact request text, when Keep raw request text is enabled."),
        d("binaryContent", "Base64 request bytes", "base64"),
        d("fileName", "Temporary uploaded file"),
        d("size", "Uploaded byte count", "integer"),
        d("headerPairs", "All received header pairs", "array"),
        d("clientIp", "Client IP", "string"),
        d("traceId", "HTTP trace ID", "string"),
        d("headers", "Request headers", "object"),
        d("query", "Query parameters", "object"),
        d("pathParameters", "Path parameters", "object"),
        d("method", "HTTP method"),
      ],
      errors: [
        {
          type: "HTTP_BAD_REQUEST",
          description: "The inbound HTTP request is invalid.",
        },
        {
          type: "HTTP_UNAUTHORIZED",
          description: "Listener authentication rejected the request.",
        },
        {
          type: "HTTP_NOT_FOUND",
          description: "No matching listener resource exists.",
        },
      ],
    };
  if (n.type === "http" || (n.type === "rest" && op === "invoke"))
    return {
      configuration: op === "write_precondition" ? [
        f("currentETag", "Current ETag"), f("currentLastModified", "Current Last-Modified"),
        f("representationExists", "Representation exists", "boolean"),
        f("requireWritePrecondition", "Require a write precondition", "boolean"),
      ] : [
        {
          ...f("resourceId", "HTTP shared connection", "resource"),
          resourceType: "http",
        },
        f("url", "Request URI"), f("socketTimeoutMs", "Socket timeout (ms)", "number"),
        f("activityTimeoutSeconds", "Activity timeout (seconds)", "number"),
        ...(["sse_read", "websocket_exchange"].includes(op) ? [
          f("maxEvents", "Maximum events", "number"), ...(op === "sse_read" ? [f("lastEventId", "Last event ID")] : []),
        ] : [
          f("method", "HTTP method"), f("accept", "Accept"), f("contentType", "Content type", "mediaType"),
          f("followRedirects", "Follow redirects", "boolean"), f("raiseForStatus", "Fail on unsuccessful status", "boolean"),
          f("successStatusCodes", "Successful status codes"),
          f("openApiDocument", "OpenAPI document", "textarea"), f("operationId", "Operation ID"),
          f("openApiBaseUrl", "OpenAPI base URL"),
          f("requestSchema", "Request schema", "schema"), f("validateRequest", "Validate request", "boolean"),
          f("responseSchema", "Response schema", "schema"), f("validateResponse", "Validate response", "boolean"),
        ]),
      ],
      input: ["sse_read","websocket_exchange","write_precondition"].includes(op) ? [
        ...httpRequestFields().filter(field => {
          if (op === "write_precondition") return ["RestInputRequest","RestInputRequest.Config","RestInputRequest.Headers"].includes(field.key);
          return !field.key.startsWith("RestInputRequest.Config.") || ["requestURI","QueryParameters","URIParameters","activityTimeoutSeconds","timeout",...(op === "websocket_exchange" ? ["RequestBody"] : [])].some(name => field.key === `RestInputRequest.Config.${name}`);
        }).filter(field => !field.key.startsWith("RestInputRequest.mimeEnvelopeElement")),
        ...(op === "write_precondition"
          ? [d("RestInputRequest.Config.currentETag","Current ETag","string"),d("RestInputRequest.Config.currentLastModified","Current Last-Modified","string"),d("RestInputRequest.Config.representationExists","Representation exists","boolean"),d("RestInputRequest.Config.requireWritePrecondition","Require a precondition","boolean")]
          : [d("RestInputRequest.Config.maxEvents","Maximum events","integer"),...(op === "sse_read" ? [d("RestInputRequest.Config.lastEventId","Last event ID","string")] : [])]),
      ] : httpRequestFields(),
      output: op === "write_precondition" ? [d("allowed","Write allowed","boolean"),d("statusCode","Suggested HTTP status","integer")]
        : ["sse_read","websocket_exchange"].includes(op) ? [d("events","Received events or messages","object[]"),d("eventCount","Number received","integer")]
        : httpRequestFields(true),
      errors: [
        {
          type: "HTTP_CONNECTIVITY",
          description: "The HTTP endpoint could not be reached.",
        },
        {
          type: "HTTP_TIMEOUT",
          description: "The request exceeded its timeout.",
        },
        {
          type: "HTTP_CLIENT_ERROR",
          description: "The endpoint returned a 4xx response.",
        },
        {
          type: "HTTP_SERVER_ERROR",
          description: "The endpoint returned a 5xx response.",
        },
      ],
    };
  if (n.type === "http_response")
    return {
      configuration: [
        f("statusCode", "Status code", "number"),
        f("contentType", "Response content type", "mediaType", "Choose a common media type, enter a custom value, or use Automatic to use the listener default."),
      ],
      input: [
        d("HTTPHeaders", "HTTPHeaders", "object", false, "Optional standard response headers and status. Unmapped fields keep the existing response defaults."),
        d("HTTPHeaders.Content-Type", "Content-Type", "string", false, "Response media type. Overrides the legacy contentType mapping when supplied."),
        {...d("HTTPHeaders.StatusLine", "StatusLine", "object", false, "Optional response status structure. Map httpVersion, statusCode and reasonPhrase independently, or map an entire object. Existing status-line string mappings remain supported."), validationType:"object|string"},
        d("HTTPHeaders.StatusLine.httpVersion", "httpVersion", "string", false, "Native HTTP/1 listeners send the selected HTTP/1.0 or HTTP/1.1 version. HTTP/1.0 closes the connection. On HTTP/2 or HTTP/3, the value must match the negotiated protocol; incompatible overrides fail."),
        d("HTTPHeaders.StatusLine.statusCode", "statusCode", "integer", false, "Numeric response status from 100 to 599, for example 201 without quotes. Overrides the legacy statusCode when mapped. Hosted final responses require 200–599."),
        d("HTTPHeaders.StatusLine.reasonPhrase", "reasonPhrase", "string", false, "Custom wire reason phrase on native HTTP/1 listeners, including an empty string. Omit for the standard phrase. HTTP/2 and HTTP/3 have no reason phrase; use an empty value or omit it. Unsupported transports and control characters fail validation."),
        {...d("HTTPHeaders.Cookies", "Cookies", "string[]", false, "One or more complete Set-Cookie values, such as session=abc; Path=/; HttpOnly. Each value is sent as its own Set-Cookie header."), minOccurs:"0", maxOccurs:"unbounded", repeating:true},
        d("DynamicHTTPHeaders", "DynamicHTTPHeaders", "object", false, "Optional custom response headers. Repeat Headers for each headerName/headerValue pair."),
        {...d("DynamicHTTPHeaders.Headers", "Headers", "object[]", false, "Add or duplicate a header entry, map a collection, or use For Each. Dynamic values override standard/legacy headers; repeated names emit separate header lines. Set-Cookie appends to Cookies."), minOccurs:"0", maxOccurs:"unbounded", repeating:true},
        d("DynamicHTTPHeaders.Headers.headerName", "headerName", "string", false, "HTTP header name, for example X-Correlation-ID. Required when the entry has a value."),
        d("DynamicHTTPHeaders.Headers.headerValue", "headerValue", "string", false, "HTTP header value. Empty strings are allowed; line breaks and control characters are rejected."),
        d("headers", "Response headers", "object"),
        d("body", "Response body", "any"),
        d("binaryContent", "Base64 response bytes", "base64"),
        d("fileName", "Response file to stream", "string"),
      ],
      output: [
        d("statusCode", "Sent status code", "integer"),
        d("statusLine", "Mapped status line", "object", false, "Mapped status settings retained for debugging. Supported version/reason overrides affect the native HTTP/1 wire response; transport compatibility is checked before sending."),
        d("statusLine.httpVersion", "httpVersion", "string", false, "Mapped protocol metadata, normalized to an HTTP/ version token."),
        d("statusLine.statusCode", "statusCode", "integer", false, "Effective numeric response status after applying optional StatusLine overrides."),
        d("statusLine.reasonPhrase", "reasonPhrase", "string", false, "Mapped reason phrase, sent on native HTTP/1 listeners. Nonempty reason phrases are unsupported on HTTP/2 and HTTP/3."),
        d("sent", "Response sent", "boolean"),
      ],
      errors: [
        {
          type: "HTTP_RESPONSE",
          description: "The listener response could not be written.",
        },
      ],
    };
  if (n.type === "rest" && op === "receiver")
    return {
      configuration: [
        f("openApiDocument", "OpenAPI 3 / Swagger 2 JSON or YAML contract", "textarea"),
        f("openApiBaseUrl", "Contract base URL for relative references"),
        f("openApiReferenceDocuments", "Supplied external reference documents (URI/document JSON)", "textarea"),
        f("openApiAllowedRefOrigins", "Allowed external reference HTTPS origins"),
        f("operationId", "Contract operation ID"),

        {
          ...f("resourceId", "HTTP shared connection", "resource"),
          resourceType: "http",
        },
        f("path", "Resource path"),
        f("methods", "Allowed HTTP methods", "methods", "Select every HTTP method exposed by this REST resource."),
        f("requestParameters", "Request parameters", "requestParameters", "Declare typed URI parameters, query parameters, and custom headers."),
        f("requestContentTypes", "Request content types", "mediaTypes", "Select one or more accepted media types. With an OpenAPI contract, select media types declared by the operation or leave all unchecked to use the contract."),
        f("responseContentTypes", "Response content types", "mediaTypes", "Select the offered response media types. With multiple selections, the Accept header selects the format; the first selected type is the default."),
        f("activityTimeoutSeconds", "Request execution timeout (seconds)", "number"),
        f("validateRequest", "Validate request schema", "boolean"),
        f("requestSchema", "Request schema", "schema", "Optional contract for the incoming request body. Select a project schema or browse for an XSD or JSON Schema file."),
        f("validateResponse", "Validate response schema", "boolean"),
        f("responseSchema", "Response schema", "schema", "Optional contract for the response body. Select or browse for a schema to make its fields available in HTTP Send Response."),
      ],
      input: [],
      output: [
        d("body", "Request entity", "any"),
        d("binaryContent", "Base64 request bytes", "base64"),
        d("fileName", "Temporary uploaded file"),
        d("size", "Uploaded byte count", "integer"),
        d("headerPairs", "All received header pairs", "array"),
        d("clientIp", "Client IP", "string"),
        d("traceId", "HTTP trace ID", "string"),
        d("headers", "Headers", "object"),
        d("query", "Query parameters", "object"),
        d("pathParameters", "URI parameters", "object"),
      ],
      errors: [
        {
          type: "REST_VALIDATION",
          description:
            "The request does not conform to its API/schema contract.",
        },
        {
          type: "REST_UNSUPPORTED_MEDIA",
          description: "The request media type is unsupported.",
        },
      ],
    };
  if (n.type === "soap")
    return op === "service"
      ? {
          configuration: [
            {
              ...f("resourceId", "HTTP shared connection", "resource"),
              resourceType: "http",
            },
            f("path", "Service path"),
            f("serviceName", "Service name"),
            f("operationName", "Operation name"),
            f("wsdl", "WSDL resource"),
          ],
          input: [],
          output: [
            d("envelope", "SOAP envelope", "xml"),
            d("headers", "SOAP/HTTP headers", "object"),
            d("operation", "Resolved operation"),
          ],
          errors: [
            {
              type: "SOAP_FAULT",
              description: "The request generated a SOAP fault.",
            },
            {
              type: "WSDL_VALIDATION",
              description: "The message does not conform to the WSDL.",
            },
          ],
        }
      : {
          configuration: [
            {
              ...f("resourceId", "HTTP shared connection", "resource"),
              resourceType: "http",
            },
            f("url", "Service endpoint"),
            f("soapAction", "SOAP action"),
            f("wsdl", "WSDL resource"),
            f("timeout", "Timeout seconds", "number"),
          ],
          input: [
            d("envelope", "SOAP envelope", "xml", true),
            d("headers", "SOAP headers", "object"),
          ],
          output: [
            d("statusCode", "HTTP status", "integer"),
            d("body", "SOAP response envelope", "xml"),
            d("headers", "Response headers", "object"),
          ],
          errors: [
            {
              type: "SOAP_FAULT",
              description: "The remote service returned a SOAP fault.",
            },
            {
              type: "WSDL_VALIDATION",
              description: "The request or response violates the WSDL.",
            },
            ...commonErrors.slice(0, 2),
          ],
        };
  if (n.type === "jdbc" && op === "health_check") return {
    configuration: [{...f("resourceId", "JDBC shared connection", "resource"), resourceType:"jdbc", required:true}],
    input: [],
    output: [d("ok", "Probe succeeded", "boolean"), d("message", "Connection probe result")],
    errors: [
      {type:"JDBCConnectionNotFoundException", description:"The JDBC connection is unavailable or the login failed."},
      {type:"JDBCSQLException", description:"The database rejected the connection probe."},
      {type:"JDBCTransactionException", description:"JDBC Health Check requires its own connection outside a JDBC Transaction loop."},
    ],
  };
  if (n.type === "jdbc" && op === "metadata") return {
    configuration: [{...f("resourceId", "JDBC shared connection", "resource"), resourceType:"jdbc", required:true}, f("schema", "Schema override")],
    input: [d("schema", "Schema override (defaults to the shared connection)")],
    output: [d("driver","Database driver"),d("tables","Tables and views","array"),
      d("tables.schema","Database schema"),d("tables.name","Table name"),d("tables.type","Object type"),
      d("tables.columns","Column metadata","array"),d("tables.columns.name","Column name"),d("tables.columns.dataType","Database type")],
    errors: [
      {type:"JDBCConnectionNotFoundException", description:"The selected JDBC shared connection is unavailable."},
      {type:"JDBCSQLException", description:"The database connection or catalog query failed."},
      {type:"JDBCTransactionException", description:"JDBC Metadata requires its own connection outside a JDBC Transaction loop."},
    ],
  };
  if (n.type === "jdbc")
    return {
      configuration: [
        { ...f("resourceId", "JDBC shared connection", "resource"), resourceType: "jdbc", required: true },
        ...(op === "call" ? [f("schema", "Procedure schema"), f("catalog", "Catalog or package"), f("procedure", "Procedure / function", "text", "Browse and refresh procedure metadata from the JDBC designer below.")] : []),
        f("timeout", "Timeout (seconds)", "number"),
        ...(["query", "dynamic", "call"].includes(op) ? [f("maxRows", "Maximum rows (0 retrieves all)", "number")] : []),
        f("overrideTransactionBehavior", "Override transaction behavior", "boolean"),
        f("overrideJdbcConnection", "Override JDBC connection", "boolean"),
        ...(["query", "dynamic"].includes(op) ? [f("useNil", "Use nil for SQL NULL", "boolean"), f("interpretEmptyStringAsNull", "Interpret empty string as NULL", "boolean"), f("interpretInvalidXmlChars", "Interpret invalid XML characters", "boolean"), f("processInSubsets", "Process result in subsets", "boolean"), f("subsetSize", "Subset size", "number"), f("overrideSqlStatement", "Allow mapped SQL override", "boolean")] : []),
        ...(op === "update" ? [f("insertIfRecordDoesNotExist", "Insert if record does not exist", "boolean")] : []),
        ...(["insert", "update", "delete"].includes(op) ? [f("interpretEmptyStringAsNull", "Interpret empty string as NULL", "boolean"), f("batchUpdate", "Batch update", "boolean"), f("overrideSqlStatement", "Allow mapped SQL override", "boolean")] : []),
      ],
      input: [d("ServerTimeZone", "Database server time zone", "string"), d("timeout", "Dynamic timeout", "number"), ...(["query", "dynamic"].includes(op) ? [d("maxRows", "Dynamic maximum rows", "number"), d("SqlStatement", "Dynamic SQL override", "string"), d("parameters", "Prepared statement parameters", "object"), d("rowOffset", "Row offset when processing subsets", "integer")] : op === "call" ? [d("parameters", "IN and IN/OUT procedure parameters", "object")] : [d("parameters", "Prepared statement parameters", "object"), d("records", "Batch parameter records", "array"), d("SqlUpdateStatement", "Dynamic update SQL", "string"), ...(op === "update" ? [d("InsertStatement", "Insert-if-missing SQL", "string")] : [])])],
      output: ["query", "dynamic"].includes(op) ? [d("resultSet", "JDBC result set", "object"), d("resultSet.Record", "Result records", "array"), d("rows", "Result records", "array"), d("rowCount", "Rows returned", "integer"), d("lastSubset", "Last result subset", "boolean"), d("nextRowOffset", "Offset for the next subset, when available", "integer")] : op === "call" ? [d("resultSets", "Procedure result sets", "array"), d("outParameters", "OUT and IN/OUT parameters", "object"), ...(Array.isArray(n.config.preparedParameters) ? n.config.preparedParameters : []).filter((parameter:any)=>["OUT","INOUT"].includes(parameter.direction)).map((parameter:any)=>d(`outParameters.${parameter.name}`,parameter.name,parameter.type||"string")), d("UnresolvedResultSets", "Unresolved result sets", "array")] : [d("noOfUpdates", "Number of updates", "integer"), d("rowCount", "Affected rows", "integer"), d("lastInsertId", "Generated key", "integer|string")],
      errors: [
        { type: "JDBCConnectionNotFoundException", description: "The selected JDBC shared connection is unavailable." },
        { type: "InvalidTimeZoneException", description: "The database server time zone is invalid." },
        { type: "JDBCSQLException", description: "The database rejected the SQL or procedure call." },
        { type: "LoginTimedOutException", description: "The database login timed out." },
        { type: "InvalidSQLTypeException", description: "A prepared parameter type does not match its database column." },
        { type: "DuplicatedFieldNameException", description: "The query result contains an unsupported duplicate field name." },
        { type: "ActivityTimedOutException", description: "The configured activity timeout was reached." },
      ],
    };
  if (n.type === "amqp") {
    const resource = { ...f("resourceId", "AMQP connection", "resource"), resourceType: "amqp", required: true };
    const destination = [f("queueName", "Queue name"), { ...f("entityType", "Entity type", "select"), options: ["Queue", "Topic"] }, f("entityName", "Entity name"), f("subscriptionName", "Subscription name"), f("durableSubscription", "Durable subscription", "boolean"), f("sharedSubscription", "Shared subscription", "boolean")];
    const message = [{ ...f("messageType", "Message type", "select"), options: op === "receive" ? ["TextMessage", "BytesMessage", "Simple", "Any"] : ["TextMessage", "BytesMessage", "Simple"] }];
    const errors = [{ type: "AMQPPluginException", description: "The AMQP operation failed or its message configuration is invalid." }, { type: "AMQPConnectionException", description: "The broker connection failed or could not be recovered." }];
    if (op === "send") return { configuration: [resource, { ...f("destinationType", "RabbitMQ destination type", "select"), options: ["Queue", "Exchange"] }, ...destination.slice(0, 3), { ...f("exchangeType", "Exchange type", "select"), options: ["direct", "topic", "fanout", "headers"] }, f("exchangeName", "Exchange name"), f("routingKey", "Routing key"), { ...f("declareQueue", "Declare queue before sending", "boolean", "Declares the routing-key queue when the destination type is Queue. Clear it when the queue is managed by the broker administrator."), when: (config: any) => (config.destinationType || "Queue") === "Queue" }, { ...f("queueDurable", "Durable queue", "select", "Durability of a declared queue. Default follows the delivery mode (Persistent creates a durable queue)."), options: ["", "true", "false"], when: (config: any) => (config.destinationType || "Queue") === "Queue" && config.declareQueue !== false && config.declareQueue !== "false" }, ...message, f("getMessageID", "Get message ID", "boolean"), { ...f("deliveryMode", "Delivery mode", "select"), options: ["Persistent", "Non-Persistent"] }, f("expiration", "Expiration (msec)", "number"), f("priority", "Priority (0-9)", "number"), f("type", "Message type/property")], input: [d("userProperties", "User properties", "object"), d("deliveryMode", "Dynamic delivery mode"), d("messageID", "Message ID"), d("expiration", "Dynamic expiration", "integer"), d("priority", "Dynamic priority", "integer"), d("type", "Dynamic type"), d("contentType", "Content type"), d("sessionID", "Azure session ID"), d("correlationID", "Correlation ID"), d("exchangeName", "Dynamic exchange"), d("routingKey", "Dynamic routing key"), d("topicName", "Dynamic topic"), d("queueName", "Dynamic queue"), d("body", "Message body", "string|binary", true)], output: [d("sendResult", "Send succeeded", "boolean"), d("MessageId", "Broker message ID")], errors };
    if (op === "dead_letter") return { configuration: [resource, f("useRetry", "Use retry", "boolean"), f("totalTimeoutSeconds", "Total timeout (seconds)", "number"), f("maxAttempts", "Maximum attempts", "number"), f("backoffTimeMsec", "Backoff time (msec)", "number")], input: [d("settlementToken", "Settlement token", "string", true), d("deadLetterReason", "Dead-letter reason"), d("deadLetterErrorDescription", "Dead-letter error description"), d("useRetry", "Dynamic retry", "boolean"), d("totalTimeoutSeconds", "Dynamic total timeout", "integer"), d("maxAttempts", "Dynamic attempts", "integer"), d("backoffTimeMsec", "Dynamic backoff", "integer")], output: [d("status", "Dead-letter status"), d("settlementToken", "Settlement token"), d("messageId", "Processed message ID")], errors };
    return { configuration: [resource, ...destination, ...message, f("maxMessages", "Maximum messages", "number"), { ...f("acknowledgeMode", "Acknowledge mode", "select"), options: op === "receive" ? ["Auto", "Client", "Client or Dead Letter Queue"] : ["Auto", "Client"] }, { ...f("receiverMode", "Azure receiver mode", "select"), options: ["PeekLock", "ReceiveAndDelete"] }, f("getCorrelationID", "Get correlation ID", "boolean"), f("sessionEnabled", "Azure session enabled", "boolean"), { ...f("receiveType", "Session receive type", "select"), options: ["FirstAvailableSession", "SpecificSession", "AllAvailableSessions"] }, f("maxConcurrentSessions", "Maximum concurrent sessions", "number"), f("sessionId", "Specific session ID"), f("prefetchCount", "Prefetch count / credits", "number")], input: [d("queueName", "Dynamic queue"), d("topicName", "Dynamic topic"), d("subscriptionName", "Dynamic subscription")], output: [d("received", "Message received", "boolean"), d("UserProperties", "User properties", "object"), d("MessageProperties", "AMQP message properties", "object"), d("body", "Message body", "string|binary"), d("settlementToken", "Client/dead-letter settlement token"), d("ackId", "Confirm Message handle")], errors };
  }
  if (n.type === "snowflake") {
    const commonConfiguration: Field[] = [
      { ...f("resourceId", "Snowflake JDBC connection", "resource"), resourceType: "snowflake", required: true },
      f("entity", "Entity", "snowflake_entity", "Tables and views retrieved in the Snowflake connection Schema section."),
      f("timeout", "Activity timeout (seconds)", "number"),
      f("overrideDatabaseName", "Override database name"), f("overrideSchemaName", "Override schema name"),
      f("interpretEmptyStringAsNull", "Interpret empty string as NULL", "boolean"),
    ];
    const documentedErrors = [
      { type: "SNOWFLAKE_CONNECTION", description: "The Snowflake shared resource or connection pool is unavailable." },
      { type: "SNOWFLAKE_DATABASE_JDBC-500005", description: "Snowflake failed to create a prepared statement." },
      { type: "SNOWFLAKE_DATABASE_JDBC-500007", description: "Snowflake failed to bind prepared-statement parameters." },
      { type: "SNOWFLAKE_DATABASE_JDBC-500009", description: "Snowflake failed to execute the generated query." },
      { type: "SNOWFLAKE_DATABASE_JDBC-500013", description: "The activity could not generate its structured output." },
    ];
    if (op === "query") return {
      configuration: [...commonConfiguration, f("statement", "Snowflake SELECT statement", "textarea"), f("preparedParameters", "Prepared parameters [name:type]"), f("maximumRows", "Maximum rows (0 retrieves all)", "number")],
      input: [d("parameters", "Prepared statement parameters", "object")],
      output: [d("rows", "Query result records", "array"), d("rowCount", "Rows returned", "integer")],
      errors: [...documentedErrors, { type: "SNOWFLAKE_DATABASE_JDBC-500014", description: "Maximum Rows is negative." }],
    };
    if (op === "insert") return {
      configuration: [...commonConfiguration, f("createTableFromXsd", "Create table from XSD", "boolean"), f("schemaId", "Table XSD/schema"), f("tableName", "Table name"), f("valueColumns", "Values columns"), f("batchSize", "Batch size", "number"), f("faultOnBatchFailure", "Fault on batch failure", "boolean"), f("merge", "Merge existing records", "boolean"), f("mergeOnColumns", "Merge on columns")],
      input: [d("records", "Rows to insert", "array", true)],
      output: [d("rowsAttempted", "Rows attempted", "integer"), d("rowsAffected", "Rows affected", "integer"), d("batchFailures", "Batch failure details", "array")],
      errors: [...documentedErrors, { type: "SNOWFLAKE_DATABASE_JDBC-500016", description: "One or more insert batches failed." }, { type: "SNOWFLAKE_DATABASE_JDBC-500022", description: "Schema or table creation failed." }],
    };
    // Update and Delete without WHERE columns would affect every row once per
    // record; the runtime refuses that unless Allow all rows is selected.
    // Project validation (validateTaskDefinition) reports a missing WHERE clause.
    const whereColumns = f("parameterColumns", "WHERE / Parameter columns (required)", "text", "Comma-separated key columns for the WHERE clause. Required unless Merge or Allow all rows is selected.");
    const allowAllRows = f("allowAllRows", "Allow all rows (no WHERE clause)", "boolean", "Intentionally update or delete every table row for each record when no Parameter columns are set.");
    if (op === "update") return {
      configuration: [...commonConfiguration, f("valueColumns", "SET / Values columns"), whereColumns, allowAllRows, f("merge", "Insert when record does not exist", "boolean"), f("mergeOnColumns", "Merge on columns"), f("createTableIfNoneExists", "Create table if none exists", "boolean")],
      input: [d("records", "Rows containing values and parameters", "array", true)], output: [d("rowsAffected", "Rows affected", "integer")], errors: documentedErrors,
    };
    if (op === "delete") return {
      configuration: [...commonConfiguration, whereColumns, allowAllRows, f("merge", "Merge when record does not exist", "boolean"), f("mergeOnColumns", "Merge on columns"), f("createTableIfNoneExists", "Create table if none exists", "boolean")],
      input: [d("records", "Rows containing delete parameters", "array")], output: [d("rowsAffected", "Rows affected", "integer")], errors: documentedErrors,
    };
    return {
      configuration: [...commonConfiguration, f("createTableFromXsd", "Create table from XSD", "boolean"), f("schemaId", "Table XSD/schema"), f("tableName", "Table name"), { ...f("stageType", "Stage type", "select"), options: ["UserStage", "TableStage", "NamedStage", "AmazonS3"] }, f("namedStage", "Named stage / storage integration stage"), { ...f("fileFormat", "Amazon S3 file format", "select"), options: ["DelimitedFiles", "JSON", "AVRO", "ORC", "PARQUET", "XML"] }, f("validationMode", "Validation mode", "boolean"), f("purgeStageFiles", "Purge stage files", "boolean"), f("keepStageFiles", "Keep staged files after loading", "boolean", "By default MINA removes the files it staged once the load finishes. Select to keep them for auditing or reprocessing."), f("compressData", "Compress internal-stage data", "boolean"), { ...f("onError", "On error", "select"), options: ["CONTINUE", "SKIP_FILE", "SKIP_FILE_<num>", "SKIP_FILE_<num>%", "ABORT_STATEMENT"] }, f("skipFileErrorCount", "Skip file at error count", "number"), f("skipFileErrorPercentage", "Skip file at error percentage", "number"), f("merge", "Merge loaded records", "boolean"), f("mergeOnColumns", "Merge on columns")],
      input: [d("records", "Rows for an internal stage", "array"), d("filePath", "Local file for an internal stage", "string"), d("loadOptions", "Stage load options", "object")],
      output: [d("loadResults", "Per-file load results", "array"), d("loadResults.FILE", "Source file", "string"), d("loadResults.STATUS", "Load status", "string"), d("loadResults.ROWS_PARSED", "Rows parsed", "integer"), d("loadResults.ROWS_LOADED", "Rows loaded", "integer"), d("loadResults.ERRORS_SEEN", "Errors seen", "integer"), d("loadResults.FIRST_ERROR", "First error", "string"), d("loadResults.FIRST_ERROR_LINE", "First error line", "integer"), d("loadResults.FIRST_ERROR_CHARACTER", "First error character", "integer"), d("loadResults.FIRST_ERROR_COLUMN_NAME", "First error column", "string")],
      errors: [...documentedErrors, { type: "SNOWFLAKE_DATABASE_JDBC-500018", description: "Uploading data to the Snowflake stage failed." }, { type: "SNOWFLAKE_DATABASE_JDBC-500020", description: "Bulk-load validation found invalid data." }],
    };
  }
  if (n.type === "excel" && op === "write") {
    const toFile = (config: any) => config.outputMode === "file";
    return {
      configuration: [{ ...f("outputMode", "Output", "select", "Base64 returns the workbook bytes for a later activity. File writes an .xlsx file on the runtime host."), options: ["base64", "file"] },
        { ...f("filePath", "Workbook file path", "text", "Target .xlsx path on the runtime host. The folder must already exist."), when: toFile },
        { ...f("overwrite", "Overwrite an existing workbook", "boolean", "When cleared, an existing file is never replaced and the activity fails with EXCEL_WRITE."), when: toFile },
        f("sheetName", "Worksheet name", "text", "Worksheet for Records. Defaults to Sheet1. Map Worksheets to write several tabs."),
        f("columns", "Column order", "text", "Optional comma-separated column names. Blank writes every field in first-seen order."),
        f("includeHeader", "Write header row", "boolean", "Writes the column names as row 1 so Read Excel Workbook can use them as field names."),
        f("flattenNested", "Flatten nested objects", "boolean", "Writes nested objects as dotted columns such as customer.city. Read Excel Workbook rebuilds them with nested headers."),
        f("typedDates", "Write ISO dates as Excel dates", "boolean", "Text such as 2026-01-31 or 2026-01-31T10:15:00Z becomes an Excel date or date-time cell."),
        f("maxOutputBytes", "Maximum workbook bytes", "number", "Base64 output limit. Defaults to 50 MiB.")],
      input: [d("records", "Records", "array", false, "Rows as JSON objects. If not mapped, an array output from the previous activity is used."),
        d("sheets", "Worksheets", "array", false, "One entry per tab. Overrides Records and Worksheet name."), d("sheets.name", "Worksheet name"),
        d("sheets.records", "Worksheet records", "array"), d("sheets.columns", "Worksheet column order", "array")],
      output: [d("contentBase64", "Workbook bytes (Base64)", "base64"), d("filePath", "Written workbook path"), d("fileName", "Written workbook name"),
        d("sizeBytes", "Workbook bytes", "integer"), d("sheetCount", "Worksheet count", "integer"), d("sheets", "Worksheets", "array"),
        d("sheets.name", "Worksheet name"), d("sheets.rowCount", "Data rows written", "integer"), d("sheets.columnCount", "Columns written", "integer"), d("sheets.headers", "Column headers", "array")],
      errors: [{ type: "EXCEL_WRITE", description: "The records, worksheet names, cell values, size limit or output file were invalid, or the file already exists." }],
    };
  }
  if (n.type === "excel") return {
    configuration: [f("filePath", "Workbook file path", "text", "Reads .xlsx, .xlsm, or legacy .xls workbooks at runtime."), f("sheetName", "Worksheet name", "text", "Leave blank to return every worksheet/tab."), f("headerRow", "Header row", "number"), f("startRow", "First data row", "number"), f("maximumRows", "Maximum rows per sheet (0 = all)", "number"), f("dataOnly", "Return calculated cell values", "boolean"), f("nestedHeaders", "Convert dotted headers into nested JSON fields", "boolean"), f("skipBlankRows", "Skip blank rows", "boolean")],
    input: [d("filePath", "Dynamic workbook path", "string"), d("sheetName", "Dynamic worksheet/tab name", "string"), d("headerRow", "Dynamic header row", "integer"), d("startRow", "Dynamic first row", "integer"), d("maximumRows", "Dynamic maximum rows", "integer")],
    output: [d("workbook", "Workbook result", "object"), d("workbook.fileName", "Workbook file name"), d("workbook.sheetCount", "Worksheet count", "integer"), d("workbook.sheets", "Worksheets/tabs", "array"), d("workbook.sheets.name", "Worksheet name"), d("workbook.sheets.headers", "Column headers", "array"), d("workbook.sheets.rows", "Nested JSON row data", "array")],
    errors: [{ type: "EXCEL_READ", description: "The workbook, requested worksheet, or cell data could not be read." }],
  };
  if (n.type === "avro") {
    const parsing = op === "parse";
    return {
      configuration: parsing ? [] : [{...f("avroCodec", "Container compression", "select", "Use deflate for compressed containers or null for uncompressed containers and single values."), options:["null", "deflate"]}],
      input: [
        ...(parsing ? [d("avroBytes", "Avro data", "base64", false, "Map base64 data or a binary output from a previous activity. If omitted, reads the previous output.")]
          : [d("value", "Value or records", "json", false, "Map a value for datum mode or an array of records for container mode. If omitted, uses the previous output.")]),
        d("avroSchema", "Avro writer schema", "json", !n.config.avroSchemaId && (!parsing || ["datum", "single-object"].includes(n.config.avroMode)), "Map an Avro schema object or .avsc JSON text to override the selected project writer schema."),
        d("avroMode", "Avro mode", "string", false, "Override the default with container, datum, or single-object."),
        ...(parsing ? [d("avroReaderSchema", "Reader schema", "json", false, "Optional reader schema for Avro schema evolution. Avro applies reader defaults and field aliases.")]
          : [d("avroCodec", "Compression codec", "string", false, "Use null (default) or deflate for containers. Raw datums are uncompressed.")]),
      ],
      output: [
        ...(parsing ? [d("value", "Decoded value", "json", false, "An array of records for a container or one value for a raw datum.")]
          : [d("avroBytes", "Base64 Avro data", "base64", false, "Serialized Avro bytes encoded as base64 for mapping to a binary file or message."),
             d("byteCount", "Byte count", "integer", false, "Length of the Avro data before base64 encoding.")]),
        d("recordCount", "Record count", "integer", false, "Number of records processed for a container, or one for a raw datum."),
      ],
      errors: [{ type: parsing ? "AvroParseException" : "AvroRenderException", description: parsing
        ? "The Avro bytes or schemas could not be processed, or a safety limit was exceeded: 64 MiB input, 256 MiB decompressed container data, 100,000 records, or a writer schema with arrays of zero-byte items (null or empty records)."
        : "The Avro schemas or mapped values could not be processed." }],
    };
  }
  if (n.type === "xml" || n.type === "json" || n.type === "flat") {
    const format = n.type.toUpperCase();
    const parsing = op === "parse";
    const cfg = n.config || {};
    const bwJson = cfg.schemaType === "XSD" || cfg.schemaType === "Generic";
    const xsdJson = cfg.schemaType === "XSD";
    const textInput = cfg.inputStyle !== "Binary";
    const binaryInput = ["Binary", "Dynamic"].includes(cfg.inputStyle);
    const fileInput = ["File", "File path"].includes(cfg.inputSource);
    const inlineFormat = (field: Field) => ({ ...field, when: (c: any) => !c.dataFormatId });
    const fields: Field[] = [
        ...(n.type === "xml"
          ? [
              { ...f(parsing ? "inputStyle" : "outputStyle", parsing ? "Input style" : "Output style", "select"), options: parsing ? ["Text", "Binary", "Dynamic"] : ["Text", "Binary"] },
              f(parsing ? "validateOutput" : "validateInput", parsing ? "Validate parsed output" : "Validate input tree", "boolean"),
              ...(parsing ? [] : [f("encoding", "Encoding"), f("suppressXmlDeclaration", "Suppress XML declaration", "boolean"), f("prettyPrint", "Pretty print", "boolean"),
                f("formatUsingDefaultNamespacePrefix", "Use default namespace", "boolean"), f("rootElement", "XSD root override", "text", "Optional global element name. The first declared root is used by default.")]),
            ]
          : n.type === "json"
            ? [
                { ...f("schemaType", "Schema type", "select"), options: ["Native JSON", "Generic", "XSD"] },
                ...(cfg.schemaType === "Generic" ? [] : [f(parsing ? "validateOutput" : "validateInput", parsing ? "Validate parsed output" : "Validate input tree", "boolean")]),
                ...(bwJson ? [
                  { ...f("jsonStyle", "JSON root style", "select"), options: ["None", "JSON with Root", "Anonymous Array"] },
                  f("badgerfish", "Badgerfish conversion", "boolean", "Preserve XML namespace declarations, attributes and text in JSON."),
                  ...(parsing || xsdJson ? [f("rootElement", "XML root element", "text", xsdJson ? "Optional global XSD element name." : "Root name for JSON without a root property. Defaults to root.")] : []),
                  ...(parsing ? [f("useNullForEmptyValues", "Use null for empty values", "boolean", "Treat empty objects and arrays as null where there is an XML container; scalar strings, numbers and booleans are unchanged.")] : []),
                  ...(!parsing ? [f("useEmptyValuesForNull", "Use empty values for null", "boolean"),
                    f("emptyToNull", "Convert empty elements to null", "boolean"),
                    ...(xsdJson ? [] : [f("inferPrimitiveTypes", "Infer numeric and boolean values", "boolean")])] : []),
                  ...(xsdJson && parsing && cfg.validateOutput !== false ? [f("ignoreAdditionalJsonFields", "Ignore additional JSON fields", "boolean")] : []),
                ] : []),
                ...(parsing ? [{ ...f("duplicateKeyPolicy", "Duplicate keys", "select"), options: ["Last wins", "First wins", "Error"] }] : [
                  ...(!bwJson ? [{ ...f("rootStyle", "JSON root", "select"), options: ["With root", "Anonymous"] }, f("omitNulls", "Omit null fields", "boolean")] : []),
                  f("prettyPrint", "Pretty print", "boolean"), f("indent", "Indent spaces", "number"), f("asciiOnly", "Escape non-ASCII characters", "boolean")]),
              ]
            : [
                ...(parsing ? [
                  { ...f("inputSource", "Input source", "select"), options: ["String", "File path"] },
                  ...(fileInput || cfg.streaming ? [inlineFormat(f("fileEncoding", "File encoding", "text", "Defaults to UTF-8 with optional BOM detection."))] : []),
                  f("manualStartRecord", "Manually specify start record", "boolean", "Expose the zero-based start offset in Input. Otherwise a batch size advances the offset within the task."),
                  f("continueOnError", "Continue on record errors", "boolean", "Report type/column and malformed-quote errors, then continue using the selected bounded or physical-line recovery policy. Rejected rows are explicit; recovery is not a guarantee of business correctness."),
                ] : []),
                f("dataFormatId", "Shared Data Format", "dataFormat", "Choose a project JSON schema asset containing a dataFormat object, or configure the format inline."),
                ...(!parsing && cfg.streaming ? [inlineFormat(f("fileEncoding","Output file encoding","text","Encoding for streamed formatted text. JSON Lines input is always UTF-8."))] : []),
                f("nestedRecords", "Nested record structures", "boolean", "Map columns to nested objects/array positions with fieldPaths JSON Pointers. JSON-typed columns carry repeating children. A selected schema supplies nested paths."),
                f("streaming", "Stream large files", "boolean", "Parse files to JSON Lines or render JSON Lines to a formatted file in bounded batches. Output contains file/count metadata instead of the complete document."),
                f("groupRecords", "Group header/detail/trailer records", "boolean", "In streaming mode, use explicit role layouts and discriminators to parse/render one header, details and a trailer per bounded group."),
                f("wholeFileValidation", "Validate whole-file rules", "boolean", "Before publishing streamed output, check file counts/totals and disk-backed unique keys in wholeFileRules. The default rejected-record limit is zero."),
                f("wholeFileXsd", "Validate complete file against XSD", "boolean", "Stage the complete logical XML document and validate through EOF, including identity constraints across groups/batches. XSD validators may retain identity-key state."),
                f(parsing ? "validateOutput" : "validateInput", "Validate records against selected XSD", "boolean", "Validate the complete record XML against the selected XSD, including required fields, ranges and imported types. A missing XSD is an error. May also be mapped in Input formatOptions."),
                ...[
                ...(parsing ? [f("rootElement", "Output XML root element"), f("recordElement", "Output XML record element")] : []),
                { ...f("format", "Format", "select"), options: ["delimited", "fixed"] },
                f("delimiter", "Column separator"),
                { ...f("separatorRule", "Multi-character separator rule", "select"), options: ["single", "any-character"] },
                { ...f("lineSeparator", "Line separator", "select"), options: ["Auto", "LF", "CRLF", "CR"] },
                f("header", "First row is header", "boolean"),
                f("fields", "Field names", "text", "Unique nonempty comma-separated names, supplied automatically by an attached schema. Header columns bind types by matching name; strict mode requires the same field names, allowing a different order."),
                f("fieldTypes", "Field data types", "text", "Optional comma-separated types such as string, integer, decimal, boolean and json. Numbers use plain ASCII digits (no 1_000 or thousands separators); booleans accept true/false, yes/no, y/n or 1/0 and render as true/false. JSON columns carry nested objects or repeating child arrays without flattening them."),
                f("fieldPaths", "Nested column paths", "textarea", "JSON object mapping column names to JSON Pointers, for example {\"id\":\"/customer/id\",\"items\":\"/lines\"}. Use field type json for repeating children. Without overrides, dotted column names create nested objects."),
                f("recordLayouts", "Header/detail/trailer layouts", "textarea", "JSON header/detail/trailer role layouts with literal column or fixed-span matches, fields/types, trailerChecks and optional deriveTrailer. Group bytes/details are bounded."),
                f("wholeFileRules", "Whole-file validation rules", "textarea", "JSON min/max Records/Groups/Details, maxErrors, uniqueKeys and named totals with expected values. Optional rootAttributes supply complete-file XSD root attributes."),
                {...f("quoteRecovery", "Malformed quote recovery", "select", "With Continue on record errors, bounded mode replays lines after a rejected first line; physical-line mode treats each line as a record and disallows multiline fields."),options:["bounded","physical-line"]},
                f("maxRecordLines", "Maximum physical lines per record", "number", "Bounds multiline quoted records and recovery lookahead. Default 1000, maximum 10000."),
                f("streamBatchSize", "Streaming records per batch", "number", "Default 500; maximum 10000. The byte budget can end a batch earlier."),
                f("streamMaxBatchBytes", "Streaming batch byte budget", "number", "Default 8388608 bytes; maximum 67108864. Record byte limit must fit in this budget."),
                f("streamMaxRecordBytes", "Record byte limit", "number", "Streaming default 1048576 bytes; non-streaming default 67108864. Also bounds recovery lookahead and JSON Lines records."),
                f("widths", "Fixed field widths"),
                f("fieldOffsets", "Fixed field offsets", "text", "Optional zero-based start:end offsets (end excluded), one per field. Overrides widths."),
                f("lineLength", "Fixed line length including separator", "number"),
                f("fillCharacter", "Fixed-width fill character"),
                f("strictColumns", "Require exact record fields", "boolean", "Require exact column counts and matching header names. Rendering requires every declared field and rejects extras; fixed-width rendering also rejects values wider than their fields."),
                f("trimValues", "Trim parsed values", "boolean"),
                ...(parsing ? [{ ...f("blankLinePolicy", "Blank lines", "select"), options: ["Skip", "Stop", "Keep"] }] : []),
                f("includeFinalLineSeparator", "Append final line separator", "boolean"),
                ].map(inlineFormat),
              ]),
      ];
    const input = n.type === "xml" && parsing ? [
        ...(textInput ? [d("xmlString", "XML text", "string")] : []),
        ...(binaryInput ? [d("xmlBinary", "XML binary", "object"), d("xmlBinary.bytes", "Base64 XML bytes", "base64"), d("xmlBinary.forceEncoding", "Forced encoding"), d("xmlBinary.byteCount", "Byte count", "integer")] : []),
      ] : n.type === "xml" ? [d("value", "XML schema tree", "object"), d("xmlString", "Existing XML document", "string", false, "Map an XML document to validate and serialize it directly."), ...(cfg.outputStyle === "Binary" ? [d("byteEncoding", "Binary XML encoding", "string")] : [])] : n.type === "json" && parsing ? [d("jsonString", "JSON text", "string", true)] : n.type === "json" ? [
        ...(bwJson ? [d("xmlString", "XML text", "string")] : []), ...(cfg.schemaType === "Generic" ? [] : [d("value", bwJson ? "XML schema tree" : "JSON value", "any")]),
      ] : parsing ? [
        fileInput || cfg.streaming ? d("fileName", "Input file path", "string") : d("text", "Formatted data string", "string"),
        d("skipHeaderCharacters", "Header characters to skip", "integer"),
        ...(cfg.manualStartRecord ? [d("startRecord", "Zero-based record offset", "integer")] : []),
        d("noOfRecords", "Records to parse (-1 for all)", "integer"),
      ] : cfg.streaming ? [d("streamInputFile","Input JSON Lines file","string",true,"UTF-8 JSON Lines file containing one nested record object per line.")] : [d("records", "Data records", "array", true)];
    if(n.type==="flat" && cfg.streaming) input.push(d("streamOutputFile","Streaming output file","string",true,"Parse writes UTF-8 JSON Lines; Render writes formatted text using fileEncoding. The destination is atomically replaced on success."),...(parsing?[d("streamErrorFile","Rejected records JSON Lines file","string",false,"Optional bounded rejected-record diagnostics. Must differ from input/output.")]:[]));
    const design = new Set(["inputStyle", "outputStyle", "inputSource", "schemaType", "dataFormatId"]);
    const extra = n.type === "xml" ? (parsing
      ? [f("forceEncoding", "Fallback binary encoding"), f("encoding", "Legacy binary encoding")]
      : [f("cdataElements", "CDATA element paths", "text", "Map a comma-separated list of schema paths, such as order.notes.")])
      : n.type === "flat" ? [f("lineEnding", "Custom line ending", "text", "Map a custom line ending when no line separator is selected."), f("skipBlankLines", "Skip blank records", "boolean")] : [];
    const runtime = [...fields.filter(field => !design.has(field.key)), ...extra];
    return {
      configuration: [...fields, ...extra],
      input: [...input, ...runtime.map(field => d(`formatOptions.${field.key}`, field.label,
        field.type === "number" ? "integer" : field.type === "boolean" ? "boolean" : ["fieldPaths","recordLayouts","wholeFileRules"].includes(field.key) ? "object" : "string", false,
        field.options ? `Allowed values: ${field.options.join(", ")}.` : field.help))],
      output: n.type==="flat" && cfg.streaming ? [d("filePath","Output file path"),d("streamed","Streamed result","boolean"),d("recordCount","Records written","integer"),d("errorCount","Rejected records","integer"),d("batchCount","Batches processed","integer"),d("errorFile","Rejected records file"),d("groupCount","Completed groups","integer",false,"Number of header/detail/trailer groups emitted."),d("detailCount","Detail records","integer",false,"Accepted detail records across all groups."),d("sourceRecordCount","Physical role records","integer",false,"Accepted header/detail/trailer records."),
          d("validation","Whole-file validation summary","object",false,"Final counts, totals, uniqueness rules and complete-file XSD status; publication follows successful validation."),
          d("validation.valid","Validation succeeded","boolean",false,"True after all selected checks complete; failures raise an activity fault without publishing output."),
          d("validation.rulesValidated","File rules applied","boolean",false,"Whether configured whole-file count, total, error and uniqueness rules were enabled."),
          d("validation.xsdValidated","Complete XSD applied","boolean",false,"Whether the complete staged XML passed the selected XSD through EOF."),
          d("validation.recordCount","Accepted physical/logical records","integer",false,"Accepted HDT role records in grouped mode, or logical rows in ordinary mode."),
          d("validation.groupCount","Validated groups","integer",false,"Completed header/detail/trailer envelopes; zero for ordinary streaming."),
          d("validation.detailCount","Validated details","integer",false,"Accepted detail-role records; zero for ordinary streaming."),
          d("validation.totals","File control totals","object",false,"Named accumulated totals represented as decimal strings."),
          d("validation.uniqueKeyRules","Unique-key rules applied","integer",false,"Number of disk-backed composite uniqueness rules checked over the complete file."),
          d("done","Completed","boolean")] : parsing
        ? n.type === "json" && !bwJson
          ? [d("value", "Parsed JSON value", "json")]
          : [d("xml", n.type === "flat" ? "Parsed data XML" : "Parsed XML", "xml"),d("xmlString","XML text"),d("root","Root element"),d("value","Parsed tree","object"),...(n.type === "flat" ? [
            d("records","Typed records","array"),d("recordCount","Record count","integer"),d("fields","Field names","array"),
            d("Rows.schema","Parsed row structure","object"),d("ErrorRows.error","Rejected records","array"),d("ErrorRows.error.recordNumber","Record number","integer"),
            d("ErrorRows.error.message","Error message"),d("ErrorRows.error.raw","Raw record"),d("done","End of input","boolean"),d("nextRecord","Next record offset","integer"),
          ] : [])]
        : n.type === "xml" && cfg.outputStyle === "Binary" ? [d("xmlBytes","Base64 XML bytes","base64"),d("xmlBinary","XML binary","object"),d("xmlBinary.bytes","Base64 XML bytes","base64"),d("xmlBinary.byteCount","Byte count","integer"),d("binaryContent","Base64 XML bytes","base64"),d("bytes","Base64 XML bytes","base64"),d("byteCount","Byte count","integer"),d("encoding","Encoding")] : [d(n.type === "xml" ? "xmlString" : n.type === "json" ? "jsonString" : "text", `Rendered ${format} text`, "string"),d("content","Rendered content"),...(n.type === "flat" ? [d("Text","Formatted data text"),d("recordCount","Record count","integer")] : [])],
      // Fault types raised by backend/app/data_formats.py, so Catch can select them.
      errors: [
        parsing
          ? { type: n.type === "xml" ? "XMLParseException" : n.type === "json" ? "JSONParserException" : "ParseDataException", description: n.type === "flat" ? "The data cannot be parsed. The message names the record, line and field, for example: Record 3 (line 4): field 'qty': invalid integer 'x'." : `The ${format} input cannot be parsed.` }
          : { type: n.type === "xml" ? "XMLRenderException" : n.type === "json" ? "JSONRenderException" : "RenderDataException", description: n.type === "flat" ? "The records cannot be rendered; the message names the record (for example a non-finite number or a line break in a fixed-width field)." : n.type === "xml" ? "The value cannot be rendered as XML, for example an invalid element name or a control character XML 1.0 does not allow." : `The value cannot be rendered as ${format}.` },
        { type: "ValidationException", description: "The data does not conform to the selected schema, or a required schema is missing." },
        ...(n.type === "xml" ? [{ type: "UnsupportedEncodingException", description: "The configured character encoding is not supported." }] : []),
        ...(n.type === "xml" && parsing ? [{ type: "MissingByteCountException", description: "The XML byte count does not match the supplied bytes." }] : []),
        ...(n.type === "flat" ? [{ type: "BadDataFormatException", description: "The selected shared Data Format asset is not a valid dataFormat object." }] : []),
        ...(n.type === "flat" && parsing ? [{ type: "FileNotFoundException", description: "The input file name is missing or the file does not exist." }] : []),
      ],
    };
  }
  if (n.type === "ems" || n.type === "jms") {
    const jms = n.type === "jms", destinationKey = op.includes("queue") || op === "send" ? "queue" : op.includes("topic") || op === "publish" ? "topic" : "destination", jboss = jms && n.config?.variant === "jboss", resource = { ...f("resourceId", jboss ? "JBoss MQ connection" : jms ? "JMS connection" : "EMS connection", "resource"), resourceType: n.type, ...(jboss ? { resourceTypes: ["jboss"] } : {}), required: true },
      messageType = { ...f("messageType", "Message type", "select"), options: ["Text", "Bytes", "Map", "Object", "Object Ref", "Simple", "Stream", "XML Text"] },
      style = { ...f("messagingStyle", "Messaging style", "select"), options: ["Queue", "Topic", "Generic"] },
      ack = { ...f("acknowledgeMode", "Acknowledge mode", "select"), options: ["Auto", "Client", "Dups OK", "Explicit Client", "Explicit Client Dups OK", "Transactional"] },
      receiver = [resource, f("maxMessages", "Maximum messages per Get (1-10000)", "number", "Defaults to one. Batch Get returns up to this many messages within one total receive timeout."), style, { ...f(destinationKey, "Destination", "text", "Queue or topic name; choose an environment property or enter an expression."), propertyBrowse: true }, messageType, f("messageSelector", "JMS message selector"), ack, { ...f("maxSessions", "Session count", "number", "Resolved from the selected environment at runtime."), propertyBrowse: true }, { ...f("flowLimit", "Flow limit", "number", "Resolved from the selected environment at runtime."), propertyBrowse: true }, { ...f("receiveTimeout", "Receive timeout (ms)", "number", "Resolved from the selected environment at runtime."), propertyBrowse: true }],
      sender = [resource, style, f(destinationKey, "Destination"), messageType,
        { ...f("deliveryMode", "Delivery mode", "select"), options: ["Persistent", "Non-Persistent"] }, f("priority", "Priority (0-9)", "number"), f("expiration", "Expiration (ms)", "number"), f("correlationId", "JMS correlation ID"), f("replyTo", "Reply-to destination"), f("disableMessageId", "Disable JMS message ID", "boolean"), f("disableTimestamp", "Disable JMS timestamp", "boolean"), f("dynamicProperties", "JMS application / dynamic properties (JSON)", "textarea")];
    const configs: Record<string, Field[]> = {
      queue_receiver: receiver,
      topic_subscriber: [...receiver, f("durable", "Durable subscriber", "boolean"), f("subscriptionName", "Durable subscription name"), f("sharedSubscription", "Shared subscription", "boolean")],
      queue_sender: sender,
      topic_publisher: sender,
      send: sender,
      publish: sender,
      request_reply: [...sender, f("requestTimeout", "Request timeout (ms)", "number"), f("temporaryReplyDestination", "Use temporary reply destination", "boolean")],
      reply: [resource, style, f("destination", "Reply destination"), messageType, ...sender.slice(4).filter(field => field.key !== "replyTo")],
      get_queue_message: [resource, f("maxMessages", "Maximum messages (1-10000)", "number", "Defaults to one. Use bounded batches for bulk processing."), f("queue", "Queue name"), messageType, f("messageSelector", "JMS message selector"), ack, f("receiveTimeout", "Receive timeout (ms)", "number")],
      receive_message: [resource, style, f("destination", "Destination"), messageType, f("messageSelector", "JMS message selector"), ack, f("maxSessions", "Maximum sessions", "number"), f("flowLimit", "Flow limit", "number"), f("receiveTimeout", "Receive timeout (ms)", "number"), f("durable", "Durable subscription", "boolean"), f("subscriptionName", "Durable subscription name"), f("sharedSubscription", "Shared subscription", "boolean")],
      send_message: [resource, style, f("destination", "Destination"), messageType, ...sender.slice(4)],
      reply_message: [resource, style, f("destination", "Reply destination"), messageType, ...sender.slice(4).filter(field => field.key !== "replyTo")],
      wait_request: [resource, style, f("destination", "Destination"), messageType, f("messageSelector", "JMS message selector"), ack, f("receiveTimeout", "Receive timeout (ms)", "number")],
    };
    const receiving = ["queue_receiver", "topic_subscriber", "get_queue_message", "receive_message", "wait_request"].includes(op);
    return {
      configuration: configs[op] || [resource],
      input: receiving ? [] : [d("message", "JMS message body", "object|string|binary", true), d("destination", "Dynamic destination override"), d("dynamicProperties", "Dynamic JMS properties", "object"), d("headers", "JMS headers", "object"), ...(["reply", "reply_message"].includes(op) ? [d("requestAckId", "Request acknowledgement handle")] : [])],
      output: receiving ? [d("body", "JMS message body", "object|string|binary"), d("headers", "JMS standard headers", "object"), d("properties", "JMS application properties", "object"), d("ackId", "Client acknowledgement handle"), d("ackIds", "Batch acknowledgement handles", "array"), d("received", "Message received", "boolean"), d("correlationId", "Correlation ID"), d("replyTo", "Reply destination")] : op === "request_reply" ? [d("received", "Reply received", "boolean"), d("requestMessageId", "Request message ID"), d("body", "Reply message body", "object|string|binary"), d("headers", "Reply JMS headers", "object"), d("properties", "Reply properties", "object")] : [d("messageId", "JMS message ID"), d("destination", "Resolved destination"), d("timestamp", "JMS timestamp", "dateTime")],
      errors: [
        { type: "JMSInvalidInputException", description: "The JMS activity input is invalid." },
        { type: "JMSConnectionException", description: "The shared connection is missing or incomplete, or the JMS bridge could not reach the provider." },
        { type: "JMSMessageCreateException", description: "The configured JMS message could not be created." },
        { type: "JMSSessionCreateException", description: "A JMS session could not be created." },
        { type: receiving ? "JMSReceiveException" : "JMSSendException", description: `The JMS message could not be ${receiving ? "received" : "sent"}.` },
        { type: "ActivityTimedOutException", description: "The JMS operation reached its configured timeout." },
      ],
    };
  }
  if (n.type === "kafka") {
    const resource = { ...f("resourceId", "Kafka connection", "resource"), resourceType: "kafka", required: true },
      registry = [f("useRegistry", "Use Schema Registry", "boolean"), f("schemaRegistryUrl", "Schema Registry URL"), f("keySchemaSubject", "Key schema subject : version"), f("valueSchemaSubject", "Value schema subject : version")],
      serialization = [{ ...f("keySerializer", "Key serializer", "select"), options: ["String", "Byte Array", "Avro Schema", "JSON"] }, { ...f("valueSerializer", "Value serializer", "select"), options: ["String", "Byte Array", "Avro Schema", "JSON"] }, ...registry],
      consumerSerialization = [{ ...f("keyDeserializer", "Key deserializer", "select"), options: ["String", "Byte Array", "Avro Schema", "JSON"] }, { ...f("valueDeserializer", "Value deserializer", "select"), options: ["String", "Byte Array", "Avro Schema", "JSON"] }, ...registry],
      consumer = [resource, { ...f("groupId", "Consumer group ID"), propertyBrowse: true }, { ...f("topic", "Topic names", "text", "Separate multiple topic names with semicolons."), propertyBrowse: true }, f("assignCustomPartition", "Assign custom partitions", "boolean"), f("partitionIds", "Partition IDs / ranges"), f("consumerCount", "Consumer count", "number"), ...consumerSerialization, { ...f("acknowledgeMode", "Acknowledgement mode", "select"), options: ["Auto", "Manual"] }, f("enableAutoCommit", "Enable auto commit", "boolean"), { ...f("autoOffsetReset", "Auto offset reset", "select"), options: ["earliest", "latest", "error"] }, f("fetchMinBytes", "Fetch minimum bytes", "number"), f("maxPollRecords", "Maximum poll records", "number"), f("sessionTimeoutMs", "Session timeout (ms)", "number"), f("heartbeatIntervalMs", "Heartbeat interval (ms)", "number"), f("additionalProperties", "Additional consumer properties (JSON)", "textarea")],
      producer = [resource, { ...f("topic", "Topic name"), propertyBrowse: true }, f("assignCustomPartition", "Assign custom partition", "boolean"), f("partitionId", "Partition ID", "number"), ...serialization, f("waitForDelivery", "Wait for broker confirmation", "boolean", "Off uses Kafka's persistent buffered producer for maximum throughput. Enable only when this activity must return the broker partition and offset."), { ...f("acks", "Acknowledgements", "select"), options: ["all", "1", "0"] }, { ...f("compressionType", "Compression type", "select"), options: ["none", "gzip", "snappy", "lz4", "zstd"] }, f("retries", "Producer retries", "number"), f("bufferMemory", "Buffer memory (bytes)", "number"), f("batchSize", "Batch size", "number"), f("lingerMs", "Linger (ms)", "number"), f("maxRequestSize", "Maximum request size", "number"), f("transactionalId", "Transactional ID"), f("enableIdempotence", "Enable idempotence", "boolean"), f("additionalProperties", "Additional producer properties (JSON)", "textarea")];
    const configs: Record<string, Field[]> = {
      send: producer,
      publish: producer,
      receive: consumer,
      get: [...consumer, { ...f("seekPosition", "Seek position", "select"), options: ["current", "beginning", "end", "custom"] }, f("customOffset", "Custom offset", "number"), f("maxMessages", "Maximum messages", "number"), f("timeout", "Poll timeout (seconds)", "number")],
    };
    const receiving = ["receive", "get"].includes(op);
    return {
      configuration: configs[op] || [resource],
      input: receiving ? (op === "get" ? [d("topic", "Dynamic topic override"), d("partition", "Dynamic partition", "integer"), d("offset", "Dynamic offset", "long")] : []) : [d("message", "Kafka record value", "object|string|binary", true), d("key", "Kafka record key", "string|binary"), d("headers", "Kafka headers", "object"), d("topic", "Dynamic topic override"), d("partitionId", "Dynamic partition", "integer")],
      output: receiving ? [d("messages", "Kafka records", "array"), d("messages.data", "Record value", "any"), d("messages.key", "Record key"), d("messages.id", "Record ID"), d("messages.topic", "Record topic"), d("messages.partition", "Record partition", "integer"), d("messages.offset", "Record offset", "long"), d("messages.timestamp", "Record timestamp", "long"), d("messages.headers", "Record headers", "object"), d("count", "Record count", "integer"), d("topic", "Topic"), d("partition", "Partition", "integer"), d("offset", "Offset", "long"), d("timestamp", "Record timestamp", "dateTime"), d("headers", "Record headers", "object"), d("ackId", "Manual acknowledgement handle"), d("ackIds", "Batch acknowledgement handles", "array")] : [d("messageId", "Generated record ID"), d("topic", "Topic"), d("queued", "Accepted by the local Kafka producer", "boolean"), d("deliveryConfirmed", "Broker delivery confirmed before completion", "boolean"), d("publishLatencyMs", "Publisher activity latency in milliseconds", "number"), d("partition", "Broker partition (confirmation mode)", "integer"), d("offset", "Broker offset (confirmation mode)", "long"), d("timestamp", "Record timestamp", "dateTime")],
      errors: [
        { type: "KafkaConnectionException", description: "The Kafka connection or broker is unavailable." },
        { type: "KafkaSerializationException", description: "The record key or value could not be serialized/deserialized." },
        { type: "KafkaProducerException", description: "The producer could not publish the record." },
        { type: "KafkaConsumerException", description: "The consumer could not fetch or acknowledge records." },
        { type: "KafkaSchemaRegistryException", description: "The Avro schema or registry subject could not be resolved." },
      ],
    };
  }
  if (n.type === "pubsub") {
    const resource = { ...f("resourceId", "Google Pub/Sub connection", "resource"), resourceType: "pubsub", required: true };
    const receiving = op === "subscribe";
    return {
      configuration: receiving ? [resource, f("projectId", "Project ID override"), f("subscription", "Subscription ID"), f("sourceTopic", "Source topic (reference)", "text", "Use a subscription connected to this topic. Pub/Sub pulls messages by subscription ID."), f("maxMessages", "Maximum message fetch count", "number"), { ...f("acknowledgeMode", "Acknowledge mode", "select"), options: ["Auto", "Client"] }, f("receiveTimeout", "Receive timeout (seconds)", "number"), f("sequenceKey", "Sequence key expression"), f("customJobId", "Custom job ID expression")] : [resource, f("projectId", "Project ID override"), f("topic", "Topic ID"), f("orderingKey", "Ordering key"), f("waitForDelivery", "Wait for Google confirmation", "boolean", "Off queues through the persistent batched gRPC publisher for maximum throughput. Enable only when the flow requires Google's message ID."), f("publishTimeout", "Publish timeout (seconds)", "number"), f("batchMaxMessages", "Batch maximum messages", "number"), f("batchMaxBytes", "Batch maximum bytes", "number"), f("batchDelayThresholdMilliseconds", "Batch delay threshold (ms)", "number")],
      input: receiving ? [] : [d("data", "Message data", "string|binary", true, "Data or at least one attribute is required."), d("attributes", "Message attributes", "object"), d("topic", "Dynamic Topic ID")],
      output: receiving ? [d("MessageID", "Google message ID"), d("PublishTime", "Publish time", "dateTime"), d("Data", "Message data"), d("Attributes", "Message attributes", "object"), d("AckID", "Client acknowledgement handle"), d("ackId", "Acknowledgement handle"), d("ackIds", "Batch acknowledgement handles", "array"), d("messages", "Received messages", "array"), d("count", "Message count", "integer")] : [d("TopicName", "Published topic name"), d("MessageID", "Google or local queued message ID"), d("providerMessageId", "Google message ID when confirmation is enabled"), d("queued", "Accepted by local publisher", "boolean"), d("deliveryConfirmed", "Confirmed by Google", "boolean"), d("publishLatencyMs", "Activity enqueue latency (ms)", "number")],
      errors: receiving ? [{ type: "GooglePubSubPluginException", description: "The subscriber could not receive or acknowledge the message." }, { type: "GooglePubSubConnectionException", description: "The Google Pub/Sub connection is unavailable." }] : [{ type: "GooglePublisherException", description: "The message could not be published." }, { type: "GooglePubSubConnectionException", description: "The Google Pub/Sub connection is unavailable." }, { type: "PublisherInvalidInputException", description: "Publisher requires message data or at least one attribute." }],
    };
  }
  if (n.type === "sap") {
    const resource = {
        ...f("resourceId", "SAP ECC shared connection", "resource"),
        resourceType: "sap",
      },
      idoc = [
        f("idocType", "IDoc type fetched from SAP", "idoc", "IDoc metadata is provided by the selected SAP ECC shared connection."),
        f("extensionType", "Extension / CIM type"),
        f("release", "SAP release"),
      ],
      protocol = {
        ...f("invocationProtocol", "Invocation protocol", "select", "bgRFC is not supported by the MINA SAP bridge; a saved bgRFC value is rejected instead of running as synchronous RFC."),
        options: ["Request/Reply", "tRFC", "qRFC"],
      };
    const configs: Record<string, Field[]> = {
      dynamic_connection: [
        resource,
        {
          ...f("connectionType", "Connection type", "select"),
          options: [
            "dedicated",
            "logongroup",
            "snc",
            "sncwithlogongroup",
            "websocket",
          ],
        },
        f("transactional", "Transactional", "boolean"),
        f("terminateConnection", "Terminate connection", "boolean"),
        { ...f("commitOnTerminate", "Commit before termination", "boolean", "Otherwise a transactional session is rolled back when terminated."), when: (config: any) => !!config.terminateConnection },
        f("contextTimeout", "Session idle timeout (ms)", "number"),
        f("timeout", "Timeout (ms)", "number"),
      ],
      idoc_acknowledgment: [
        resource,
        f("functionName", "Acknowledgment RFC"),
        f("status", "SAP IDoc status"),
        f("successMessage", "Success message"),
        f("errorMessage", "Error message"),
      ],
      idoc_confirmation: [
        resource,
        f("confirmationMode", "Confirmation mode"),
        f("status", "SAP IDoc status"),
        f("destination", "Confirmation destination"),
        f("functionName", "Confirmation RFC"),
      ],
      idoc_converter: [
        resource,
        ...idoc,
        {
          ...f("idocOutputMode", "IDoc output mode", "select"),
          options: ["XML", "Raw"],
        },
      ],
      idoc_listener: [
        resource,
        { ...f("messagingSource", "Messaging source", "select", "Receive directly from SAP JCo or through an EMS/JMS/Kafka bridge."), options: ["NoMessaging", "EMS", "JMS", "Kafka"] },
        { ...f("messagingResourceId", "Messaging shared connection", "resource"), resourceTypes: [String(n.config?.messagingSource || "").toLowerCase()].filter((value) => ["ems", "jms", "kafka"].includes(value)), when: (config: any) => !["", "NoMessaging"].includes(config.messagingSource || "NoMessaging") },
        { ...f("messagingDestination", "Queue or topic", "text"), when: (config: any) => !["", "NoMessaging"].includes(config.messagingSource || "NoMessaging") },
        { ...f("tidManagerId", "SAP TID Manager resource", "text", "Managed by the SAP JCo durable TID store."), readOnly: true },
        { ...f("idocType", "IDoc type fetched from SAP", "idoc", "Inherited from the SAP shared connection metadata.") },
        { ...f("extensionType", "Extension / CIM type", "text", "Read from the selected SAP IDoc metadata."), readOnly: true },
        { ...f("release", "SAP release", "text", "Read from the selected SAP shared connection."), readOnly: true },
        { ...f("programId", "Program ID", "text", "Read from the selected SAP shared connection."), readOnly: true },
        { ...f("invocationProtocol", "Invocation protocol", "text", "IDoc inbound delivery uses transactional RFC (tRFC)."), readOnly: true },
      ],
      idoc_parser: [
        resource,
        f("sourceDestination", "IDoc source destination"),
        ...idoc,
        { ...f("idocEncoding", "Flat IDoc encoding", "text", "Java/Python charset name, for example UTF-8, windows-1252, or ISO-8859-1.") },
        { ...f("idocRecordDelimiter", "Flat record delimiter", "text", "Use an escaped delimiter such as \\r\\n or a custom token when SDATA can contain line breaks.") },
        { ...f("invalidCharacterPolicy", "Invalid byte policy", "select"), options: ["strict", "replace"] },
        { ...f("parserEngine", "Parser engine", "select", "Built-in is always available; SAP JIDocLib requires the licensed sapidoc3.jar."), options: ["Built-in", "SAP JIDocLib (when installed)"] },
        f("validateIdocType", "Reject mismatched IDoc type or extension", "boolean"),
        { ...f("idocOutputMode", "IDoc output format", "select"), options: ["JSON", "XML"] },
      ],
      idoc_reader: [
        resource,
        f("sourceDestination", "IDoc source destination"),
        ...idoc,
        f("confirmationMode", "Confirmation mode"),
      ],
      post_idoc: [
        resource,
        ...idoc,
        {
          ...f("idocInputMode", "IDoc delivery protocol", "select"),
          options: ["tRFC", "qRFC"],
        },
        { ...f("inputFormat", "IDoc payload format", "select"), options: ["XML", "Raw"] },
        f("confirmationMode", "Confirmation mode"),
        f("queueName", "SAP queue name"),
      ],
      idoc_renderer: [
        resource,
        ...idoc,
        {
          ...f("idocInputMode", "IDoc delivery protocol", "select"),
          options: ["tRFC", "qRFC"],
        },
      ],
      rfc_bapi_listener: [
        resource,
        f("functionName", "RFC / BAPI name"),
        protocol,
        f("programId", "Program ID"),
        f("gatewayHost", "Gateway host override"),
        f("gatewayService", "Gateway service override"),
        f("maximumConnections", "Maximum concurrent requests", "number"),
        f("maxPendingEvents", "Maximum buffered requests", "number"),
        f("ackTimeoutSeconds", "Reply / acknowledgement timeout (seconds)", "number"),
        {
          ...f("tidManagerId", "SAP TIDManager resource", "resource"),
          resourceType: "sap_tid",
        },
      ],
      invoke_rfc_bapi: [
        resource,
        f("functionName", "RFC / BAPI name"),
        protocol,
        f("queueName", "SAP queue name"),
        f("transactional", "Transactional", "boolean"),
        f("autoCommit", "Auto commit", "boolean"),
        f("contextEnd", "Context end", "boolean"),
        f("failOnBapiReturnError", "Fail on BAPI RETURN error", "boolean", "Raise SAP_BAPI_RETURN when RETURN holds a type E or A message; Auto commit then rolls back instead of committing."),
        f("timeout", "Timeout (ms)", "number", "Maximum wait for the SAP call; overrides the connection's timeoutSeconds."),
      ],
      reply_rfc_bapi: [
        resource,
        f("functionName", "RFC / BAPI name"),
        f("listenerActivity", "RFC BAPI Listener activity"),
      ],
      read_table: [
        resource,
        f("tableName", "SAP table / view"),
        f("fields", "Fields (comma separated)"),
        f("where", "ABAP WHERE clauses"),
        f("rowSkip", "Rows to skip", "number"),
        f("rowCount", "Maximum rows", "number"),
        f("delimiter", "Delimiter", "text", "One character. Leave empty to slice rows by the FIELDS offsets."),
        { ...f("readTableFunction", "Read function", "select", "RFC_READ_TABLE or a function with the same interface, such as BBP_RFC_READ_TABLE."), options: ["RFC_READ_TABLE", "BBP_RFC_READ_TABLE"] },
        f("convertTypes", "Convert dates and numbers", "boolean", "Return D fields as YYYY-MM-DD, T as HH:MM:SS, and integer/packed/float fields as numbers."),
      ],
    };
    const listener = ["idoc_listener", "rfc_bapi_listener"].includes(op),
      converter = ["idoc_converter", "idoc_parser"].includes(op),
      invoke = op === "invoke_rfc_bapi";
    // Optional caller-supplied tRFC/qRFC transaction ID (at most 24 characters).
    // Map the same ID on a retry so SAP discards the duplicate delivery.
    const sapTid = d("tid", "tRFC/qRFC transaction ID (optional, max 24 characters)", "string", false,
      "Leave unmapped to let MINA generate and reuse a TID for retries of the same message.");
    // The SAP_* fault types backend/app/sap.py raises (SAP_FAULT_TYPES), by operation.
    const sapFaultDescriptions: Record<string, string> = {
      SAP_CONFIGURATION: "The activity or connection settings are invalid, or the SAP JCo library is not installed.",
      SAP_CONNECTION: "The SAP JCo worker or destination could not be started or reached.",
      SAP_LOGON: "SAP rejected the logon (user, password, client, or SNC).",
      SAP_COMMUNICATION: "The RFC connection to SAP failed or was cancelled during the call.",
      SAP_TIMEOUT: "SAP did not answer within the activity timeout, or a reply arrived too late.",
      SAP_ABAP_EXCEPTION: "The RFC/BAPI raised an ABAP exception; the fault code is the exception name.",
      SAP_RFC_ERROR: "SAP or JCo reported another RFC error (system failure or unexpected response).",
      SAP_BAPI_RETURN: "The BAPI RETURN parameter holds a type E or A message; the code is ID/NUMBER.",
      SAP_SESSION: "The Dynamic Connection session is missing, expired, duplicated, or over the limit.",
      SAP_LISTENER: "There is no listener request to reply to, or the reply was already sent or could not be delivered.",
      SAP_IDOC_PARSE: "The IDoc could not be parsed or does not match the expected IDoc type.",
      SAP_IDOC_RENDER: "The IDoc could not be rendered into EDI_DC40/EDI_DD40 records.",
    };
    const sapRemoteFaults = ["SAP_CONFIGURATION", "SAP_CONNECTION", "SAP_LOGON", "SAP_COMMUNICATION", "SAP_TIMEOUT",
      "SAP_ABAP_EXCEPTION", "SAP_RFC_ERROR", "SAP_SESSION"];
    const sapFailOnReturn = [true, "true", "1", "yes", "on"].includes(typeof n.config?.failOnBapiReturnError === "string"
      ? n.config.failOnBapiReturnError.trim().toLowerCase() : n.config?.failOnBapiReturnError);
    const sapFaults = converter ? ["SAP_CONFIGURATION", "SAP_IDOC_PARSE",
        ...(String(n.config?.parserEngine || "").toLowerCase().startsWith("sap jidoc") ? ["SAP_CONNECTION", "SAP_TIMEOUT"] : [])]
      : op === "idoc_renderer" ? ["SAP_CONFIGURATION", "SAP_IDOC_RENDER"]
      : op === "reply_rfc_bapi" ? ["SAP_CONFIGURATION", "SAP_LISTENER", "SAP_TIMEOUT"]
      : listener ? ["SAP_CONFIGURATION", "SAP_CONNECTION", "SAP_LOGON", "SAP_COMMUNICATION", "SAP_LISTENER"]
      : ["post_idoc", "idoc_reader"].includes(op) ? [...sapRemoteFaults, "SAP_IDOC_RENDER"]
      : invoke && sapFailOnReturn ? [...sapRemoteFaults, "SAP_BAPI_RETURN"]
      : sapRemoteFaults;
    return {
      configuration: configs[op] || [resource],
      input: listener
        ? []
        : op === "dynamic_connection"
          ? [
              d("sessionID", "Session ID (required only when terminating)"),
              d("contextTimeout", "Transaction context timeout in milliseconds", "integer"),
              d("connectionType", "dedicated, logongroup, snc, sncwithlogongroup, or websocket"),
              d("applicationServerHost", "Application server host"),
              d("systemNumber", "System number"),
              d("messageServerHost", "Message server host"),
              d("systemId", "SAP system ID"),
              d("logonGroup", "SAP logon group"),
              d("client", "SAP client"),
              d("username", "SAP user"),
              d("password", "SAP password"),
              d("language", "Logon language"),
              d("sapRouter", "SAProuter string"),
              d("sncPartnerName", "SNC partner name"),
              d("sncLibraryPath", "SNC library path"),
              d("sncMyName", "SNC own name"),
              d("sncQop", "SNC quality of protection"),
            ]
        : converter
          ? [
              d("SAPIDoc", "SAP IDoc control record", "object"),
              d("IDoc", "Raw IDoc", "string|object"),
            ]
          : invoke
            ? [
                d("importParameters", "RFC import parameters", "object"),
                d("changingParameters", "RFC changing parameters", "object"),
                d("tableParameters", "RFC table parameters", "object"),
                d("sessionID", "Dynamic connection session ID"),
                sapTid,
              ]
            : op === "read_table"
              ? [
                  d("where", "Dynamic filter clauses", "array"),
                  d("fields", "Dynamic field list", "array"),
                ]
              : [
                  d("payload", "SAP activity payload", "object", true),
                  d("sessionID", "Dynamic connection session ID"),
                  ...(op === "post_idoc" ? [sapTid] : []),
                ],
      output: listener
        ? op === "rfc_bapi_listener" ? [
            d("RfcRequest", "RFC/BAPI request", "object"),
            d("imports", "RFC import parameters", "object"),
            d("changing", "RFC changing parameters", "object"),
            d("tables", "RFC table parameters", "object"),
            d("functionName", "Invoked RFC/BAPI"),
            d("invocationProtocol", "Invocation protocol"),
            d("TID", "Transaction ID"),
            d("CPIC_ID", "SAP connection ID"),
          ] : [
            d("SAPIDoc", "IDoc/RFC metadata", "object"),
            d("controlRecord", "SAP IDoc control record", "object"),
            d("payload", "Inbound SAP payload (XML)", "string"),
            d("TID", "Transaction ID"),
          ]
        : converter
          ? [
              ...(n.config?.idocOutputMode === "XML" ? [d("IDocXML", "Parsed IDoc XML", "string")] : [d("SAPIDoc", "Parsed IDoc JSON", "object")]),
              d("format", "Output format"),
            ]
          : op === "idoc_renderer"
            ? [
                d("rawIDoc", "Rendered IDoc", "object"),
                d("rawIDoc.control", "Control record", "object"),
                d("rawIDoc.data", "Segment records", "object[]"),
                d("rawIDoc.data.SEGNAM", "Segment name"),
                d("rawIDoc.data.SEGNUM", "Segment number"),
                d("rawIDoc.data.PSGNUM", "Parent segment number"),
                d("rawIDoc.data.HLEVEL", "Hierarchy level"),
                d("rawIDoc.data.MANDT", "SAP client"),
                d("rawIDoc.data.DOCNUM", "Document number"),
                d("rawIDoc.data.SDATA", "Segment data"),
                d("SAPIDoc", "Rendered IDoc envelope", "object"),
                d("format", "Output format"),
                d("idocType", "IDoc basic type"),
              ]
          : op === "read_table"
            ? [
                d("rows", "SAP table rows", "array"),
                d("fields", "Field metadata", "array"),
              ]
            : op === "dynamic_connection"
              ? [
                  d("sessionID", "Dynamic SAP session ID"),
                  d("connected", "Connection status", "boolean"),
                  d("transactional", "Transaction mode", "boolean"),
                ]
              : [
                  d("result", "SAP response", "object"),
                  d("successful", "Completion status", "boolean"),
                ],
      errors: sapFaults.map(type => ({type, description: sapFaultDescriptions[type]})),
    };
  }
  const streamPaths = stream.streamEnabled ? [
    d("streamInputFile", "Streaming input file", "string", !stream.streamInputFile),
    d("streamOutputFile", "Streaming output file", "string", !stream.streamOutputFile),
  ] : [];
  const streamOutput = [d("streamed", "Streamed", "boolean"), d("recordsWritten", "Records written", "integer"),
    d("outputFile", "Output file", "string"), d("outputFormat", "Output format", "string")];
  if (isMapperActivity(n.type))
    return {
      configuration: [],
      input: stream.streamEnabled ? streamPaths : [d("source", "Source document", "object", true)],
      output: stream.streamEnabled ? streamOutput : [d("result", "Mapped document", "object")],
      errors: [
        { type: "MAPPING", description: "A mapping expression failed." },
        {
          type: "SCHEMA_VALIDATION",
          description: "The mapped output violates its target schema.",
        },
      ],
    };
  if (n.type === "script_transform")
    return {
      configuration: [],
      input: [d("payload", "Payload", "object"), d("attributes", "Input attributes", "object"), d("variables", "Transform variables", "object"), ...streamPaths],
      output: stream.streamEnabled ? streamOutput : [d("result", "Transformed payload", "object")],
      errors: [
        { type: "SCRIPT_TRANSFORM_SYNTAX", description: "The transform script could not be parsed." },
        { type: "SCRIPT_TRANSFORM_EXECUTION", description: "A selector, function, coercion, or collection operation failed." },
        { type: "SCRIPT_TRANSFORM_OUTPUT", description: "The transformed value cannot be rendered in the requested MIME type." },
      ],
    };
  if (n.type === "log")
    return {
      configuration: [
        {
          ...f("level", "Log level", "select"),
          options: ["DEBUG", "INFO", "WARN", "ERROR"],
        },
        f("message", "Message template"),
        f("includePayload", "Include payload", "boolean"),
        f("maskSensitive", "Mask secrets and sensitive fields", "boolean"),
        f("logPayloadLimit", "Payload size limit (characters, 0 = no limit)", "number"),
      ],
      input: [
        d("message", "Message expression"),
        d("payload", "Payload", "any", false, "Map a value or enter a text/expression; objects are rendered into the log as structured JSON."),
        d("fields", "Business fields", "object", false, "Searchable fields attached to this log entry, such as orderId or customer."),
      ],
      output: [d("payload", "Unchanged payload", "object")],
      errors: [
        {
          type: "LOGGING",
          description: "The message or payload could not be written to the log, for example a value that cannot be converted to text.",
        },
      ],
    };
  if (n.type === "java")
    return {
      configuration: [
        { ...f("mode", "Source mode", "select"), options: ["JAR / class", "Inline source"] },
        { ...f("artifactPath", "JAR, .class, or .java", "artifact"), artifactType: "java" },
        f("className", "Fully qualified Java class"),
        f("method", "Method"),
        f("instantiate", "Instantiate class", "boolean"),
        f("sourceCode", "Inline Java source", "textarea"),
        f("timeout", "Timeout seconds", "number"),
      ],
      input: [d("parameters", "Method parameters", "array"), d("payload", "JSON input", "object")],
      output: [d("methodReturnValue", "Method return value", "object"), d("className", "Invoked class"), d("method", "Invoked method")],
      errors: [
        {
          type: "JAVA_CLASS_NOT_FOUND",
          description: "The configured class or JAR cannot be loaded.",
        },
        {
          type: "JAVA_INVOCATION",
          description: "The Java method threw an exception.",
        },
        {
          type: "JAVA_TIMEOUT",
          description: "The worker exceeded its timeout.",
        },
      ],
    };
  if (n.type === "python")
    return {
      configuration: [
        { ...f("mode", "Source mode", "select"), options: ["Python file / package", "Inline source"] },
        { ...f("artifactPath", ".py, .zip, or .whl", "artifact"), artifactType: "python" },
        f("moduleName", "Module name"), f("function", "Function"), f("sourceCode", "Inline Python source", "textarea"), f("timeout", "Timeout seconds", "number"),
      ],
      input: [d("parameters", "Function parameters", "array"), d("payload", "JSON input", "object")],
      output: [d("result", "Python result", "object"), d("module", "Loaded module"), d("function", "Invoked function")],
      errors: [{ type: "PYTHON_IMPORT", description: "The module or package could not be imported." }, { type: "PYTHON_INVOCATION", description: "The selected Python function raised an exception." }],
    };
  // Integration patterns (backend/app/integration_patterns.py). Error types are the exact fault types a typed Catch matches.
  if (n.type === "basic" && ["cache_get", "cache_put", "cache_delete", "rate_limit", "claim_check_store", "claim_check_retrieve", "claim_check_delete", "resequence"].includes(op)) {
    const redisFields = (store: (config: any) => boolean): Field[] => [
      { ...f("redisUrl", "Redis connection URL", "text", "redis:// or rediss:// URL used by the Redis store. Bind it to an environment property; deployment packages blank literal values."), propertyBrowse: true, when: store },
      { ...f("redisTimeoutSeconds", "Redis timeout (seconds)", "number", "Redis connection and socket timeout from 0.1 to 30 seconds. Defaults to 3."), when: store },
    ];
    const cacheStore = (when?: (config: any) => boolean): Field[] => [
      { ...f("cacheStore", "Cache store", "select", "memory keeps a bounded LRU in this runtime process. redis shares entries across runtime instances."), options: ["memory", "redis"], ...(when ? { when } : {}) },
      ...redisFields(config => (!when || when(config)) && config?.cacheStore === "redis"),
    ];
    const cacheNamespace = f("cacheNamespace", "Cache namespace", "text", "Separates independent caches within one application. Defaults to default.");
    const cacheKey = d("cacheKey", "Cache key", "string", true, "Key of up to 1,024 characters. Entries are scoped to this application and environment.");
    const cacheIdentity = [d("key", "Cache key"), d("namespace", "Cache namespace", "string", false, "Namespace that held the entry.")];
    const cacheErrors = [
      { type: "CACHE_CONFIGURATION", description: "The key, namespace, TTL, store or value is invalid. Cached values must be JSON." },
      { type: "CACHE_VALUE_TOO_LARGE", description: "The encoded value exceeds Maximum value bytes or the cache byte capacity." },
      { type: "CACHE_UNAVAILABLE", description: "The Redis store could not be reached or returned an unreadable value." },
    ];
    const expiresAt = d("expiresAt", "Expiry time (UTC)", "dateTime", false, "ISO 8601 expiry time, or null when the entry does not expire.");
    if (op.startsWith("cache_")) {
      const put = op === "cache_put";
      return {
        configuration: [cacheNamespace, ...(put ? [
          f("ttlSeconds", "Time to live (seconds)", "number", "Seconds before the entry expires. Zero keeps it until it is evicted or deleted. Defaults to 300."),
          f("maxValueBytes", "Maximum value bytes", "number", "Largest JSON-encoded value to accept, up to 16 MiB. Defaults to 1 MiB."),
          f("onlyIfAbsent", "Store only if absent", "boolean", "Keep an existing live entry and return stored false."),
        ] : []), ...cacheStore()],
        input: [cacheKey, ...(put ? [d("value", "Cached value", "any", true, "JSON value to cache. Decimal numbers keep every digit. Map binary content as Base64 text.")] : [])],
        output: op === "cache_get"
          ? [d("hit", "Cache hit", "boolean", false, "False when the key is absent or expired."), d("value", "Cached value", "any", false, "The cached JSON value, or null on a miss."), ...cacheIdentity, expiresAt]
          : put ? [d("stored", "Value stored", "boolean", false, "False when Store only if absent kept an existing entry."), ...cacheIdentity, expiresAt]
            : [d("deleted", "Entry deleted", "boolean", false, "False when no live entry existed."), ...cacheIdentity],
        errors: cacheErrors,
      };
    }
    if (op === "rate_limit") {
      return {
        configuration: [
          f("rateLimitKey", "Rate limit key", "text", "Bucket name. Jobs of this application that use the same key share one bucket. Defaults to default."),
          { ...f("ratePerSecond", "Rate (permits per second)", "number", "Sustained permits per second. Use a fraction for slower rates, for example 0.5 for one call every two seconds."), required: true },
          f("burst", "Burst size", "number", "Permits available at once after an idle period. Defaults to the rate rounded up, at least one."),
          f("cost", "Permits per call", "number", "Permits each execution consumes, from 1 to the burst size. Defaults to 1."),
          { ...f("rateLimitMode", "When the limit is reached", "select", "wait delays the job until a permit is available; reject raises RATE_LIMITED with the retry time."), options: ["wait", "reject"] },
          { ...f("maxWaitSeconds", "Maximum wait (seconds)", "number", "Longest wait in wait mode, up to 3600 seconds. A longer wait raises RATE_LIMITED. Defaults to 30."), when: (config: any) => config?.rateLimitMode !== "reject" },
          { ...f("rateLimitStore", "Rate limit store", "select", "memory shares buckets inside this runtime process. redis uses an atomic Lua script so every runtime instance shares the bucket."), options: ["memory", "redis"] },
          ...redisFields(config => config?.rateLimitStore === "redis"),
        ],
        input: [],
        output: [d("allowed", "Permit granted", "boolean"), d("key", "Rate limit key"), d("mode", "Limit mode"), d("store", "Rate limit store", "string", false, "memory or redis: the store that granted the permit."),
          d("waitedMilliseconds", "Wait (milliseconds)", "number", false, "Time this execution waited for its permit."),
          d("remainingTokens", "Remaining permits", "number", false, "Permits left in the bucket after this call.")],
        errors: [
          { type: "RATE_LIMITED", description: "No permit was available within the allowed wait. Details contain retryAfterMilliseconds and retryAfterSeconds." },
          { type: "RATE_LIMIT_CONFIGURATION", description: "The rate, burst, cost, mode, wait or store setting is invalid." },
          { type: "RATE_LIMIT_UNAVAILABLE", description: "The Redis store is unreachable or the in-process key capacity is exhausted." },
        ],
      };
    }
    if (op.startsWith("claim_check_")) {
      const store = op === "claim_check_store";
      const storeIs = (name: string) => (config: any) => (config?.claimStore || (store ? "directory" : "")) === name || (!store && !config?.claimStore);
      const location: Field[] = [
        { ...f("claimDirectory", "Claim directory", "text", "Runtime folder for claim files. Defaults to MINA_CLAIM_CHECK_DIR or the MINA data folder. Every application that retrieves the claim must use the same folder."), when: storeIs("directory") },
        { ...f("bucket", "S3 bucket", "text", "Bucket that holds claim objects. Use a lifecycle rule to remove abandoned claims."), when: storeIs("s3") },
        { ...f("region", "AWS region", "text", "AWS region of the bucket. Leave empty to use the runtime AWS configuration."), when: storeIs("s3") },
        { ...f("objectPrefix", "Object key prefix", "text", "Prefix for claim object keys. Defaults to mina-claim-check/."), when: storeIs("s3") },
        ...cacheStore(storeIs("cache")),
      ];
      const ticket = d("ticket", "Claim ticket", "object", true, "Ticket returned by Claim Check Store, as an object or JSON text.");
      return {
        configuration: [
          { ...f("claimStore", "Claim store", "select", store ? "directory writes atomic files on the runtime host, s3 writes objects, cache uses the cache store with the claim TTL." : "Leave empty to use the store named in the ticket."), options: store ? ["directory", "s3", "cache"] : ["", "directory", "s3", "cache"] },
          ...location,
          ...(store ? [
            f("ttlSeconds", "Claim lifetime (seconds)", "number", "Seconds until the claim expires. Zero keeps it until it is deleted. Defaults to 86400."),
            f("maxBytes", "Maximum payload bytes", "number", "Largest payload to store, up to 256 MiB. Defaults to 16 MiB. The cache store accepts about 12 MiB."),
          ] : op === "claim_check_retrieve" ? [f("deleteOnRetrieve", "Delete after retrieval", "boolean", "Remove the claim after it has passed its integrity check.")] : []),
        ],
        input: store
          ? [d("payload", "Payload to store", "any", false, "JSON value or text. Defaults to the previous activity output."), d("contentBase64", "Binary content (Base64)", "base64", false, "Binary payload. Takes precedence over Payload to store."), d("contentType", "Content type", "string", false, "Optional media type recorded with the claim.")]
          : [ticket],
        output: store
          ? [d("ticket", "Claim ticket", "object", false, "Small reference to pass on instead of the payload."), d("ticket.id", "Ticket ID"), d("ticket.store", "Claim store", "string", false, "directory, s3 or cache: where the payload is kept."),
            d("ticket.size", "Payload bytes", "integer"), d("ticket.sha256", "SHA-256 checksum", "string", false, "Hex SHA-256 of the stored bytes. Retrieval checks it."), d("ticket.expires", "Expiry time (UTC)", "dateTime", false, "Null when the claim does not expire."),
            d("ticket.contentKind", "Content kind", "string", false, "json, text or binary."), d("ticket.contentType", "Content type"), d("id", "Ticket ID")]
          : op === "claim_check_retrieve"
            ? [d("payload", "Retrieved payload", "any", false, "The JSON value or text. Null for binary content."), d("contentBase64", "Binary content (Base64)", "base64", false, "Set for binary claims."),
              d("size", "Payload bytes", "integer"), d("sha256", "SHA-256 checksum", "string", false, "Hex SHA-256 of the retrieved bytes, verified against the ticket."), d("contentKind", "Content kind", "string", false, "json, text or binary."), d("contentType", "Content type"),
              d("deleted", "Claim deleted", "boolean"), d("id", "Ticket ID")]
            : [d("deleted", "Claim deleted", "boolean", false, "False when the claim did not exist."), d("id", "Ticket ID")],
        errors: [
          { type: "CLAIM_CHECK_NOT_FOUND", description: "The claim does not exist, was deleted or has expired." },
          { type: "CLAIM_CHECK_INTEGRITY", description: "The stored payload or the ticket checksum does not match." },
          { type: "CLAIM_CHECK_INVALID_TICKET", description: "The ticket is malformed, names another store or contains an unsafe ID." },
          { type: "CLAIM_CHECK_CONFIGURATION", description: "A store, size, lifetime or payload setting is invalid." },
          { type: "CLAIM_CHECK_STORE", description: "The directory, S3 bucket or cache store could not be read or written." },
        ].filter(error => store ? !["CLAIM_CHECK_NOT_FOUND", "CLAIM_CHECK_INTEGRITY", "CLAIM_CHECK_INVALID_TICKET"].includes(error.type) : true),
      };
    }
    const repeating = (key: string, label: string, help: string) => ({ ...d(key, label, "object[]", false, help), minOccurs: "0", maxOccurs: "unbounded", repeating: true });
    return {
      configuration: [
        f("stateFile", "Durable state file", "text", "SQLite message-state file. Defaults to MINA_MESSAGE_STATE_FILE or the MINA data folder."),
        f("namespace", "Resequence namespace", "text", "Separates independent resequencers in one application. Defaults to default."),
        { ...f("action", "Resequence action", "select", "submit adds a message. release_expired only checks gap timeouts. flush releases everything buffered, skipping gaps."), options: ["submit", "release_expired", "flush"] },
        f("firstSequence", "First sequence number", "number", "Sequence number expected first for a new correlation key. Defaults to 1."),
        f("maxBuffered", "Maximum buffered messages", "number", "Out-of-order messages held per correlation key, up to 10,000. Defaults to 1,000."),
        f("maxBufferedBytes", "Maximum buffered bytes", "number", "Payload bytes held per correlation key. Defaults to 64 MiB."),
        f("gapTimeoutSeconds", "Gap timeout (seconds)", "number", "How long a missing sequence number may block later messages before it is skipped. Defaults to 300."),
        f("groupRetentionSeconds", "Idle key retention (seconds)", "number", "Forget an empty correlation key after this idle time. Defaults to 7 days."),
      ],
      input: [d("correlationKey", "Correlation key", "string", true, "Messages with the same key are released in sequence order."),
        d("sequenceNumber", "Sequence number", "integer", false, "Whole number from 0 to 2^53-1. Required for submit."),
        d("payload", "Message payload", "any", false, "JSON message to buffer. Defaults to the previous activity output.")],
      output: [
        repeating("released", "Released messages", "Messages released by this call, in sequence order."),
        d("released.sequence", "Sequence number", "integer"), d("released.payload", "Message payload", "any"),
        d("records", "Released payloads", "array", false, "Payloads of the released messages, in order."),
        d("count", "Released count", "integer"), d("nextSequence", "Next expected sequence", "integer", false, "Sequence number the resequencer waits for next for this key."),
        d("buffered", "Buffered messages", "integer", false, "Messages still waiting for a missing sequence number."),
        d("duplicate", "Duplicate message", "boolean", false, "True when this sequence number is already buffered."),
        d("late", "Late message", "boolean", false, "True when this sequence number was already released or skipped."),
        d("gapTimedOut", "Gap timed out", "boolean", false, "True when a missing sequence number was skipped because the gap timeout passed."),
        repeating("skipped", "Skipped sequence ranges", "Missing sequence numbers skipped after a gap timeout or flush."),
        d("skipped.from", "First skipped number", "integer"), d("skipped.to", "Last skipped number", "integer"),
        d("correlationKey", "Correlation key"),
      ],
      errors: [
        { type: "RESEQUENCE_BUFFER_FULL", description: "The correlation key already holds the maximum buffered messages or bytes." },
        { type: "RESEQUENCE_CONFIGURATION", description: "The key, sequence number, action, limits or payload are invalid." },
        { type: "RESEQUENCE_STORE", description: "The SQLite message-state file is unavailable, corrupt or busy." },
      ],
    };
  }
  if (n.type === "basic" && ["watermark_read", "watermark_save"].includes(op)) {
    const save = op === "watermark_save";
    return {
      configuration: [
        { ...f("watermarkNamespace", "Watermark namespace", "text", "Use the same namespace in both activities. Choose a different namespace for independent integrations."), required: true },
        f("watermarkStore", "Watermark store file", "text", "Optional runtime-local SQLite path. Both activities must use the same file."),
      ],
      input: [
        d("watermarkKey", "Watermark key", "string", true),
        d("watermarkStore", "Watermark store file override", "string", false, "Optional runtime path. Overrides the configured store for this execution."),
        ...(save ? [
          d("expectedVersion", "Expected version", "integer", true, "Map Version from Read Watermark. Version zero means the key is absent."),
          d("watermark", "New watermark value", "any", true),
        ] : []),
      ],
      output: [
        ...(save ? [d("saved", "Watermark saved", "boolean", false, "False when another execution changed the version.")] : []),
        d("found", "Watermark exists", "boolean", false, "False when this namespace and key have never been saved."),
        d("version", "Watermark version", "integer", false, "Zero when absent. Otherwise, map this version to Save Watermark."),
        d("watermark", "Current watermark value", "any"),
        d("updatedAt", "Last saved time (UTC)", "dateTime", false, "ISO 8601 time of the last successful save, or null when absent."),
      ],
      errors: [{ type: "WatermarkStateError", description: "Invalid key, version or value, or the watermark store is unavailable." }],
    };
  }
  if (n.type === "basic" && ["pack_zip_payload", "unpack_zip_payload"].includes(op)) {
    const pack = op === "pack_zip_payload";
    const entries = { ...d("entries", "Archive entries", "object[]", pack, "Map a collection or add one entry per file."),
      minOccurs: "0", maxOccurs: "unbounded", repeating: true };
    const entryPath = d("entries.entryPath", "Relative entry path", "string", pack, "Use forward slashes for nested paths.");
    const entryBytes = d("entries.binaryContent", "Base64 file content", "base64", false, "Map Base64 bytes. When packing, map either text or Base64 for each entry.");
    return {
      configuration: [
        ...(pack ? [f("payloadCompressionLevel", "Compression level (0–9)", "number")] : []),
        f("maxArchiveEntries", "Maximum archive entries", "number"),
        f("maxPayloadInputBytes", "Maximum input bytes", "number"), f("maxPayloadOutputBytes", "Maximum output bytes", "number"),
      ],
      input: [
        ...(pack ? [entries, entryPath, d("entries.textContent", "UTF-8 text content", "string"), entryBytes,
          d("payloadCompressionLevel", "Compression level (0–9)", "integer", false, "Zero stores files without compression. The default is six.")]
          : [d("payload", "ZIP bytes (Base64)", "base64", true)]),
        d("maxArchiveEntries", "Maximum archive entries", "integer", false, "Defaults to 256. Supports up to 4,096 entries."),
        d("maxPayloadInputBytes", "Maximum input bytes", "integer"),
        d("maxPayloadOutputBytes", "Maximum output bytes", "integer"),
      ],
      output: [
        ...(pack ? [d("binaryContent", "ZIP bytes (Base64)", "base64")]
          : [entries, entryPath, entryBytes, d("entries.byteCount", "File size in bytes", "integer")]),
        d("entryCount", "File count", "integer"),
        d("inputBytes", "Input bytes", "integer"),
        d("outputBytes", "Output bytes", "integer"),
      ],
      errors: [{ type: "PayloadCodecError", description: "The entry paths, content, ZIP format, or configured limits did not validate." }],
    };
  }
  if (n.type === "basic" && ["compress_payload", "decompress_payload", "transcode_payload_text"].includes(op)) {
    const compress = op === "compress_payload", transcode = op === "transcode_payload_text";
    const encodings = ["UTF-8", "UTF-16LE", "UTF-16BE", "ISO-8859-1", "Windows-1252", "EBCDIC-CP037"];
    const configuration: Field[] = transcode ? [
      { ...f("sourceEncoding", "Source encoding", "select"), options: encodings },
      { ...f("targetEncoding", "Target encoding", "select"), options: encodings },
    ] : [
      { ...f("payloadCompression", "Compression format", "select"), options: ["GZIP", "Zlib"] },
      ...(compress ? [
        { ...f("payloadSourceFormat", "Input representation", "select"), options: ["Text", "Base64"] },
        { ...f("sourceEncoding", "Source encoding", "select"), options: encodings, when: (config: any) => config.payloadSourceFormat !== "Base64" },
      ] : [
        { ...f("payloadResultFormat", "Output representation", "select"), options: ["Base64", "Text"] },
        { ...f("targetEncoding", "Output text encoding", "select"), options: encodings, when: (config: any) => config.payloadResultFormat === "Text" },
      ]),
    ];
    const base64 = !compress || n.config.payloadSourceFormat === "Base64";
    return {
      configuration: [...configuration, ...(compress ? [f("payloadCompressionLevel", "Compression level (0–9)", "number")] : []),
        f("maxPayloadInputBytes", "Maximum input bytes", "number"), f("maxPayloadOutputBytes", "Maximum output bytes", "number")],
      input: [
        d("payload", base64 ? "Payload (Base64)" : "Payload text", base64 ? "base64" : "string", true),
        d("maxPayloadInputBytes", "Maximum input bytes", "integer"),
        d("maxPayloadOutputBytes", "Maximum output bytes", "integer"),
        ...(compress ? [d("payloadCompressionLevel", "Compression level (0–9)", "integer")] : []),
      ],
      output: [
        d("binaryContent", "Result bytes (Base64)", "base64"),
        d("inputBytes", "Input bytes", "integer"), d("outputBytes", "Output bytes", "integer"),
        ...(transcode ? [d("sourceEncoding", "Source encoding"), d("targetEncoding", "Target encoding")] :
          [d("payloadCompression", "Compression format")]),
        ...(!compress ? [d("text", "Decoded text")] : []),
      ],
      errors: [{ type: "PayloadCodecError", description: "Invalid binary input or compressed data, incompatible character encoding, or a byte limit was exceeded." }],
    };
  }
  if (n.type === "basic") {
    const tradingPartner = {...f("resourceId", "Trading Partner profile", "resource"), resourceType:"trading_partner", required:true};
    const ediGuide = [f("allowedTransactionTypes", "Allowed EDI transaction types", "text", "Comma-separated codes such as 850 or ORDERS."), f("transactionRules", "Partner EDI rules (JSON)", "textarea", "Optional requiredSegments and requiredElements keyed by transaction type.")];
    const ediFields = [d("format", "Interchange format"), d("controlNumber", "Interchange control reference"),
      d("sender", "EDI sender"), d("receiver", "EDI receiver"), d("transactions", "EDI transactions", "array"),
      d("segments", "EDI segments", "array"), d("separators", "EDI delimiters", "object"), d("serviceAdvice", "EDIFACT UNA service advice"),
      d("envelope", "Interchange envelope details", "object"), d("interchangeAcknowledgements", "X12 TA1 interchange acknowledgements", "array")];
    const partnerErrors = [{type:"TradingPartnerException", description:"The EDI envelope, AS2 profile, signature, receipt or delivery did not validate."}];
    const receipt = d("receipt", "Signed MDN response", "object");
    const receiptMode = d("receiptMode", "AS2 receipt mode");
    const receiptMicVerified = d("receiptMicVerified", "Receipt MIC verified", "boolean");
    const as2ErrorCode = d("errorCode", "AS2 rejection reason code");
    const callbackStatus = d("callbackStatus", "Asynchronous callback delivery status");
    const backend = {...f("stateBackend", "State backend", "select", "Use SQLite for local state or PostgreSQL for shared state. PostgreSQL reads MINA_MESSAGE_STATE_POSTGRES_DSN."), options:["sqlite","postgresql"]};
    const awsRegion = f("region", "AWS region", "text", "Optional override. Credentials and default region follow the AWS SDK configuration.");
    const bucket = f("bucket", "S3 bucket", "text");
    const queue = f("queueUrl", "SQS queue URL", "text");
    const channel = f("channel", "PostgreSQL change channel", "text", "Use the channel configured on the database trigger. The runtime reads MINA_POSTGRES_CDC_DSN.");
    const visibility = f("visibilitySeconds", "Delivery lease (seconds)", "number", "Choose a lease longer than the longest expected processing time.");
    const interval = f("pollInterval", "Idle poll interval (seconds)", "number");
    const sqsFields = [d("received", "Message available", "boolean"), d("messageId", "Message ID"), d("body", "Message body"), d("receiptHandle", "Receipt handle")];
    const cloudErrors = [{type:"ActivityError", description:"The provider rejected the request, the connection failed, or a required input was missing."}];
    // Email, GraphQL and LDAP activities (backend/app/email_connectors.py, graphql_connector.py, directory_connectors.py).
    const mailConnection = (type: string, label: string) => ({...f("resourceId", label, "resource", `Shared ${type.toUpperCase()} connection that supplies the host, TLS mode and credentials.`), resourceType:type, required:true});
    const directoryConnection = {...f("resourceId", "LDAP connection", "resource", "Shared LDAP connection that supplies the ldaps:// or StartTLS URL, bind identity and trust."), resourceType:"ldap", required:true};
    const timeoutSeconds = f("timeoutSeconds", "Timeout (seconds)", "number", "Overrides the connection timeout for this activity.");
    const mailLimits = [f("maxMessageBytes", "Maximum message bytes", "number", "Larger messages are rejected (parse) or skipped (receive). Defaults to 25 MiB."),
      f("maxAttachmentBytes", "Maximum bytes per attachment", "number", "Defaults to 10 MiB. Larger received attachments are listed with omitted=true and no content.")];
    const mailInvalid = {type:"VALIDATION", description:"An address, header, attachment, size limit or other activity input is invalid. Line breaks in addresses, subject and headers are rejected."};
    const mailAuth = {type:"EMAIL_AUTHENTICATION", description:"The mail server rejected the connection credentials."};
    const people = (key: string, label: string) => [d(key, label, "array"), d(`${key}.name`, "Display name"), d(`${key}.address`, "Email address")];
    const emailFields = (prefix: string) => [d(`${prefix}messageId`, "Message-ID"), d(`${prefix}subject`, "Subject"), d(`${prefix}from`, "Sender", "object"),
      d(`${prefix}from.name`, "Sender name"), d(`${prefix}from.address`, "Sender address"), ...people(`${prefix}to`, "To recipients"), ...people(`${prefix}cc`, "Cc recipients"),
      ...people(`${prefix}replyTo`, "Reply-To addresses"), d(`${prefix}date`, "Sent date", "dateTime"), d(`${prefix}inReplyTo`, "In-Reply-To"), d(`${prefix}references`, "References", "array"),
      d(`${prefix}headers`, "All headers", "object"), d(`${prefix}text`, "Plain-text body"), d(`${prefix}html`, "HTML body"), d(`${prefix}attachments`, "Attachments", "array"),
      d(`${prefix}attachments.name`, "Attachment file name"), d(`${prefix}attachments.contentType`, "Attachment content type"), d(`${prefix}attachments.size`, "Attachment bytes", "integer"),
      d(`${prefix}attachments.disposition`, "Attachment disposition"), d(`${prefix}attachments.contentId`, "Attachment Content-ID"), d(`${prefix}attachments.contentBase64`, "Attachment content (Base64)", "base64"),
      d(`${prefix}attachments.omitted`, "Attachment content omitted", "boolean"), d(`${prefix}attachmentCount`, "Attachment count", "integer"), d(`${prefix}sizeBytes`, "Message bytes", "integer")];
    const graphqlErrors = [{type:"VALIDATION", description:"The query, variables, operation name or headers are invalid."},
      {type:"GRAPHQL_ERROR", description:"The response contained GraphQL errors (details.errors), including a 4xx answer whose body carries GraphQL errors (details.statusCode), or was not a GraphQL response. With partial data allowed on a 2xx answer, errors are returned when data is present. 429, 5xx and non-GraphQL error responses keep their HTTP_* faults."},
      ...["HTTP_CONFIGURATION:The URL, connection or HTTP settings are invalid.", "HTTP_CONNECTIVITY:The endpoint could not be reached.", "HTTP_TIMEOUT:The endpoint did not respond in time.",
        "HTTP_CLIENT_ERROR:The endpoint returned a 4xx status without a GraphQL errors body, or 429.", "HTTP_SERVER_ERROR:The endpoint returned a 5xx status.", "HTTP_BAD_RESPONSE:The response body was invalid or too large.", "HTTP_CIRCUIT_OPEN:The endpoint circuit breaker is open after repeated failures."]
        .map(item => ({type:item.split(":")[0], description:item.slice(item.indexOf(":") + 1)}))];
    const ldapErrors = [{type:"VALIDATION", description:"A DN, filter, attribute name, change or value is invalid, or the connection is not ldaps:// or StartTLS."},
      {type:"LDAP_AUTHENTICATION", description:"The directory rejected the bind DN or password."},
      {type:"LDAP_ERROR", description:"The directory could not be reached, TLS failed, or the operation failed. The code is the LDAP result, for example noSuchObject."}];
    // HL7 v2 / MLLP (backend/app/hl7.py), MQTT 3.1.1 (mqtt_connector.py), YAML (yaml_documents.py) and Wait/Notify (signals.py).
    const hl7Message = d("hl7Message", "HL7 message", "string", false, "HL7 v2 text. Segments may end with CR, LF or CRLF; MLLP framing is removed. Defaults to the previous activity output.");
    const hl7Separators = d("separators", "HL7 separators (field, component, repetition, escape, subcomponent)", "object");
    const hl7Errors = [{type:"HL7_PARSE", description:"The message is empty, larger than 20 MB, does not start with MSH or has invalid separators."},
      {type:"HL7_RENDER", description:"A segment id or field structure is invalid."}, {type:"HL7_ACK", description:"The acknowledgement code or original message is invalid."}];
    const networkTls = [{...f("host", "Host", "text", "Host name or address. Bind it to an environment property."), required:true, propertyBrowse:true},
      {...f("port", "Port", "number", "MLLP usually uses 2575; MQTT uses 1883, or 8883 with TLS."), required:true}, f("tls", "Use TLS", "boolean"),
      {...f("tlsVerify", "Verify the server certificate", "boolean", "Turn off only for test servers with self-signed certificates."), when:(config:any)=>config?.tls === true || config?.tls === "true"},
      f("timeoutSeconds", "Timeout (seconds)", "number", "Connect, send and reply timeout. Defaults to 30.")];
    const mqttConnection = [...networkTls, {...f("caFile", "CA certificate file", "text", "PEM file that signs the broker certificate. Leave empty to use the system trust store."), when:(config:any)=>config?.tls === true || config?.tls === "true"},
      f("clientId", "Client id", "text", "Defaults to mina- followed by a random suffix. Two connections with the same id disconnect each other."),
      {...f("username", "User name", "text"), propertyBrowse:true}, {...f("password", "Password", "text", "Bind it to a secret environment property."), propertyBrowse:true},
      f("keepAliveSeconds", "Keep-alive (seconds)", "number", "Defaults to 30.")];
    const mqttErrors = [{type:"MQTT_CONFIG", description:"A host, topic, QoS or limit is invalid. Publish topics cannot contain + or #."},
      {type:"MQTT_CONNECTION", description:"The broker could not be reached, TLS failed, or the broker refused the connection (for example bad user name or password)."},
      {type:"MQTT_TIMEOUT", description:"The broker did not answer the connect, publish or subscribe in time."},
      {type:"MQTT_SUBSCRIBE", description:"The broker refused the subscription."}, {type:"MQTT_PROTOCOL", description:"The broker sent a malformed packet."}];
    const copybookErrors = [{type:"COPYBOOK_CONFIGURATION", description:"The copybook cannot be read (the message gives the line), uses an unsupported clause such as COMP-1, COMP-2, SYNC or RENAMES, or a setting is invalid."},
  {type:"COPYBOOK_PARSE", description:"The data does not fit the layout: a record is short, a number field holds bytes that are not zoned, packed or binary digits, or OCCURS DEPENDING ON is out of range. The message gives the record, byte offset and field."},
  {type:"COPYBOOK_RENDER", description:"A value does not fit its field: text longer than the PIC, a number with too many digits or decimals, a negative number in an unsigned field, or too many table entries."}];
const protobufErrors = [{type:"PROTOBUF_CONFIGURATION", description:"The descriptor set cannot be read or lacks an imported file, or the message type, service or method is not in it."},
  {type:"PROTOBUF_PARSE", description:"The bytes are not base64 or are not a valid message of the chosen type."},
  {type:"PROTOBUF_RENDER", description:"The object has a field the message does not define or a value of the wrong type."}];
const grpcErrors = [...protobufErrors,
  {type:"GRPC_STATUS", description:"The server returned a non-OK gRPC status. Details give the status name (for example NOT_FOUND), its code and message."},
  {type:"GRPC_UNAVAILABLE", description:"The server could not be reached or closed the connection."},
  {type:"GRPC_TIMEOUT", description:"The call did not complete within the timeout."}];
const descriptorFields = [f("descriptorSetFile", "Descriptor set file", "text", "A FileDescriptorSet (.desc/.pb) made with protoc --include_imports --descriptor_set_out=api.desc api.proto. Google's well-known types resolve without it."),
  f("descriptorSet", "Descriptor set (base64)", "textarea", "Alternative to the file: the descriptor set as base64 text, so the project carries it.")];
const copybookFields = [f("copybook", "Copybook", "textarea", "The COBOL record layout: levels 01-49 and 77, PIC X/A/9 with S and V, COMP-3, COMP/COMP-4/BINARY/COMP-5, OCCURS (including DEPENDING ON), REDEFINES and level-88 conditions. Sequence numbers in columns 1-6 are ignored."),
  f("copybookRecord", "Record name", "text", "When the copybook has several 01 records, the one to use."),
  {...f("copybookEncoding", "Encoding", "select", "EBCDIC code page of mainframe data (cp037 US/Canada, cp1047 Open Systems, cp500 international, cp273 Germany, cp285 UK ...) or ascii/utf-8 for data already converted."),
    options:["cp037", "cp1047", "cp500", "cp273", "cp277", "cp278", "cp280", "cp284", "cp285", "cp297", "cp875", "cp1140", "ascii", "latin-1", "cp1252", "utf-8"]},
  {...f("copybookRecordFormat", "Record format", "select", "fixed: records follow each other (RECFM=F/FB); rdw: each record starts with a 4-byte record descriptor word (RECFM=V/VB transferred in binary); lines: one record per text line (ASCII only)."),
    options:["fixed", "rdw", "lines"]}];
const yamlErrors = [{type:"YAML_PARSE", description:"The text is not valid YAML (details give line and column), is not UTF-8 or is larger than 20 MB. Tags that construct objects are refused."},
      {type:"YAML_RENDER", description:"The data cannot be written as YAML, or the indent or document settings are invalid."}];
    const signalKey = {...f("signalKey", "Signal key", "text", "Correlation value that pairs a wait with its notification, for example ${input.orderId}. Signals are scoped to this application and environment."), required:true};
    const signalErrors = [{type:"SIGNAL_TIMEOUT", description:"No notification arrived within the timeout."}, {type:"SIGNAL_CONFIG", description:"The signal key or a time setting is invalid."},
      {type:"SIGNAL_LIMIT", description:"The key already holds 1,000 notifications nobody has received."}];
    const basic: Record<string, Contract> = {
      hl7_parse:{configuration:[f("hl7DecodeValues", "Decode field values", "boolean", "Return components as arrays, repetitions as {repetitions: [...]} and escape sequences decoded. Off returns each field as raw text.")],
        input:[hl7Message], output:[d("messageType", "Message type (MSH-9.1)"), d("triggerEvent", "Trigger event (MSH-9.2)"), d("messageStructure", "Message structure (MSH-9.3)"),
          d("controlId", "Message control id (MSH-10)"), d("processingId", "Processing id (MSH-11)"), d("version", "HL7 version (MSH-12)"), d("sendingApplication", "Sending application"),
          d("sendingFacility", "Sending facility"), d("receivingApplication", "Receiving application"), d("receivingFacility", "Receiving facility"), d("timestamp", "Message time (MSH-7)"),
          hl7Separators, d("segmentCount", "Segment count", "integer"), d("segments", "Segments (id, fields)", "array"),
          d("values", "Values by position, for example PID-5.1", "object")], errors:hl7Errors},
      hl7_render:{configuration:[{...f("hl7Terminator", "Segment terminator", "select", "HL7 uses carriage return. Choose LF or CRLF only when the receiver asks for it."), options:["CR", "LF", "CRLF"]},
          f("hl7EscapeValues", "Escape reserved characters", "boolean", "On for decoded segments (Parse HL7 Message with Decode field values). Turn off when the segments hold raw field text that is already escaped.")],
        input:[d("hl7Segments", "Segments (as Parse HL7 Message returns them)", "array", true), d("hl7Separators", "Separators", "object", false, "Defaults to |^~\\&.")],
        output:[d("message", "HL7 message"), d("segmentCount", "Segment count", "integer"), d("controlId", "Message control id"), d("messageType", "Message type")], errors:hl7Errors},
      hl7_ack:{configuration:[{...f("ackCode", "Acknowledgement code", "select", "AA/AE/AR are original-mode codes; CA/CE/CR are enhanced-mode accept codes."), options:["AA", "AE", "AR", "CA", "CE", "CR"]},
          f("ackText", "Acknowledgement text (MSA-3)", "text"), f("errorCode", "Error code (table 0357)", "text", "Used in ERR-3 when the message is not accepted. Defaults to 207 (application internal error)."),
          f("errorSegment", "Error segment", "text", "Segment id for ERR-2, for example PID."), f("errorField", "Error field position", "number")],
        input:[hl7Message, d("ackControlId", "Acknowledgement control id", "string", false, "Defaults to a new unique id."), d("ackVersion", "HL7 version", "string", false, "Defaults to the original message version.")],
        output:[d("message", "ACK message"), d("ackCode", "Acknowledgement code"), d("controlId", "ACK control id"), d("acknowledgedControlId", "Original message control id")], errors:hl7Errors},
      mllp_send:{configuration:[...networkTls, f("waitForAck", "Wait for the acknowledgement", "boolean", "Read one framed reply and raise HL7_NACK when it rejects the message.")],
        input:[d("message", "HL7 message", "string", false, "Defaults to the previous activity output.")],
        output:[d("bytesSent", "Bytes sent", "integer"), d("ack", "ACK message"), d("ackCode", "ACK code (MSA-1)"), d("acknowledgedControlId", "Acknowledged control id")],
        errors:[{type:"MLLP_CONNECTION", description:"The host could not be reached or TLS failed."}, {type:"MLLP_TIMEOUT", description:"No acknowledgement arrived in time."},
          {type:"MLLP_PROTOCOL", description:"The reply was not MLLP framed or was larger than 20 MB."}, {type:"HL7_NACK", description:"The receiver answered AE, AR, CE or CR. Details give ackCode and the text."}]},
      mqtt_publish:{configuration:[...mqttConnection, {...f("topic", "Topic", "text"), required:true}, {...f("qos", "Quality of service", "select", "0 sends once without confirmation; 1 waits for the broker to confirm."), options:["0", "1"]},
          f("retain", "Retain on the broker", "boolean", "The broker keeps the last retained message and sends it to new subscribers.")],
        input:[d("message", "Message", "any", false, "Text is sent as UTF-8, objects and arrays as JSON. Defaults to the previous activity output.")],
        output:[d("topic", "Topic"), d("qos", "Quality of service", "integer"), d("retain", "Retained", "boolean"), d("packetId", "Packet id", "integer"), d("bytes", "Message bytes", "integer")], errors:mqttErrors},
      mqtt_receive:{configuration:[...mqttConnection, {...f("topicFilter", "Topic filter", "text", "Topic or filter with + (one level) and # (remaining levels)."), required:true},
          {...f("qos", "Quality of service", "select"), options:["0", "1"]}, f("maxMessages", "Maximum messages", "number", "Stop after this many messages, from 1 to 10,000. Defaults to 1."),
          f("waitSeconds", "Wait (seconds)", "number", "Stop after this long even when fewer messages arrived. Defaults to 10."), f("parseJson", "Parse JSON messages", "boolean"),
          {...f("encoding", "Message encoding", "select", "base64 returns binary messages unchanged."), options:["utf-8", "base64"]}, f("cleanSession", "Clean session", "boolean", "Off lets the broker keep QoS 1 messages for this client id between runs.")],
        input:[], output:[d("count", "Messages received", "integer"), d("messages", "Messages", "array"), d("messages.topic", "Message topic"), d("messages.payload", "Message payload", "any"),
          d("messages.qos", "Message QoS", "integer"), d("messages.retain", "Retained message", "boolean"), d("messages.duplicate", "Redelivered", "boolean")], errors:mqttErrors},
      copybook_parse:{configuration:[...copybookFields, f("copybookTrimText", "Trim text", "boolean", "Remove trailing spaces and low-values from text fields."),
          {...f("copybookDecimals", "Decimals", "select", "text keeps every digit exactly (\"123.45\"); number returns a JSON number, which can round very long values."), options:["text", "number"]},
          f("copybookStrictNumbers", "Strict numbers", "boolean", "Fail on number fields that hold invalid digits. Off returns null for them instead. Blank (all-space) number fields are always null."),
          f("copybookIncludeRedefines", "Include REDEFINES views", "boolean", "Return every REDEFINES view of the same bytes; a view that does not fit them is null."),
          f("copybookIncludeFiller", "Include FILLER", "boolean", "Return FILLER fields as FILLER_offset.")],
        input:[d("copybookData", "Mainframe data", "any", false, "Bytes or base64 text, as read in binary mode. Defaults to the previous activity output.")],
        output:[d("records", "Records", "array"), d("recordCount", "Record count", "integer"), d("recordLength", "Record length (bytes)", "integer"), d("recordName", "Record name"), d("bytes", "Bytes read", "integer")], errors:copybookErrors},
      copybook_render:{configuration:[...copybookFields],
        input:[d("copybookRecords", "Records", "array", false, "Objects keyed by COBOL field name; tables (OCCURS) are lists. Defaults to the previous activity output.")],
        output:[d("payload", "Data (base64)"), d("text", "Text (lines format only)"), d("bytes", "Bytes written", "integer"), d("recordCount", "Record count", "integer"), d("recordLength", "Record length (bytes)", "integer")], errors:copybookErrors},
      copybook_layout:{configuration:[copybookFields[0], copybookFields[1]],
        input:[], output:[d("recordName", "Record name"), d("recordLength", "Record length (bytes)", "integer"), d("fields", "Fields", "array"), d("fields.path", "Field path"), d("fields.offset", "Offset", "integer"),
          d("fields.length", "Length", "integer"), d("fields.type", "Field type"), d("fields.picture", "Picture")], errors:copybookErrors.slice(0, 1)},
      protobuf_parse:{configuration:[...descriptorFields, f("messageType", "Message type", "text", "Full message name, for example acme.orders.v1.Order."),
          f("protobufProtoFieldNames", "Use .proto field names", "boolean", "On returns order_id as written in the .proto; off returns the JSON name orderId."),
          f("protobufIncludeDefaults", "Include default values", "boolean", "Return fields that hold their default (0, empty, false)."),
          f("protobufEnumsAsNumbers", "Enums as numbers", "boolean", "Return enum values as numbers instead of names.")],
        input:[d("protobufData", "Binary message", "any", false, "Bytes or base64 text. Defaults to the previous activity output.")],
        output:[d("message", "Message", "object"), d("messageType", "Message type"), d("size", "Bytes", "integer")], errors:protobufErrors},
      protobuf_render:{configuration:[...descriptorFields, f("messageType", "Message type", "text", "Full message name, for example acme.orders.v1.Order."),
          f("protobufIgnoreUnknownFields", "Ignore unknown fields", "boolean", "Drop fields the message does not define instead of failing.")],
        input:[d("protobufMessage", "Message", "object", false, "Fields by name; 64-bit integers may be text. Defaults to the previous activity output.")],
        output:[d("payload", "Binary message (base64)"), d("size", "Bytes", "integer"), d("messageType", "Message type")], errors:protobufErrors},
      grpc_invoke:{configuration:[...descriptorFields, f("grpcTarget", "Target", "text", "host:port of the gRPC server, for example orders.internal:443."),
          f("grpcMethod", "Method", "text", "package.Service/Method. Unary and server-streaming methods are supported."),
          f("grpcUseTls", "Use TLS", "boolean", "Off sends plaintext (h2c), for local test servers only."),
          f("caFile", "CA certificate file", "text", "PEM bundle that signs the server certificate. Defaults to the system roots."),
          f("clientCertificateFile", "Client certificate file", "text", "PEM certificate for mutual TLS."),
          f("clientKeyFile", "Client key file", "text", "PEM private key for mutual TLS."),
          f("grpcAuthority", "Server name override", "text", "TLS server name and :authority when they differ from the target host."),
          f("grpcMetadata", "Metadata (JSON)", "textarea", "Request headers as a JSON object; keys ending in -bin take base64 values. Bind secrets with ${properties...}."),
          f("timeoutSeconds", "Timeout (seconds)", "number", "Deadline for the whole call, from 0.1 to 3600. Defaults to 30."),
          f("grpcMaxMessages", "Maximum stream messages", "number", "Server-streaming calls stop after this many messages and report truncated. Defaults to 1000."),
          f("grpcMaxMessageMb", "Maximum message size (MB)", "number", "Largest message sent or received, from 1 to 64. Defaults to 16."),
          f("protobufProtoFieldNames", "Use .proto field names", "boolean", "On returns order_id as written in the .proto; off returns the JSON name orderId.")],
        input:[d("grpcRequest", "Request", "object", false, "Request message fields. Defaults to the previous activity output.")],
        output:[d("response", "Response", "object"), d("responses", "Stream responses", "array"), d("count", "Stream message count", "integer"), d("truncated", "Stream truncated", "boolean"),
          d("status", "Status"), d("trailers", "Trailing metadata", "object"), d("method", "Method path")], errors:grpcErrors},
      yaml_parse:{configuration:[f("yamlMultiDocument", "Several documents", "boolean", "Read every document separated by --- and return them as a list.")],
        input:[d("yamlText", "YAML text", "string", false, "Defaults to the previous activity output.")], output:[d("data", "Parsed data", "any"), d("documentCount", "Document count", "integer")], errors:yamlErrors},
      yaml_render:{configuration:[f("yamlIndent", "Indent", "number", "Spaces per level, from 2 to 9. Defaults to 2."), f("yamlSortKeys", "Sort keys", "boolean"),
          f("yamlExplicitStart", "Start with ---", "boolean"), f("yamlMultiDocument", "Several documents", "boolean", "Write each item of a list as its own document.")],
        input:[d("yamlData", "Data", "any", false, "Defaults to the previous activity output.")], output:[d("text", "YAML text"), d("bytes", "Bytes", "integer")], errors:yamlErrors},
      signal_wait:{configuration:[signalKey, f("timeoutSeconds", "Timeout (seconds)", "number", "Longest wait, up to 86,400 seconds. 0 waits without limit. Defaults to 60.")],
        input:[], output:[d("signalKey", "Signal key"), d("message", "Notification message", "any"), d("notifiedAt", "Notified at (UTC)", "dateTime"), d("waitedMs", "Wait (milliseconds)", "number")], errors:signalErrors},
      signal_notify:{configuration:[signalKey, f("retainSeconds", "Keep for (seconds)", "number", "When no job is waiting, keep the notification this long for the next wait. 0 drops it. Defaults to 300."),
          f("broadcast", "Notify every waiting job", "boolean", "Off wakes only the job that has waited longest.")],
        input:[d("message", "Message", "any", false, "Defaults to the previous activity output.")],
        output:[d("signalKey", "Signal key"), d("delivered", "Jobs woken", "integer"), d("stored", "Kept for a later wait", "boolean"), d("notifiedAt", "Notified at (UTC)", "dateTime")], errors:signalErrors},
      edi_split:{configuration:[], input:[d("payload", "EDI file", "string"),d("contentBase64", "Original EDI bytes (Base64)")],
        output:[d("count", "Interchange count", "integer"), d("interchanges", "Interchanges (format, controlNumber, sender, receiver, segmentCount, text)", "array")], errors:partnerErrors},
      edi_parse:{configuration:[{...f("ediFormat", "EDI interchange format", "select", "Leave empty for auto-detection."),options:["","x12","edifact"]},
          f("ediDecodeValues", "Decode element values", "boolean", "Return each segment's values with release characters removed, composite elements as arrays of components and repeated elements as {repetitions: [...]}. Render EDI accepts the same form."),
          ...ediGuide],
        input:[d("payload", "EDI document", "string"),d("contentBase64", "Original EDI bytes (Base64)")], output:ediFields, errors:partnerErrors},
      edi_render:{configuration:[f("ediRecalculateEnvelopes", "Recalculate envelope counts and trailers", "boolean", "Set SE/UNT segment counts, GE/UNE and IEA/UNZ counts and the trailer control references from the structure."),...ediGuide],
        input:[d("payload", "EDI segment structure", "object")],
        output:[d("text", "Rendered EDI document"),...ediFields], errors:partnerErrors},
      edi_ack_create:{configuration:[{...f("ackType","Acknowledgement type","select","Choose X12 TA1, 997 or 999, or EDIFACT CONTRL. Leave empty to use 997 for X12 and CONTRL for EDIFACT."),options:["","TA1","997","999","CONTRL"]},
          f("ackImplementationVersion","X12 implementation version","text","Optional version override for the generated X12 functional acknowledgement, for example 004010 or 005010 for a 997."),
          {...f("ackIncludeTA1","Include TA1 in the 997/999","select","Add an X12 TA1 interchange acknowledgement: never, when the source ISA14 requests one, or always."),options:["never","requested","always"]}],
        input:[d("payload","Original interchange or parsed segment structure","any"),d("ackInterchangeControl","New acknowledgement interchange control"),d("ackGroupControl","First new X12 group control"),d("ackMessageControl","New CONTRL message reference"),d("ackTimestamp","Acknowledgement timestamp"),d("ackDecisions","Per-transaction acceptance decisions","array"),
          d("ackInterchangeStatus","TA1 interchange status (A, E or R)"),d("ackInterchangeNoteCode","TA1 note code (three digits)")],
        output:[d("ackType","Acknowledgement type"),d("text","Generated acknowledgement EDI"),...ediFields],errors:partnerErrors},
      edi_ack_read:{configuration:[],input:[d("payload","Acknowledgement EDI or parsed segment structure","any")],output:[
          d("ackType","Acknowledgement type"),d("controlNumber","Acknowledgement interchange control"),d("interchanges","Acknowledged interchange results","array"),
          d("groups","Acknowledged functional group results","array"),d("transactions","Acknowledged transaction results","array")],errors:partnerErrors},
      as2_send:{configuration:[tradingPartner],input:[d("payload", "Business document text", "string"),d("contentBase64", "Original document bytes (Base64)"),d("messageId", "Optional AS2 Message-ID")],
        output:[d("messageId","AS2 Message-ID"),d("controlNumber","Interchange control reference"),d("mic","AS2 content MIC"),d("accepted","Partner accepted", "boolean"),d("status","Exchange status"),receiptMode,receiptMicVerified],errors:partnerErrors},
      as2_receive:{configuration:[tradingPartner],input:[d("request","HTTP Listener output","object")],
        output:[d("messageId","AS2 Message-ID"),d("duplicate","Duplicate delivery","boolean"),d("claimToken","AS2 receipt claim token"),
          d("interchange","Validated interchange","object"),d("text","Original EDI document"),d("contentType","Non-EDI document media type"),
          d("binaryContent","Original non-EDI bytes (Base64)"),d("mic","AS2 content MIC"),d("status","Exchange status"),as2ErrorCode,receiptMode,callbackStatus,receipt],errors:partnerErrors},
      as2_receipt:{configuration:[tradingPartner,{...f("disposition","Receipt disposition","select","Return a positive or negative signed MDN."),options:["processed","rejected"]}],
        input:[d("messageId","AS2 Message-ID"),d("claimToken","AS2 receipt claim token")],output:[d("messageId","AS2 Message-ID"),d("status","Exchange status"),receiptMode,callbackStatus,receipt],errors:partnerErrors},
      as2_mdn_receive:{configuration:[tradingPartner],input:[d("request","HTTP Listener output","object")],output:[d("messageId","Original AS2 Message-ID"),
          d("status","Exchange status"),d("accepted","Partner accepted","boolean"),d("duplicate","Duplicate receipt","boolean"),receiptMicVerified,receipt],errors:partnerErrors},
      as2_mdn_deliver:{configuration:[tradingPartner],input:[d("messageId","AS2 Message-ID")],output:[d("messageId","AS2 Message-ID"),callbackStatus,
          d("duplicate","Receipt was already delivered","boolean")],errors:partnerErrors},
      as2_lookup:{configuration:[tradingPartner,{...f("direction","Exchange direction","select","Look up a sent or received AS2 message."),options:["inbound","outbound"]}],
        input:[d("messageId","AS2 Message-ID")],output:[d("found","Matching exchange found","boolean"),d("status","Exchange status"),
          d("controlNumber","Interchange control reference"),d("updatedAt","Last exchange update (epoch seconds)","number"),d("mic","AS2 content MIC"),receiptMode,callbackStatus,receiptMicVerified,as2ErrorCode],errors:partnerErrors},
      asyncapi_validate: {configuration:[f("asyncApiDocument", "AsyncAPI JSON or YAML", "textarea"), f("operationId", "Operation ID"), f("messageName", "Message name")], input:[d("payload", "Event payload", "any")], output:[], errors:commonErrors.slice(2)},
      cloudevent_encode: {configuration:[], input:[d("eventAttributes", "CloudEvents context attributes", "object"), d("payload", "Event data", "any"), d("contentBase64", "Binary data (Base64)")], output:[d("id", "Event ID"), d("type", "Event type"), d("source", "Event source"), d("data", "Event data", "any"), d("data_base64", "Binary data (Base64)")], errors:commonErrors.slice(2)},
      cloudevent_decode: {configuration:[], input:[d("payload", "Structured CloudEvent JSON", "any")], output:[d("id", "Event ID"), d("type", "Event type"), d("source", "Event source"), d("data", "Event data", "any"), d("data_base64", "Binary data (Base64)")], errors:commonErrors.slice(2)},
      // Security and data-quality activities (backend/app/security_activities.py, data_quality.py).
      ...((): Record<string, Contract> => {
        const secret = (key: string, label: string, help: string, when?: (config: any) => boolean): Field =>
          ({...f(key, label, "text", `${help} Bind a protected environment property; inline values and Input mappings are rejected.`), propertyBrowse: true, secret: true, ...(when ? {when} : {})});
        const pem = (key: string, label: string, help: string, when?: (config: any) => boolean): Field => ({...f(key, label, "text", help), propertyBrowse: true, ...(when ? {when} : {})});
        const hmacJwt = (config: any) => String(config.jwtAlgorithm || "RS256").startsWith("HS");
        const hmacSignature = (config: any) => String(config.signatureAlgorithm || "HMAC-SHA256").startsWith("HMAC");
        const jwks = (config: any) => config.keySource === "jwks";
        const configurationError = {type:"SECURITY_CONFIGURATION", description:"A key, algorithm or setting is missing, invalid, inline instead of property-bound, or does not match the selected algorithm."};
        const keyId = (help: string) => f("keyId", "Key ID (kid)", "text", help);
        const passphrase = (when?: (config: any) => boolean) => secret("privateKeyPassphrase", "Private key passphrase", "Optional passphrase for an encrypted PEM private key.", when);
        const signatureAlgorithm = {...f("signatureAlgorithm", "Signature algorithm", "select", "HMAC uses a shared secret. RSA-PSS, ECDSA (DER signatures) and Ed25519 use PEM keys."), options:["HMAC-SHA256","HMAC-SHA512","RSA-PSS-SHA256","RSA-PSS-SHA512","ECDSA-SHA256","ECDSA-SHA384","Ed25519"]};
        const signatureEncoding = {...f("signatureEncoding", "Signature encoding", "select", "Text encoding of the detached signature."), options:["base64","base64url","hex"]};
        const signedContent = [d("payload", "Content to sign or verify", "any", false, "Text is signed as UTF-8. Objects and arrays are signed as canonical JSON with sorted keys and exact decimals. Defaults to the previous activity output."),
          d("contentBase64", "Binary content (Base64)", "string", false, "Raw bytes to sign or verify instead of payload.")];
        const signatureFacts = [d("algorithm", "Signature algorithm", "string", false, "Algorithm used for the signature."), d("keyId", "Key ID", "string", false, "Configured key identifier, for key selection by the receiver."),
          d("contentType", "Signed content type", "string", false, "json, text or binary: how the content was canonicalized."), d("contentDigest", "Content digest", "string", false, "SHA-256 of the canonical bytes, for correlation. It is not a signature.")];
        return {
          jwt_sign: {
            configuration: [{...f("jwtAlgorithm", "JWT algorithm", "select", "HS algorithms use a shared secret; RS, PS, ES and EdDSA use a PEM private key. The none algorithm is rejected."), options:["RS256","RS384","RS512","PS256","ES256","ES384","EdDSA","HS256","HS384","HS512"]},
              secret("jwtSecret", "HMAC secret", "Shared secret of at least 32 bytes for HS256, 48 bytes for HS384 or 64 bytes for HS512.", hmacJwt),
              secret("privateKey", "Private key (PEM)", "PEM private key matching the algorithm: RSA of 2048 bits or more, EC P-256/P-384, or Ed25519.", config => !hmacJwt(config)),
              passphrase(config => !hmacJwt(config)), keyId("Optional kid header that tells verifiers which key to use."),
              f("issuer", "Issuer (iss)", "text", "Optional iss claim."), f("subject", "Subject (sub)", "text", "Optional sub claim."), f("audience", "Audience (aud)", "text", "Optional aud claim. Map an array for several audiences."),
              f("expiresInSeconds", "Lifetime (seconds)", "number", "Sets exp to now plus this many seconds. Defaults to 300; zero omits exp."),
              f("notBeforeSeconds", "Not before offset (seconds)", "number", "Optional nbf offset from now. Blank omits nbf."),
              f("includeIssuedAt", "Include issued-at (iat)", "boolean", "Adds iat. Enabled by default."),
              f("generateJwtId", "Generate JWT ID (jti)", "boolean", "Adds a random jti when JWT ID is blank. Enabled by default."), f("jwtId", "JWT ID (jti)", "text", "Optional fixed jti claim.")],
            input: [d("claims", "Custom claims", "object", false, "Additional claims. Registered claims set in Configuration take precedence."),
              d("jwtHeaders", "Custom headers", "object", false, "Additional protected header parameters. alg and crit cannot be set.")],
            output: [d("token", "Signed JWT", "string", false, "Compact JWS token. It contains no key material."), d("algorithm", "JWT algorithm", "string", false, "Algorithm in the token header."),
              d("keyId", "Key ID", "string", false, "kid header value, when configured."), d("header", "Token header", "object", false, "Decoded protected header."),
              d("claims", "Signed claims", "object", false, "Claims carried by the token."), d("expiresAt", "Expiry (epoch seconds)", "integer", false, "exp claim, when set.")],
            errors: [configurationError],
          },
          jwt_verify: {
            configuration: [{...f("allowedAlgorithms", "Allowed JWT algorithms", "text", "Required comma-separated list such as RS256 or HS256. Tokens with any other alg, including none, are rejected. Do not mix HS and public-key algorithms."), required:true},
              {...f("keySource", "Key source", "select", "Static uses the configured secret or public key. JWKS discovers public keys by kid from an HTTPS URL."), options:["static","jwks"]},
              secret("jwtSecret", "HMAC secret", "Shared secret for HS algorithms.", config => !jwks(config)),
              pem("publicKey", "Public key or certificate (PEM)", "PEM public key or X.509 certificate for RS, PS, ES or EdDSA tokens.", config => !jwks(config)),
              {...f("jwksUrl", "JWKS URL", "text", "HTTPS URL of the issuer key set. Tokens must carry a kid. Keys are cached and refreshed for unknown kids."), when: jwks},
              {...f("jwksCaFile", "JWKS CA bundle (PEM)", "text", "Optional runtime path to extra trusted CA certificates for the JWKS host."), when: jwks},
              {...f("jwksCacheSeconds", "JWKS cache (seconds)", "number", "How long fetched keys are reused. Defaults to 300."), when: jwks},
              {...f("jwksRefreshSeconds", "JWKS refresh cooldown (seconds)", "number", "Minimum time between refreshes triggered by an unknown kid. Defaults to 10."), when: jwks},
              f("audience", "Expected audience", "text", "Accepted aud values, separated by commas or spaces. Tokens with an aud claim are rejected when this is blank."),
              f("issuer", "Expected issuer", "text", "Required iss value. Blank skips the issuer check."),
              f("leewaySeconds", "Clock leeway (seconds)", "number", "Tolerance for exp, nbf and iat checks, from 0 to 3600."),
              f("requiredClaims", "Required claims", "text", "Comma-separated claims that must be present, such as sub,jti."),
              f("requireExpiration", "Require expiry (exp)", "boolean", "Rejects tokens without exp. Enabled by default.")],
            input: [d("token", "JWT", "string", false, "Compact JWT, optionally prefixed with Bearer. Defaults to the previous activity output.")],
            output: [d("valid", "Token valid", "boolean", false, "Always true on success; failures raise a fault."), d("claims", "Verified claims", "object", false, "Token claims after signature and claim checks."),
              d("header", "Token header", "object", false, "Decoded protected header."), d("algorithm", "JWT algorithm", "string", false, "Verified alg header."), d("keyId", "Key ID", "string", false, "kid header value."),
              d("subject", "Subject", "string", false, "sub claim, when present."), d("expiresAt", "Expiry (epoch seconds)", "integer", false, "exp claim, when present.")],
            errors: [{type:"JWT_INVALID", description:"The token is malformed, uses a disallowed algorithm, is not yet valid, or fails the audience, issuer or required-claim checks."},
              {type:"JWT_EXPIRED", description:"The token exp time has passed, beyond the configured leeway."},
              {type:"JWT_SIGNATURE", description:"The signature does not verify, or no JWKS key matches the token kid."},
              {type:"JWT_KEY_UNAVAILABLE", description:"The JWKS URL could not be fetched or returned an unusable key set."}, configurationError],
          },
          encrypt_payload: {
            configuration: [{...f("encryptionMode", "Encryption mode", "select", "AES-256-GCM uses a shared key. RSA-OAEP-256 wraps a random AES-256-GCM key for the recipient public key."), options:["AES-256-GCM","RSA-OAEP-256"]},
              secret("encryptionSecret", "AES-256 key", "32-byte key encoded as Base64 or 64 hexadecimal characters.", config => (config.encryptionMode || "AES-256-GCM") === "AES-256-GCM"),
              pem("recipientPublicKey", "Recipient public key (PEM)", "RSA public key or certificate of at least 2048 bits.", config => config.encryptionMode === "RSA-OAEP-256"),
              keyId("Key identifier written to the envelope and authenticated with it."),
              {...f("envelopeFormat", "Envelope format", "select", "json returns an object; base64 encodes that object; compact returns header.ek.iv.ciphertext text."), options:["json","base64","compact"]}],
            input: [d("payload", "Content to encrypt", "any", false, "Text, JSON value or bytes. Defaults to the previous activity output."), d("contentBase64", "Binary content (Base64)", "string", false, "Raw bytes to encrypt instead of payload."),
              d("aad", "Associated data", "string", false, "Optional authenticated context such as an order ID. Supply the same value to decrypt.")],
            output: [d("envelope", "Encrypted envelope", "any", false, "Self-describing envelope with v, alg, kid, cty, iv and ct (and ek for RSA-OAEP)."),
              d("algorithm", "Envelope algorithm", "string", false, "A256GCM or RSA-OAEP-256+A256GCM."), d("keyId", "Key ID", "string", false, "kid written to the envelope."),
              d("contentType", "Plaintext type", "string", false, "json, text or binary, restored on decryption."), d("envelopeFormat", "Envelope format", "string", false, "Selected envelope encoding.")],
            errors: [configurationError],
          },
          decrypt_payload: {
            configuration: [secret("encryptionSecret", "AES-256 key", "Key for A256GCM envelopes: 32 bytes as Base64 or 64 hexadecimal characters."),
              secret("privateKey", "Private key (PEM)", "RSA private key for RSA-OAEP-256 envelopes."), passphrase(),
              keyId("Optional expected kid. A different envelope kid fails with DECRYPTION_FAILED.")],
            input: [d("envelope", "Encrypted envelope", "any", false, "Envelope object, Base64 or compact text. Defaults to the previous activity output."),
              d("aad", "Associated data", "string", false, "The associated data used at encryption, if any.")],
            output: [d("payload", "Decrypted content", "any", false, "JSON values with exact decimals, or text. Absent for binary content."),
              d("contentBase64", "Decrypted bytes (Base64)", "string", false, "Present only when binary content was encrypted."),
              d("algorithm", "Envelope algorithm", "string", false, "Algorithm from the envelope."), d("keyId", "Key ID", "string", false, "kid from the envelope."),
              d("contentType", "Plaintext type", "string", false, "json, text or binary.")],
            errors: [{type:"DECRYPTION_FAILED", description:"Wrong key, wrong associated data, unexpected kid, or a modified or malformed envelope. No partial plaintext is returned."}, configurationError],
          },
          sign_payload: {
            configuration: [signatureAlgorithm,
              secret("signingSecret", "HMAC secret", "Shared secret of at least 32 bytes.", hmacSignature),
              secret("privateKey", "Private key (PEM)", "PEM private key: RSA (2048 bits or more) for RSA-PSS, EC P-256/P-384 for ECDSA, or Ed25519.", config => !hmacSignature(config)),
              passphrase(config => !hmacSignature(config)), keyId("Optional key identifier returned with the signature."), signatureEncoding],
            input: signedContent,
            output: [d("signature", "Detached signature", "string", false, "Signature in the selected encoding."), ...signatureFacts],
            errors: [configurationError],
          },
          verify_signature: {
            configuration: [signatureAlgorithm,
              secret("signingSecret", "HMAC secret", "Shared secret used by the signer. Compared in constant time.", hmacSignature),
              pem("publicKey", "Public key or certificate (PEM)", "Signer PEM public key or X.509 certificate.", config => !hmacSignature(config)),
              keyId("Optional key identifier returned with the result."), signatureEncoding,
              f("failOnInvalid", "Fault on invalid signature", "boolean", "Enabled by default. When disabled, an invalid signature returns valid=false.")],
            input: [...signedContent, d("signature", "Detached signature", "string", true, "Signature to verify, in the selected encoding.")],
            output: [d("valid", "Signature valid", "boolean", false, "True when the signature verifies."), d("payload", "Verified content", "any", false, "The content as supplied."), ...signatureFacts],
            errors: [{type:"SIGNATURE_INVALID", description:"The signature does not match the content and key, or is not in the selected encoding."}, configurationError],
          },
          data_mask: {
            configuration: [f("maskPaths", "Paths to mask", "textarea", "One path per line, such as $.customer.email, cards[*].number or **.ssn. A key also matches inside arrays."),
              f("detectors", "Detectors", "text", "Comma-separated: email, phone, card (Luhn-checked), iban (checksum), ssn, ip. Detectors scan text values."),
              {...f("maskMode", "Mask mode", "select", "mask keeps the last characters, redact replaces, remove drops the field, hash is salted SHA-256 and tokenize is a deterministic HMAC token."), options:["mask","redact","remove","hash","tokenize"]},
              {...f("keepLast", "Keep last characters", "number", "Letters and digits left visible in mask mode. Defaults to 4."), when: (config: any) => (config.maskMode || "mask") === "mask"},
              {...f("maskCharacter", "Mask character", "text", "Single replacement character. Defaults to *."), when: (config: any) => (config.maskMode || "mask") === "mask"},
              {...f("redactionText", "Redaction text", "text", "Replacement text in redact mode. Leave blank to use [REDACTED]."), when: (config: any) => config.maskMode === "redact"},
              secret("maskSecret", "Hash salt or token key", "Secret of at least 16 bytes for hash and tokenize modes.", (config: any) => ["hash","tokenize"].includes(config.maskMode)),
              {...f("tokenPrefix", "Token prefix", "text", "Prefix for tokenize output. Leave blank to use tok_."), when: (config: any) => config.maskMode === "tokenize"}],
            input: [d("payload", "Payload to mask", "any", false, "JSON value or text. Defaults to the previous activity output. The input is never modified.")],
            output: [d("payload", "Masked payload", "any", false, "Copy of the payload with masked values. Numbers outside masked paths, including exact decimals, are unchanged."),
              d("report", "Masking report", "object", false, "Counts only. It never contains original values."), d("report.total", "Values masked", "integer", false, "Total masked values and matches."),
              d("report.byDetector", "Counts per detector", "object", false, "Matches per detector, with path for path targets."), d("report.removedFields", "Removed fields", "integer", false, "Fields dropped in remove mode."),
              d("report.mode", "Mask mode", "string", false, "Mode that was applied.")],
            errors: [{type:"DATA_MASK_CONFIGURATION", description:"A path, detector, mode or secret is invalid, or the payload exceeds the size or nesting limit."}],
          },
          validate_document: {
            configuration: [{...f("documentType", "Document type", "select", "auto detects XML text or an XSD; otherwise JSON."), options:["auto","json","xml"]},
              f("schemaText", "Inline schema", "textarea", "JSON Schema or XSD used when no project schema is selected. Leave blank to run only business rules."),
              f("rules", "Business rules (JSON)", "textarea", "Array of rules for JSON documents: required, pattern, range (min/max), allowed (values) and compare (operator, otherPath). Each has a path and optional message."),
              {...f("validationMode", "Validation mode", "select", "fail raises VALIDATION with every error in details. report returns valid and errors with the unchanged payload."), options:["fail","report"]},
              f("maxErrors", "Maximum errors", "number", "Errors collected before stopping: a whole number from 1 to 1000. Leave blank to use 100; 0 is refused.")],
            input: [d("document", "Document", "any", false, "JSON value, JSON text or XML text. Defaults to the previous activity output.")],
            output: [d("valid", "Document valid", "boolean", false, "True when no schema or rule errors were found."), d("errors", "Validation errors", "object[]", false, "Every error found, up to Maximum errors."),
              d("errors.path", "Error path", "string", false, "JSON path such as $.items[0].qty, or the XML element path."), d("errors.message", "Error message", "string", false, "What failed."),
              d("errors.rule", "Failed rule", "string", false, "schema, xsd, xml, json, required, pattern, range, allowed or compare."),
              d("errorCount", "Error count", "integer", false, "Number of returned errors."), d("truncated", "More errors exist", "boolean", false, "True when Maximum errors was reached."),
              d("documentType", "Document type", "string", false, "json or xml, as validated."), d("payload", "Unchanged payload", "any", false, "The document as supplied, for the next activity.")],
            errors: [{type:"VALIDATION", description:"In fail mode, the document broke the schema or a business rule. details.errors lists every error with its path."},
              {type:"VALIDATION_CONFIGURATION", description:"The schema, project schema reference or rules are missing or invalid."}],
          },
        };
      })(),
      s3_list: {configuration:[awsRegion,bucket,f("limit", "Objects per page", "number")], input:[d("prefix", "Key prefix"),d("continuationToken", "Continuation token")], output:[d("objects", "Objects", "array"),d("continuationToken", "Next continuation token")], errors:cloudErrors},
      s3_get: {configuration:[awsRegion,bucket,f("maxBytes", "Maximum object bytes", "number")], input:[d("objectKey", "Object key")], output:[d("key", "Object key"),d("contentBase64", "Content (Base64)"),d("contentType", "Content type"),d("size", "Object bytes", "integer"),d("etag", "ETag")], errors:cloudErrors},
      s3_put: {configuration:[awsRegion,bucket,f("maxBytes", "Maximum object bytes", "number"),f("ifAbsent", "Write only if the key does not exist", "boolean")], input:[d("objectKey", "Object key"),d("payload", "Object content", "any"),d("contentBase64", "Binary content (Base64)"),d("contentType", "Content type")], output:[d("key", "Object key"),d("etag", "ETag"),d("versionId", "Version ID")], errors:cloudErrors},
      sqs_send: {configuration:[awsRegion,queue], input:[d("payload", "Message body", "any"),d("messageGroupId", "FIFO group ID"),d("deduplicationId", "FIFO deduplication ID")], output:[d("messageId", "Message ID")], errors:cloudErrors},
      sqs_receive: {configuration:[awsRegion,queue,visibility,interval,f("waitSeconds", "Long poll wait (seconds)", "number")], input:[], output:sqsFields, errors:cloudErrors},
      sqs_ack: {configuration:[awsRegion,queue], input:[d("receiptHandle", "Receipt handle")], output:[d("acknowledged", "Acknowledged", "boolean")], errors:cloudErrors},
      s3_event: {configuration:[awsRegion,queue,visibility,interval,f("waitSeconds", "Long poll wait (seconds)", "number")], input:[], output:[...sqsFields,d("records", "S3 change records", "array")], errors:cloudErrors},
      cdc_receive: {configuration:[channel,visibility,interval], input:[], output:[d("received", "Change available", "boolean"),d("changeId", "Change ID", "integer"),d("table", "Source table"),d("operation", "Database operation"),d("before", "Previous row", "object"),d("after", "New row", "object"),d("leaseToken", "Receipt token")], errors:cloudErrors},
      cdc_ack: {configuration:[channel], input:[d("changeId", "Change ID", "integer"),d("leaseToken", "Receipt token")], output:[d("acknowledged", "Acknowledged", "boolean")], errors:cloudErrors},
      email_send: {configuration:[mailConnection("smtp", "SMTP connection"), f("from", "From address", "text", "Sender address. Leave blank to use the connection's default sender."),
          f("subject", "Subject", "text", "Single-line subject. Unicode is encoded automatically."), f("textBody", "Plain-text body", "textarea", "Plain-text content. Combine with the HTML body to send both alternatives."),
          f("htmlBody", "HTML body", "textarea", "HTML content. Sent as an alternative to the plain-text body when both are set."), ...mailLimits, timeoutSeconds],
        input:[d("to", "To recipients", "any", false, "One address, a comma-separated list, an array of addresses, or {name, address} objects."),
          d("cc", "Cc recipients", "any", false, "Same formats as To."), d("bcc", "Bcc recipients", "any", false, "Delivered but never written to the message headers."),
          d("replyTo", "Reply-To addresses", "any", false, "Same formats as To."),
          d("attachments", "Attachments", "array", false, "Each attachment has a name, optional contentType and exactly one of contentBase64 or filePath."),
          d("attachments.name", "Attachment file name"), d("attachments.contentType", "Attachment content type"),
          d("attachments.contentBase64", "Attachment content (Base64)", "base64"), d("attachments.filePath", "Attachment file path"),
          d("headers", "Custom headers", "object", false, "Extra name/value headers such as X-Correlation-ID. Structural headers such as From, To and Content-Type are reserved.")],
        output:[d("messageId", "Message-ID"), d("accepted", "Accepted recipients", "array"), d("rejected", "Rejected recipients", "array"),
          d("rejected.address", "Rejected address"), d("rejected.code", "SMTP reply code", "integer"), d("rejected.message", "SMTP reply text"),
          d("recipientCount", "Recipients submitted", "integer"), d("sizeBytes", "Message bytes", "integer")],
        errors:[mailInvalid, mailAuth, {type:"EMAIL_SEND", description:"The SMTP server could not be reached, TLS failed, the sender or every recipient was refused, or the message was not accepted. The code is the SMTP reply or TIMEOUT, TLS, TLS_VERIFICATION, CONNECTION or RECIPIENTS_REFUSED."}]},
      email_receive: {configuration:[mailConnection("imap", "IMAP connection"), f("mailbox", "Mailbox", "text", "Mailbox to read. Defaults to INBOX."),
          f("unseenOnly", "Unread messages only", "boolean", "Search only messages without the \\Seen flag."), f("fromFilter", "From contains", "text", "Optional sender text to match."),
          f("subjectFilter", "Subject contains", "text", "Optional subject text to match."), f("since", "Received since (YYYY-MM-DD)", "text", "Optional earliest internal date."),
          f("maxMessages", "Maximum messages", "number", "Oldest matching messages first, from 1 to 500. Defaults to 10."),
          {...f("postAction", "After reading", "select", "mark_seen flags each returned message as read; none leaves the mailbox unchanged; move and delete act only on returned messages."), options:["mark_seen", "none", "move", "delete"]},
          {...f("moveToMailbox", "Move to mailbox", "text", "Destination mailbox for the move action."), when:(config: any) => config.postAction === "move"},
          ...mailLimits, f("includeAttachmentContent", "Include attachment content", "boolean", "Clear to return attachment metadata without Base64 content."), timeoutSeconds],
        input:[], output:[d("mailbox", "Mailbox"), d("count", "Messages returned", "integer"), d("available", "Matching messages", "integer"), d("messages", "Messages", "array"),
          ...emailFields("messages."), d("messages.uid", "IMAP UID"), d("messages.postAction", "Action applied"),
          d("skipped", "Skipped messages", "array"), d("skipped.uid", "Skipped IMAP UID"), d("skipped.sizeBytes", "Skipped message bytes", "integer"), d("skipped.reason", "Reason skipped")],
        errors:[mailInvalid, mailAuth, {type:"EMAIL_RECEIVE", description:"The IMAP server could not be reached, TLS failed, or the mailbox, search, fetch or post-action command failed."}]},
      email_parse: {configuration:[...mailLimits, f("includeAttachmentContent", "Include attachment content", "boolean", "Clear to return attachment metadata without Base64 content.")],
        input:[d("payload", "Message (.eml text)", "string", false, "Raw RFC 5322 / MIME message text. If not mapped, the previous output is used."),
          d("contentBase64", "Message bytes (Base64)", "base64", false, "Raw .eml bytes, for example from Read File or S3 Read Object. Takes precedence over payload.")],
        output:emailFields(""), errors:[{type:"VALIDATION", description:"The content is empty, not a message, not valid Base64, too large or has too many MIME parts."}]},
      graphql_invoke: {configuration:[{...f("resourceId", "HTTP client connection", "resource", "Optional shared HTTP client connection for the base URL, authentication, TLS, proxy, retries and redirects."), resourceType:"http"},
          f("url", "Endpoint URL or path", "text", "Absolute GraphQL endpoint URL, or a path such as /graphql relative to the connection's base URL."),
          {...f("query", "Query or mutation", "textarea", "GraphQL document sent as the query member of the request body."), required:true},
          f("operationName", "Operation name", "text", "Selects one operation when the document defines several."),
          f("allowPartialData", "Return partial data with errors", "boolean", "When the response has both data and errors, return them instead of raising GRAPHQL_ERROR.")],
        input:[d("variables", "Variables", "object", false, "JSON object of GraphQL variables."), d("headers", "Request headers", "object", false, "Extra HTTP headers. Content-Type and Accept are set by the activity.")],
        output:[d("data", "Response data", "any"), d("errors", "GraphQL errors", "array"), d("errors.message", "Error message"), d("errors.path", "Error path", "array"),
          d("errors.extensions", "Error extensions", "object"), d("hasErrors", "Errors returned", "boolean"), d("extensions", "Response extensions", "object"), d("statusCode", "HTTP status", "integer")],
        errors:graphqlErrors},
      ldap_search: {configuration:[directoryConnection, f("baseDn", "Search base DN", "text", "Defaults to the connection's base DN."),
          f("filter", "Filter", "text", "LDAP filter such as (&(objectClass=user)(sAMAccountName={account})). Each {name} is replaced by the escaped Filter parameter value."),
          {...f("scope", "Scope", "select", "subtree searches below the base, one searches direct children, base reads only the base entry."), options:["subtree", "one", "base"]},
          f("attributes", "Attributes", "text", "Comma-separated attribute names. Blank returns all user attributes."),
          f("sizeLimit", "Maximum entries", "number", "Entries returned at most, from 1 to 100000. Defaults to 1000. truncated is true when more exist."),
          f("pageSize", "Page size (0 = no paging)", "number", "Uses the simple paged results control for large directories such as Active Directory."),
          f("timeLimitSeconds", "Server time limit (seconds)", "number", "Zero leaves the limit to the server."), timeoutSeconds],
        input:[d("filterParameters", "Filter parameters", "object", false, "Values for {name} placeholders. Each value is escaped, so it cannot change the filter.")],
        output:[d("entries", "Entries", "array"), d("entries.dn", "Entry DN"), d("entries.attributes", "Entry attributes (lists of values)", "object"),
          d("count", "Entries returned", "integer"), d("truncated", "More entries exist", "boolean"), d("pages", "Pages read", "integer"), d("baseDn", "Search base DN"), d("filter", "Filter sent")],
        errors:ldapErrors},
      ldap_modify: {configuration:[directoryConnection, {...f("changeType", "Change", "select", "modify changes attribute values, add creates an entry, delete removes an entry."), options:["modify", "add", "delete"]}, timeoutSeconds],
        input:[d("dn", "Entry DN", "string", true, "Distinguished name of the entry to change."),
          d("attributes", "Attributes for add", "object", false, "Attribute name to value or list of values. Include objectClass. Use {\"base64\": \"...\"} for binary values."),
          d("changes", "Attribute changes", "array", false, "Changes for modify. Each has attribute, action (replace, add or delete) and values."),
          d("changes.attribute", "Attribute name"), d("changes.action", "Change action"), d("changes.values", "Values", "array")],
        output:[d("dn", "Entry DN"), d("changeType", "Change applied"), d("success", "Succeeded", "boolean"), d("resultCode", "LDAP result code", "integer"), d("description", "LDAP result")],
        errors:ldapErrors},
      // Webhook, hash, schedule window, template, JSON Patch, record query and OData activities.
      // typeof keeps tests that extract activityContract on its own working without the pack module.
      ...(typeof integrationToolkitContracts === "function" ? integrationToolkitContracts(f, d) : {}),
      ...(typeof messageStoreContracts === "function" ? messageStoreContracts(f, d) : {}),
      empty: { configuration: [], input: [], output: [d("payload", "Unchanged payload", "object")], errors: [] },
      assign: { configuration: [f("variable", "Variable", "taskVariable", "Select a Task Variable or a local variable in an enclosing loop.")], input: [d("value", "Assigned value", "any", true)], output: [d("name", "Variable name"), d("value", "Assigned value", "any")], errors: commonErrors.slice(2) },
      get_process_variable: { configuration: [f("variable", "Variable", "taskVariable", "Select a variable in the activity’s current scope.")], input: [d("default", "Default value", "any")], output: [d("name", "Variable name"), d("value", "Variable value", "any")], errors: commonErrors.slice(2) },
      join_records: {
        configuration: [f("recordKey", "Record key", "text", "Dotted path such as customer.id. Defaults to id."),
          f("referenceKey", "Reference key", "text", "Unique field in each reference row. Defaults to the record key."),
          {...f("joinMode", "Join mode", "select", "Left keeps unmatched rows with a null match. Inner omits them."), options:["Left","Inner"]}],
        input: [d("records", "Records", "array", true), d("referenceRows", "Reference rows", "array", true)],
        output: [d("joined","Record and match pairs","array"), d("matchedCount","Matched rows","integer"), d("unmatchedCount","Unmatched rows","integer")],
        errors: [{type:"InvalidInputException",description:"Check key paths, arrays, join mode and reference key uniqueness."}]
      },
      compare_records: {
        configuration: [f("recordKey", "Record key", "text", "Unique dotted path in both snapshots. Defaults to id.")],
        input: [d("previousRows", "Previous snapshot", "array", true), d("currentRows", "Current snapshot", "array", true)],
        output: [d("inserted","Inserted rows","array"), d("updated","Before and after pairs","array"), d("deleted","Deleted rows","array"), d("unchangedCount","Unchanged rows","integer")],
        errors: [{type:"InvalidInputException",description:"Each snapshot must be an array of objects with unique, nonblank keys."}]
      },
      control_totals: {
        configuration: [f("amountPath", "Amount field", "text", "Relative path in each record, such as pricing.net. Leave empty for an array of numbers or count only."),
          {...f("onMismatch", "On mismatch", "select", "Fail raises ControlTotalError. Report returns valid and errors for conditional routing."), options:["Fail","Report"]}],
        input: [d("records", "Records", "array", true), d("expectedCount", "Expected count", "integer", false, "Map the declared number of records. Supply at least one expected value."),
          d("expectedTotal", "Expected total", "any", false, "Map a decimal amount or numeric text from the batch header or trailer."), d("tolerance", "Absolute tolerance", "any", false, "Defaults to zero. The boundary is inclusive.")],
        output: [d("valid","Checks passed","boolean"),d("actualCount","Record count","integer"),
          d("actualTotal","Calculated total"),d("difference","Actual minus expected"),d("reason","Mismatch reason"),d("errors","Errors","array")],
        errors: [{type:"ControlTotalError",description:"A count, amount or tolerance was invalid, or the batch did not reconcile."}]
      },
      split_records: {configuration:[f("batchSize", "Records per batch", "number")], input:[d("payload", "Records", "array")], output:[d("batches", "Record batches", "array"),d("count", "Record count", "integer")], errors:[{type:"InvalidInputException",description:"Records or batch size are invalid."}]},
      deduplicate: {configuration:[f("stateFile", "Durable state file", "text"), {...f("namespace", "Message namespace", "text", "Use the same namespace for claims, receipts and replay."), required:true}, f("maxStateSizeMb", "State capacity (MB)", "number"), f("leaseSeconds", "Claim lease (seconds)", "number")], input:[d("messageKey", "Stable message key", "string"),d("payload", "Message payload", "any")], output:[d("accepted", "Claim accepted", "boolean"),d("duplicate", "Duplicate delivery", "boolean"),d("messageKey", "Message key", "string"),d("claimToken", "Claim token", "string"),d("status", "Claim status", "string"),d("payload", "Message payload", "any")], errors:[{type:"MessageStateException",description:"Durable state could not be read or written."}]},
      message_receipt: {configuration:[f("stateFile", "Durable state file", "text"), {...f("namespace", "Message namespace", "text", "Use the same namespace for claims, receipts and replay."), required:true}, f("maxStateSizeMb", "State capacity (MB)", "number"), {...f("action", "Receipt action", "select", "Complete after downstream work; fail retains the message for explicit replay."), options:["complete","fail"]},f("retentionSeconds", "Completed-key retention (seconds)", "number")], input:[d("messageKey", "Message key", "string"),d("claimToken", "Claim token", "string"),d("error", "Failure reason", "string")], output:[d("messageKey", "Message key", "string"),d("status", "Receipt status", "string")], errors:[{type:"MessageStateException",description:"Claim token is missing, stale or expired."}]},
      replay_messages: {configuration:[f("stateFile", "Durable state file", "text"), {...f("namespace", "Message namespace", "text", "Use the same namespace for claims, receipts and replay."), required:true}, f("maxStateSizeMb", "State capacity (MB)", "number"), {...f("action", "Replay action", "select", "List failed/expired messages or explicitly requeue one key. No downstream work runs automatically."), options:["list","requeue","purge"]},f("limit", "Maximum replay records", "number")], input:[d("messageKey", "Key to requeue", "string")], output:[d("messages", "Replay candidates", "array"),d("count", "Candidate count", "integer")], errors:[{type:"MessageStateException",description:"Message is not eligible for replay or state is unavailable."}]},
      aggregate_messages: {configuration:[f("stateFile", "Durable state file", "text"), {...f("namespace", "Message namespace", "text", "Use the same namespace for claims, receipts and replay."), required:true}, f("maxStateSizeMb", "State capacity (MB)", "number"),{...f("action", "Aggregation action", "select", "Append a message; flush emits a partial group only after its timeout."), options:["append","flush"]},f("expectedCount", "Completion count", "number"),f("maxGroupItems", "Maximum group records", "number"),f("timeoutSeconds", "Group timeout (seconds)", "number")], input:[d("correlationKey", "Correlation key", "string"),d("messageId", "Stable message ID", "string"),d("payload", "Message payload", "any")], output:[d("ready", "Group ready for delivery", "boolean"),d("records", "Completed group records", "array"),d("count", "Group count", "integer"),d("timedOut", "Group timed out", "boolean"),d("status", "Group status", "string")], errors:[{type:"MessageStateException",description:"Correlation, completion settings or capacity are invalid."}]},
      checkpoint: { configuration: [f("checkpointName", "Checkpoint name", "text", "Optional logical name stored in runtime execution metadata."), f("includeProcessState", "Include process state", "boolean")], input: [], output: [d("checkpointId", "Checkpoint ID"), d("timestamp", "Checkpoint timestamp", "dateTime")], errors: [{ type: "CheckpointException", description: "The process state could not be persisted." }] },
      sleep: { configuration: [f("duration", "Duration", "number"), { ...f("unit", "Unit", "select"), options: ["milliseconds", "seconds", "minutes"] }], input: [d("duration", "Dynamic duration", "number")], output: [d("sleptMilliseconds", "Elapsed delay", "integer")], errors: [{ type: "InvalidInputException", description: "Enter a finite nonnegative duration and select a supported time unit." }, { type: "INTERRUPTED", description: "The wait was interrupted or cancelled." }] },
      get_context: { configuration: [], input: [], output: [d("taskId", "Task ID"), d("activityId", "Activity ID"), d("environment", "Environment"), d("correlationId", "Correlation ID")], errors: [] },
      set_context: { configuration: [], input: [d("values", "Context values", "object", true)], output: [d("context", "Updated process context", "object")], errors: commonErrors.slice(2) },
      get_shared_variable: { configuration: [], input: [], output: [d("name", "Variable name"), d("value", "Shared value", "any")], errors: [] },
      set_shared_variable: { configuration: [], input: [d("value", "Shared value", "any", true)], output: [d("name", "Variable name"), d("value", "Shared value", "any")], errors: [] },
      external_command: { configuration: [f("command", "Command to execute", "textarea", "Executable and arguments. Shell pipes are intentionally not evaluated."), f("provideCommandOutput", "Provide command output", "boolean"), f("removeParameterQuotes", "Remove parameter quotes", "boolean"), f("outputFile", "Output filename"), { ...f("outputLineSplitting", "Output line splitting", "select"), options: ["None", "AtOperatingSystemLineEnd", "AtSpecifiedToken"] }, f("splitToken", "Specified split token"), f("workingDirectory", "Working directory"), f("environment", "Environment variables [NAME=value,...]"), f("replaceEnvironment", "Replace inherited environment", "boolean"), f("timeoutSeconds", "Timeout seconds", "number"), f("encoding", "Output encoding")], input: [d("command", "Dynamic command", "string"), d("input", "Standard input", "string"), d("outputFile", "Dynamic output file", "string"), d("environment", "Dynamic environment", "object|string"), d("workingDirectory", "Dynamic working directory", "string"), d("splitToken", "Dynamic split token", "string")], output: [d("returnCode", "Process return code", "integer"), d("output", "Standard output", "string|array"), d("error", "Standard error", "string|array"), d("outputFile", "Written output file")], errors: [{ type: "CommandExecutionError", description: "The operating system command could not start or timed out." }, { type: "FileIOError", description: "Command output could not be written to the configured file." }, { type: "InvalidInputException", description: "The command or line-splitting configuration is invalid." }] },
    };
    const selected = basic[op];
    return selected && ["deduplicate", "message_receipt", "replay_messages", "aggregate_messages"].includes(op)
      ? {...selected, configuration:[backend,...selected.configuration]} : selected || base;
  }
  return base;
}

function schemaDataFields(value: any, schemaPath?: string, schemaDocuments?: any[], rootArrayItems = false): DataField[] {
  if (!value) return [];
  const config = typeof value === "string" ? { targetSchemaText: value } : { targetSchema: value };
  return transformSchemaFields({...config, schemaPath, schemaDocuments, rootArrayItems}).map((field) => ({...d(field.path, field.name, field.type), minOccurs: field.minOccurs, maxOccurs: field.maxOccurs, repeating: field.repeating, required: field.required, xmlNamespace: field.xmlNamespace, xmlName: field.xmlName, xmlChoices: field.xmlChoices}));
}

export function formatSchemaOutputFields(node: any, fields: DataField[]): DataField[] {
  if (node.type !== "json" || node.config?.operation !== "parse" || node.config?.schemaType !== "XSD" || node.config?.xsdTreeOutput) return fields;
  // Parse JSON's schema-tree aliases use JSON attribute keys and '$' text;
  // XML parsing and render inputs use '@attribute' and '#text'.
  return fields.map(field => ({...field,
    key: field.key.split('.').map(part => part === '#text' ? '$' : part.replace(/^@/, '')).join('.'),
    label: field.label === '#text' ? '$' : field.label.replace(/^@/, '')}));
}

function activitySchemaAsset(node: any, schemas: any[]) {
  if (node.config?.schemaText && !node.config?.schemaId) return undefined;
  const id = node.config?.schemaId || (node.type === "flat" ? sharedDataFormat(node.config?.dataFormatId, schemas)?.schemaId : "");
  return (schemas.find((schema: any) => schema.id === id) ?? schemas.find((schema: any) => schema.name === id));
}

function activitySchemaText(node: any, schemas: any[]): string {
  const configured = node.config?.schemaText;
  const asset=activitySchemaAsset(node,schemas);
  return asset ? selectedSchemaText(asset.content,configured) : configured || "";
}

function sharedDataFormat(id: string, schemas: any[]) {
  const selected = (schemas.find((schema: any) => schema.id === id) ?? schemas.find((schema: any) => schema.name === id));
  try {
    const format = JSON.parse(selected?.content || "null")?.dataFormat;
    return format && typeof format === "object" && !Array.isArray(format) ? format : undefined;
  } catch { return undefined; }
}

function sharedDataFormatMappings(id: string, schemas: any[]): Record<string, string> {
  const asset = (schemas.find((item: any) => item.id === id) ?? schemas.find((item: any) => item.name === id));
  try {
    const mapping = JSON.parse(asset?.content || "{}").inputMappings?.["formatOptions.delimiter"];
    return typeof mapping === "string" && /^\$\{properties\.bw\.dataFormat\.[A-Za-z0-9_.-]+\}$/.test(mapping)
      ? { "formatOptions.delimiter": mapping } : {};
  } catch { return {}; }
}

export function boundaryFields(task: any, boundaryType: "start" | "end", schemas: any[]): DataField[] {
  if (!task) return [];
  if (task.library_origin) return schemaDataFields(task.library_contract?.[boundaryType === "start" ? "input" : "output"]);
  const boundary = (task.activities || []).find((activity: any) => activity.type === boundaryType);
  const config = boundary?.config || {};
  const schemaId = config.interfaceSchemaId;
  const selected = schemaId ? schemas.find((schema: any) => schema.id === schemaId) : null;
  const configured = selected ? selectedSchemaText(selected.content,config.interfaceSchemaText) : config.interfaceSchemaText;
  const modelSchema = boundaryType === "start" ? task.input_schema : task.output_schema;
  return schemaDataFields(configured || modelSchema, selected?.source_path || selected?.name, schemas);
}

const noSharedVariableResources: SharedVariable[] = [];
function selectedSharedVariable(node: any, variables: SharedVariable[]) {
  return isSharedVariableActivity(node) ? sharedVariableForConfig(node.config || {}, variables) : undefined;
}

function variableActivityIcon(node: any, task: any, sharedVariables: SharedVariable[]) {
  const config = node.config || {};
  if (isSharedVariableActivity(node)) {
    return <SharedVariableIcon scope={selectedSharedVariable(node, sharedVariables)?.scope ?? legacySharedVariableScope(config)}/>;
  }
  if (node.type === "basic" && ["assign", "get_process_variable"].includes(config.operation)) {
    const name = config.inputMappings?.variable ? literalVariableBinding(config.inputMappings.variable) : config.variable;
    if (name && activityGroupVariables(node, task, [], [], [], false).some(variable => variable.name === name && variable.taskDeclaration)) {
      return <TaskVariableIcon aria-hidden="true"/>;
    }
  }
}

function variableValueContract(variable: TaskVariable, schemas: any[], includeFields = true) {
  const asset = schemas.find(item => item.id === variable.schema_id);
  const path = asset && (asset.source_path || asset.name);
  if (asset && (/\.(xml|xsd)$/i.test(path) || isXsdSchema(asset.content))) return {type: "string", fields: []};
  let type: string = variable.data_type || "any";
  if (asset && type === "any") {
    try {
      const root = mappingSchemaDefinition(JSON.parse(asset.content));
      if (typeof root?.type === "string") type = root.type;
    } catch { /* Keep the editor usable while an asset is being repaired. */ }
  }
  const fields = includeFields && asset ? schemaDataFields(asset.content, path, schemas, type === "array") : [];
  return {type: type === "any" && fields.length ? "object" : type, fields};
}

function variableContractFields(field: DataField, type: string, fields: DataField[]) {
  return [{...field, type, ...(type === "array" ? {repeating: true} : {})},
    ...fields.map(child => ({...child, key: `${field.key}.${child.key}`}))];
}

function resolvedActivityContract(node: any, task: any, tasks: any[], schemas: any[], resources: any[] = [], sharedVariables: SharedVariable[] = []): Contract {
  const contract = activityContract(node);
  const shared = sharedVariables.length ? selectedSharedVariable(node, sharedVariables) : undefined;
  if (shared) {
    const {type, fields} = variableValueContract(shared, schemas);
    return {...contract,
      input: node.config.operation === "set_shared_variable" ? contract.input.flatMap(field => field.key === "value" ? variableContractFields(field, type, fields) : [field]) : [],
      output: contract.output.flatMap(field => field.key === "value" ? variableContractFields(field, type, fields) : [field])};
  }
  if (contract.configuration.some(field => field.type === "taskVariable")) {
    const nameMapping = node.config?.inputMappings?.variable;
    const name = nameMapping ? literalVariableBinding(nameMapping) : node.config?.variable;
    const variable = name && activityGroupVariables(node, task, [], [], [], false).find(entry => entry.name === name);
    if (variable) {
      const declaration = variable.taskDeclaration;
      const {type, fields} = declaration ? variableValueContract(declaration, schemas) : {type: variable.type, fields: []};
      return {...contract,
        input: contract.input.flatMap(field => field.key === "value" ? variableContractFields(field, type, fields) : [{...field, type}]),
        output: contract.output.flatMap(field => field.key === "value" ? variableContractFields(field, type, fields) : [field])};
    }
  }
  if (node.type === "http_listener" || (node.type === "rest" && node.config?.operation === "receiver")) {
    const declarations: RequestParameter[] = Array.isArray(node.config?.requestParameters) ? node.config.requestParameters : [];
    const groups = {pathParameters: "path", query: "query", headers: "header"};
    contract.output = contract.output.flatMap(field => {
      const location = groups[field.key as keyof typeof groups];
      if (!location) return [field];
      return [field, ...declarations.filter(parameter => parameter.in === location && parameter.name?.trim()).map(parameter => {
        const name = parameter.name.trim();
        return {...d(`${field.key}.${location === "header" ? name.toLowerCase() : name}`, name, parameter.type),
          required: location === "path" || parameter.required};
      })];
    });
    const schema = node.config?.requestSchema;
    const fields = schemaDataFields(schema);
    if (fields.length) {
      const xml = typeof schema === "string" && schema.trimStart().startsWith("<");
      const root = xml ? "xmlBody" : "body";
      const bodyFields = fields.map(child => ({ ...child, key: `${root}.${child.key}` }));
      const output = contract.output.flatMap(field => {
        if (field.key !== "body") return [field];
        if (!xml) return [field, ...bodyFields];
        return [d(root, "Request body (XML fields)", "object"), ...bodyFields, d("body", "Raw request body", "any")];
      });
      return { ...contract, output };
    }
  }
  if (node.type === "http_response") {
    const endpoint = task?.activities?.find((activity: any) =>
      activity.type === "http_listener" || (activity.type === "rest" && activity.config?.operation === "receiver"),
    );
    const fields = schemaDataFields(endpoint?.config?.responseSchema);
    if (fields.length) return {
      ...contract,
      input: contract.input.flatMap(field => field.key === "body"
        ? [{ ...field, required: true }, ...fields.map(child => ({ ...child, key: `body.${child.key}` }))]
        : [field]),
    };
  }
  if (node.type === "sap" && node.config?.operation === "idoc_parser") {
    const resource = resources.find((item: any) => item.id === node.config?.resourceId);
    const selected = resource?.config?.idocCatalog?.find((item: any) => item.idocType === node.config?.idocType) || resource?.config?.selectedIdoc;
    const mode = String(node.config?.idocOutputMode || "JSON").toUpperCase();
    if (mode === "JSON" && selected?.schema) {
      const fields = schemaDataFields(selected.schema);
      if (fields.length) return { ...contract, output: [...fields.map((field: any) => ({ ...field, key: `SAPIDoc.${field.key}` })), d("format", "Output format")] };
    }
    if (mode === "XML") {
      // XML mode is parsed XML data, not just a serialized payload. Publish
      // the reusable object tree as the primary output; IDocXML/payload remain
      // available when a downstream connector explicitly needs XML text.
      const fields = selected?.schema ? schemaDataFields(selected.schema) : [];
      return {
        ...contract,
        output: [
          ...fields.map((field: any) => ({ ...field, key: `xmlObject.${field.key}` })),
          d("xmlObject", "Parsed IDoc XML object", "object"),
          d("IDocXML", "Serialized IDoc XML", "string"),
          d("payload", "XML payload", "string"),
          d("format", "Output format"),
        ],
      };
    }
  }
  if (["xml", "json", "flat"].includes(node.type)) {
    if(node.type==="flat" && node.config?.streaming)return contract;
    if (node.type === "json" && node.config?.schemaType === "Generic") return contract;
    const asset = activitySchemaAsset(node, schemas);
    const schemaText = activitySchemaText(node, schemas);
    let flatArrayRoot = false;
    let schemaInput = schemaText;
    if (node.type === "flat" && node.config?.nestedRecords && schemaText.trimStart().startsWith("{")) {
      try {
        const schema = JSON.parse(schemaText);
        if (schema.type === "array") {
          flatArrayRoot = true;
          schemaInput = JSON.stringify({type:"object", properties:{records:schema}});
        }
      } catch { /* The schema editor reports invalid JSON. */ }
    }
    const schemaFields = formatSchemaOutputFields(node, schemaDataFields(schemaInput, asset?.source_path || asset?.name, schemas));
    const parsing = node.config?.operation === "parse";
    const documentFields = parsing && node.config?.includeStructuredDocument
      ? [d("structuredDocument", "Structured document", "object"),
        ...schemaFields.map(field => ({...field, key: `structuredDocument.${field.key}`}))] : [];
    if (!schemaFields.length) return documentFields.length ? {...contract, output: [...contract.output, ...documentFields]} : contract;
    const flatLeaves = schemaFields.filter((field) => !schemaFields.some((candidate) => candidate.key.startsWith(`${field.key}.`)));
    let nestedRecordFields: DataField[] = [];
    if (node.type === "flat" && node.config?.nestedRecords) {
      const xml = schemaText.trimStart().startsWith("<");
      const xmlRoot = xml ? schemaFields[0].key : "";
      const prefix = xmlRoot ? `${xmlRoot}.` : "";
      const members = schemaFields.filter(field => field.key.startsWith(prefix) && !field.key.slice(prefix.length).includes("."));
      const selected = node.config?.recordElement;
      const record = selected ? members.find(field => field.repeating && field.key.slice(prefix.length) === selected)
        : members.length === 1 && members[0].repeating ? members[0] : undefined;
      const root = flatArrayRoot ? "records" : record?.key || xmlRoot;
      const recordPrefix = root ? `${root}.` : "";
      nestedRecordFields = schemaFields.filter(field => field.key.startsWith(recordPrefix))
        .map(field => ({...field, key:`records.${field.key.slice(recordPrefix.length)}`}));
    }
    const fields = node.type === "flat"
      ? [d("records", "Records", "array", !parsing), ...(node.config?.nestedRecords ? nestedRecordFields : flatLeaves.map((field) => ({ ...field, key: `records.${field.label}` })))]
      : schemaFields;
    const mappedFields = parsing ? [...fields, ...documentFields] : fields;
    const mappedKeys = new Set(mappedFields.map(field => field.key));
    return parsing ? { ...contract, output: [...contract.output.filter(field => !mappedKeys.has(field.key)), ...mappedFields] }
      : { ...contract, input: [...contract.input.filter(field => !mappedKeys.has(field.key)), ...mappedFields] };
  }
  if (node.type === "avro") {
    const parsing = node.config.operation === "parse";
    const schemaId = (parsing && node.config.avroReaderSchemaId) || node.config.avroSchemaId;
    const asset = (schemas.find(item => item.id === schemaId) ?? schemas.find(item => item.name === schemaId));
    if (!asset) return contract;
    try {
      const record = avroMappingSchema(asset.content);
      const value = ["datum", "single-object"].includes(node.config.avroMode) ? record : { type: "array", items: record };
      const fields = schemaDataFields(JSON.stringify({ type: "object", properties: { value } }));
      return parsing ? { ...contract, output: [...fields, ...contract.output.filter(field => field.key !== "value")] }
        : { ...contract, input: [...fields, ...contract.input.filter(field => field.key !== "value")] };
    } catch { return contract; }
  }
  if (node.type === "snowflake" && node.config?.entityMetadata?.columns?.length) {
    const columns = node.config.entityMetadata.columns.map((column: any) => d(column.name, column.name, column.xsdType || "string", !!column.notNull));
    if (node.config.operation === "query") return { ...contract, output: [d("rows", "Query result records", "array"), ...columns.map((field: DataField) => ({ ...field, key: `rows.${field.key}` })), d("rowCount", "Rows returned", "integer")] };
    if (["insert", "update", "delete"].includes(node.config.operation)) return { ...contract, input: [
      d("records", "Snowflake records", "array", node.config.operation !== "delete"),
      ...columns.map((field: DataField) => ({ ...field, key: `records.${field.key}`, required: node.config.operation === "insert" && field.required })),
    ] };
  }
  if (node.type === "jdbc" && node.config?.outputColumns?.length && ["query", "dynamic"].includes(node.config?.operation)) {
    const columns = node.config.outputColumns.map((column: any) => d(`resultSet.Record.${column.name}`, column.name, column.xsdType || column.dataType || "string"));
    return { ...contract, output: [...contract.output.filter((field) => field.key !== "resultSet.Record"), ...columns] };
  }
  if (node.type === "start") {
    if (node.config?.outputSchema) {
      const payload = node.config.outputSchema;
      const output = schemaDataFields(payload);
      if (node.config.mapRootDirectly) return { ...contract, input: output, output };
      const input = payload.type === "array"
        ? schemaDataFields({ ...payload, type: "object", properties: { payload } })
        : [d("payload", "Payload", payload.type || (output.length ? "object" : "any")),
          ...output.map(field => ({ ...field, key: `payload.${field.key}` }))];
      return { ...contract, input, output };
    }
    const fields = boundaryFields(task, "start", schemas);
    return fields.length ? { ...contract, input: [], output: fields } : contract;
  }
  if (node.type === "end") {
    const fields = boundaryFields(task, "end", schemas);
    const mappings = node.config?.inputMappings;
    if (mappings && Object.keys(mappings).length === 1 && Object.prototype.hasOwnProperty.call(mappings, "result") &&
        !fields.some(field => field.key === "result")) {
      const type = task?.output_schema?.type;
      return {...contract, input: [d("result", "Complete result", typeof type === "string" ? type : "any")],
        output: fields.length ? fields : contract.output};
    }
    return fields.length ? { ...contract, input: fields, output: fields } : contract;
  }
  if (node.type === "call_task") {
    const dynamic = String(node.config?.dynamicTaskId || "").trim();
    const designTimeId = dynamic && !dynamic.startsWith("${") ? dynamic : node.config?.taskId;
    const called = resolveWorkspaceSubtask(tasks, designTimeId || "") ?? resolveWorkspaceSubtask(tasks, node.config?.taskId || "");
    const input = boundaryFields(called, "start", schemas), declared = boundaryFields(called, "end", schemas);
    // Without an End schema, the Subtask returns the fields its End maps.
    const returned = Object.keys(called?.activities?.find((activity: any) => activity.type === "end")?.config?.inputMappings || {});
    const output = declared.length || returned.includes("result") ? declared
      : [...new Set(returned.map(path => path.split(".")[0]))].map(key => d(key, key, "any"));
    const mapped = Object.keys(node.config?.inputMappings || {});
    const inputs = new Set(input.map(field => field.key));
    const legacyPayloadFields = mapped.includes("payload") && !inputs.has("payload") ||
      mapped.some(path => path.startsWith("payload.") && !inputs.has(path) && inputs.has(path.slice("payload.".length)));
    return {
      ...contract,
      input: legacyPayloadFields ? [d("payload", "Payload", "object"), ...input.map(field => ({ ...field, key: `payload.${field.key}` }))]
        : input.length ? input : contract.input,
      output: output.length ? output : contract.output,
    };
  }
  return contract;
}

// Build Catch creates Catches that compare the fault type exactly. Several
// documented contract names differ from what the runtime raises (File, FTP and
// SFTP raise Python class names; DataCompose raises generic Python errors;
// Snowflake reports its JDBC number as the fault code). Offer the names a
// Catch can actually match. Keys are "type" or "type:operation".
const runtimeFaultCatalog: Record<string, {drop?: string[]; add?: string[]; only?: string[]}> = {
  // Listener starters validate requests before a job starts; no Catch sees those faults.
  "http_listener": {only: []}, "rest:receiver": {only: []}, "soap:service": {only: []},
  file: {drop: ["FILE_NOT_FOUND", "FILE_IO", "PERMISSION"], add: ["FileNotFoundError", "FileExistsError", "PermissionError", "OSError", "ValueError"]},
  "file:path_parts": {only: []},
  ftp: {only: ["TimeoutError", "ConnectionRefusedError", "error_perm", "error_temp", "FileExistsError", "ValueError"]},
  sftp: {only: ["TimeoutError", "ConnectionRefusedError", "AuthenticationException", "SSHException", "NoValidConnectionsError",
    "FileNotFoundError", "PermissionError", "FileExistsError", "ValueError"]},
  "soap:request_reply": {only: ["SOAP_FAULT", "HTTP_CONNECTIVITY", "HTTP_TIMEOUT", "HTTP_CLIENT_ERROR", "HTTP_SERVER_ERROR", "HTTP_CONFIGURATION"]},
  mapper: {only: ["ValueError", "ValidationException", "MappingExecutionLimit"]},
  log: {only: []},
  // SAP raises the SAP_* types documented per operation; listener faults occur before a job starts.
  "sap:idoc_listener": {only: []}, "sap:rfc_bapi_listener": {only: []},
  jdbc: {drop: ["InvalidSQLTypeException", "InvalidTimeZoneException", "LoginTimedOutException"], add: ["JDBCConnectionException"]},
  jms: {drop: ["ActivityTimedOutException", "JMSInvalidInputException", "JMSSessionCreateException"]},
  ems: {drop: ["ActivityTimedOutException", "JMSInvalidInputException", "JMSSessionCreateException"]},
  // Email, GraphQL, LDAP and Excel write raise exactly these types (email_connectors.py, graphql_connector.py, directory_connectors.py).
  "basic:email_send": {only: ["VALIDATION", "EMAIL_AUTHENTICATION", "EMAIL_SEND"]},
  "basic:email_receive": {only: ["VALIDATION", "EMAIL_AUTHENTICATION", "EMAIL_RECEIVE"]},
  "basic:email_parse": {only: ["VALIDATION"]},
  "basic:graphql_invoke": {only: ["VALIDATION", "GRAPHQL_ERROR", "HTTP_CONFIGURATION", "HTTP_CONNECTIVITY", "HTTP_TIMEOUT", "HTTP_CLIENT_ERROR", "HTTP_SERVER_ERROR", "HTTP_BAD_RESPONSE", "HTTP_CIRCUIT_OPEN"]},
  "basic:ldap_search": {only: ["VALIDATION", "LDAP_AUTHENTICATION", "LDAP_ERROR"]},
  "basic:ldap_modify": {only: ["VALIDATION", "LDAP_AUTHENTICATION", "LDAP_ERROR"]},
  "excel:write": {only: ["EXCEL_WRITE"]},
};
// Never raised under these names: retries re-raise the last fault, and
// connection failures use each activity's documented connection fault.
const unraisedFaultNames = new Set(["CONNECTIVITY", "RETRY_EXHAUSTED"]);

export function runtimeActivityFaults(activity: any, documented: string[]): string[] {
  const operation = String(activity?.config?.operation || "");
  const rule = runtimeFaultCatalog[`${activity?.type}:${operation}`] ?? runtimeFaultCatalog[activity?.type];
  let names = rule?.only ?? documented.filter(name => !unraisedFaultNames.has(name) && !rule?.drop?.includes(name));
  if (rule?.add && !rule.only) names = [...names, ...rule.add];
  if (activity?.type === "file" && operation === "checksum" && !names.includes("FileChecksumMismatchError")) names = [...names, "FileChecksumMismatchError"];
  // Snowflake raises SNOWFLAKE_DATABASE_JDBC with the numbered JDBC error as its code.
  names = names.map(name => /^SNOWFLAKE_DATABASE_JDBC-\d+$/.test(name) ? "SNOWFLAKE_DATABASE_JDBC" : name);
  return [...new Set(names)];
}

/** Resolve a Call Sub Task reference as the runtime does: exact ID, then name or package path. */
export function calledSubtaskFor(tasks: any[], reference: unknown): any {
  const value = String(reference ?? "").trim();
  if (!value) return undefined;
  const subtasks = tasks.filter(candidate => (candidate?.kind ?? "subtask") === "subtask");
  const exact = subtasks.find(candidate => candidate.id === value);
  if (exact) return exact;
  const key = (text: string) => text.split("/").map(part => part.normalize("NFKC").trim().split(/\s+/).join("-").toLowerCase()).join("/");
  const qualified = value.includes("/");
  const matches = subtasks.filter(candidate => key(qualified ? `${candidate.package_path || "Default"}/${candidate.name}` : String(candidate.name ?? "")) === key(value));
  return matches.length === 1 ? matches[0] : undefined;
}

type TaskExceptionAnalysis = { options: string[]; evidence: Map<string, Set<string>> };
// Results are cached per immutable task, task list and schema list, so the
// Build Catch dialog and its callers do not repeat the contract analysis.
const taskExceptionCache = new WeakMap<object, WeakMap<object, WeakMap<object, TaskExceptionAnalysis>>>();
const emptyCacheKey = {};

export function possibleTaskExceptions(task: any, tasks: any[] = [], schemas: any[] = [], evidence = new Map<string, Set<string>>()): string[] {
  const cacheable = !!task && typeof task === "object";
  const byTasks = cacheable ? taskExceptionCache.get(task) : undefined;
  const cached = byTasks?.get(tasks || emptyCacheKey)?.get(schemas || emptyCacheKey);
  const analysis = cached ?? analyseTaskExceptions(task, tasks || [], schemas || []);
  if (!cached && cacheable) {
    const tasksMap = byTasks ?? new WeakMap();
    const schemaMap = tasksMap.get(tasks || emptyCacheKey) ?? new WeakMap();
    schemaMap.set(schemas || emptyCacheKey, analysis);
    tasksMap.set(tasks || emptyCacheKey, schemaMap);
    taskExceptionCache.set(task, tasksMap);
  }
  for (const [type, sites] of analysis.evidence) evidence.set(type, new Set([...(evidence.get(type) ?? []), ...sites]));
  return [...analysis.options];
}

function analyseTaskExceptions(task: any, tasks: any[], schemas: any[]): TaskExceptionAnalysis {
  const values = new Set<string>(["RUNTIME"]), visited = new Set<any>();
  const evidence = new Map<string, Set<string>>();
  const priorities = new Map<string, number>();
  const network = ['http','rest','soap','jdbc','ftp','sftp','amqp','kafka','pubsub','ems','jms','sap','snowflake'];
  const visit = (current: any) => {
    if (!current || visited.has(current)) return;
    visited.add(current);
    for (const activity of current.activities || []) {
      if (activity.type === "catch" || activity.config?.generatedByCatchAI) continue;
      const record = (type: string, weight: number) => {
        // A dynamic type such as ${vars.kind} is only known at runtime; a literal Catch cannot match it.
        if (!type || type.includes("${")) return;
        values.add(type);
        const sites = evidence.get(type) ?? new Set<string>();
        sites.add(`${current.name || current.id} / ${activity.name || activity.id}`);
        evidence.set(type, sites);
        priorities.set(type, Math.max(priorities.get(type) || 0, weight));
      };
      if (activity.type === "throw") record(String(activity.config?.errorType || "UserDefinedException"), 9);
      else {
        const documented = resolvedActivityContract(activity, current, tasks, schemas).errors.map(error => error.type)
          .filter(type => !(activity.config?.operation === 'parse' && /_RENDER$/.test(type)) &&
            !(activity.config?.operation === 'render' && /_PARSE$/.test(type)));
        runtimeActivityFaults(activity, documented).forEach(type => {
          const frequent = /timeout|connectivity|connection|connectionrefused/i.test(type) && network.includes(activity.type) ||
            /parse|validation|mapping|valueerror/i.test(type) && ['mapper','xml','json','avro','flat'].includes(activity.type);
          record(type, frequent ? 6 : type === 'TASK_NOT_FOUND' ? 0 : 2);
        });
      }
      if (activity.config?.advanced?.circuitEnabled === true) {
        record("CircuitOpen", 4);
        record("CircuitBreakerCapacity", 2);
      }
      if (activity.type === "call_task") {
        const dynamic = String(activity.config?.dynamicTaskId || "").trim();
        const target = dynamic && !dynamic.includes("${") ? dynamic : activity.config?.taskId;
        const called = calledSubtaskFor(tasks, target);
        const spawned = activity.config?.spawn === true || String(activity.config?.spawn).toLowerCase() === "true";
        const protectedLibrary = called?.library_origin && called.library_origin.alias !== current.library_origin?.alias;
        // A spawned child runs detached, and a protected library task reports only LibraryTaskException.
        if (protectedLibrary && !spawned) record("LibraryTaskException", 4);
        else if (!spawned) visit(called);
      }
    }
  };
  visit(task);
  const score = (type: string) => (priorities.get(type) ?? -1) + Math.min(4, evidence.get(type)?.size ?? 0);
  return { options: [...values].sort((left,right) => score(right) - score(left) || left.localeCompare(right)), evidence };
}

function runtimeMappableInputs(node: any, contract: Contract): DataField[] {
  if (node.type === "http" || (node.type === "rest" && node.config?.operation === "invoke")) return httpRequestOccurrences(contract.input,httpInputMappings(node.config || {}));
  if (["xml", "json", "flat"].includes(node.type)) return contract.input;
  if (["start", "timer", "http_listener"].includes(node.type) || (node.type === "file" && node.config?.operation === "poll")) return contract.input;
  const existing = new Set(contract.input.map((field) => field.key));
  const inferred = (field: Field) => field.type === "number" ? "number" : field.type === "boolean" ? "boolean" : "string";
  const dynamic = contract.configuration
    .filter((field) => !existing.has(field.key) && !field.secret && !["resource", "task", "taskVariable", "idoc", "snowflake_entity"].includes(field.type || "text"))
    .map((field) => d(field.key, field.label, inferred(field), !!field.required && (!field.when || !!field.when(node.config || {})), field.help));
  const configuredJdbcParameters = Array.isArray(node.config?.preparedParameters) ? node.config.preparedParameters : [];
  const jdbcParameters = node.type === "jdbc"
    ? (configuredJdbcParameters.length ? configuredJdbcParameters : (node.config?.preparedParameterNames || []).map((name: string) => ({ name, type: "string" })))
      .filter((parameter:any)=>String(parameter.direction||'IN').toUpperCase()!=='OUT')
      .map((parameter: any) => d(`parameters.${parameter.name}`, parameter.name, parameter.type || "string", true, `Prepared SQL value for :${parameter.name}.`))
    : [];
  const inputs = jdbcParameters.length ? contract.input.map(field => field.key === "parameters" ? { ...field, required: true } : field) : contract.input;
  return [...inputs, ...jdbcParameters, ...dynamic];
}

const isParseRender = (node: any) => ["xml", "json", "flat"].includes(node.type);

function formatInputMappings(config: any, contract: Contract) {
  const values = { ...(config.inputMappings || {}) };
  const legacy = new Map<string,string>();
  for (const field of contract.input.filter(field => field.key.startsWith("formatOptions."))) {
    const key = field.key.split(".")[1];
    if (key in values) {
      values[field.key] ??= values[key];
      delete values[key];
    }
    if (!contract.configuration.some(option => option.key === key)) legacy.set(key,field.key);
  }
  if (config.filePath && contract.input.some(field => field.key === "fileName")) legacy.set("filePath", "fileName");
  for (const [key, target] of legacy) {
    if (key in values) {
      values[target] ??= values[key];
      delete values[key];
    }
    if (target in values || config.formatOptions && key in config.formatOptions) continue;
    const value = config[key];
    if (value === "" || value == null) continue;
    values[target] = typeof value === "string" && /\$\{[^}]+\}/.test(value)
      ? value : `__mina_constant__:${JSON.stringify(value)}`;
  }
  return { values, legacy };
}

function DocumentationStructure({ title, fields }: { title: string; fields: DataField[] }) {
  const rows = dataTreeRows(fields), tree = useTreeCollapse();
  return <section><h3>{title}</h3>{fields.length ? <div className="documentation-tree">{rows.map((field) => { if (!tree.visible(field.path)) return null; const group = field.group || hasTreeChildren(rows, field); return <div key={field.path} style={{ "--doc-depth": field.depth } as React.CSSProperties} className={group ? "group" : ""}>{group ? <TreeToggle path={field.path} label={field.label} collapsed={tree.collapsed.has(field.path)} toggle={tree.toggle}/> : <i className="tree-elbow"/>}<span>{field.name}</span><code>{group ? "object" : field.type}</code><b>{field.required ? "required" : ""}</b><small>{field.help}</small></div>; })}</div> : <p>No explicit {title.toLowerCase()} fields are required for this operation.</p>}</section>;
}

function ActivityEditorGuidance({ type }: { type: string }) {
  const groups = ["ActivityEditor", "InputEditor", "MappingContextMenu", "ExpandedInputMappingDialog", "OutputEditor", "AdvancedEditor", "ErrorEditor"];
  if (["mapper", "transform", "ai_transform", "script_transform"].includes(type)) groups.push("TransformSchemaEditor", "TransformPoliciesEditor", "AIMappingAssistance", "TransformInputEditor", "TransformOutputEditor", "TransformMapTestEditor");
  if (type === "script_transform") groups.push("ScriptTransformScriptEditor", "ScriptTransformTestEditor");
  if (type === "timer") groups.push("SchedulerEditor");
  if (type === "jdbc") groups.push("JdbcDesigner");
  if (type === "call_task") groups.push("CallTaskRoutingEditor");
  if (type === "catch") groups.push("CatchAIEditor");
  if (["start", "end"].includes(type)) groups.push("TaskBoundarySchemaEditor");
  if (["xml", "json", "flat"].includes(type)) groups.push("DataContractSchemaEditor");
  const wording = [...new Set(groups.flatMap(group => activityGuidance[group] || []))];
  return <section className="activity-editor-guidance"><h3>Editor guidance</h3>{wording.map(text => <p key={text}>{text}</p>)}</section>;
}

export function activityInputMappingTypes(node:any, task:any, tasks:any[], schemas:any[], resources:any[], sharedVariables:SharedVariable[] = []) {
  const fields = runtimeMappableInputs(node, resolvedActivityContract(node, task, tasks, schemas, resources, sharedVariables));
  return Object.fromEntries(dataTreeRows(fields).map(field => [field.path, field.validationType || field.type || 'any']));
}

function requiredInputDefaults(
  node: any, fields: (DataTreeRow | SchemaTreeField)[], inputs: Record<string, unknown>, resources: any[],
) {
  const config = node.config || {};
  const type = node.type, operation = config.operation;
  const shared = ["ftp", "sftp", "soap", "sap"].includes(type)
    ? resources.find(resource => resource.id === config.resourceId)?.config : undefined;
  const settings = { ...shared, ...config };
  const defaults: Record<string, unknown> = {};
  const aliases: Record<string, string[]> = {};
  if (type === "file") aliases.path = ["filePath"];
  if (type === "json" && operation === "parse") aliases.jsonString = ["source", "value"];
  if (type === "flat") aliases.records = ["Rows", "source"];
  if (["kafka", "ems", "jms"].includes(type)) aliases.message = ["data"];
  if (type === "pubsub") aliases.data = ["message"];
  if (type === "amqp") aliases.body = ["message"];
  const supplied = (key: string) => {
    const value = inputs[key];
    const mapped = value && typeof value === "object" && "$rule" in value
      ? ("enabled" in value && value.enabled === false ? undefined : mappingSource(value)) : value;
    return hasInputValue(mapped) ? mapped : settings[key];
  };
  for (const { path } of fields) {
    const root = path.split(".")[0];
    if (Object.prototype.hasOwnProperty.call(settings, root)) defaults[root] = settings[root];
  }
  for (const [target, alternatives] of Object.entries(aliases)) {
    if (!hasInputValue(defaults[target])) {
      defaults[target] = alternatives.map(supplied).find(hasInputValue);
    }
  }
  if (type === "jdbc" && Array.isArray(config.parameters)) {
    const names = config.preparedParameters?.length ? config.preparedParameters.map((parameter: any) => parameter.name) : config.preparedParameterNames || [];
    defaults.parameters = Object.fromEntries(config.parameters.slice(0, names.length).map((parameter: any, index: number) =>
      [names[index], parameter && typeof parameter === "object" && "value" in parameter ? parameter.value : parameter]));
  }
  if (type === "jdbc" && config.batchUpdate === true && ["insert", "update", "delete"].includes(operation) && hasInputValue(supplied("records"))) {
    // In batch mode the records supply the prepared parameters for each execution.
    return { fields: fields.filter(field => field.path !== "parameters" && !field.path.startsWith("parameters.")), defaults };
  }
  const attributes = type === "pubsub" ? supplied("attributes") : undefined;
  if (hasInputValue(attributes)) {
    let entries = attributes;
    if (typeof attributes === "string") {
      try { entries = JSON.parse(attributes.replace(/^__mina_constant__:/, "")); } catch { /* Expression resolved at runtime. */ }
    }
    if (hasInputValue(entries) && (typeof entries !== "object" || Object.keys(entries as object).length)) defaults.data ??= "${last}";
  }
  // These payload bindings are alternatives to mapping the render schema field by field.
  if ((type === "xml" || type === "json") && operation === "render" &&
      ["value", "source", "xmlString", ...(type === "xml" ? ["bwRenderInput"] : [])].some(key => hasInputValue(supplied(key)))) {
    return { fields: [], defaults };
  }
  // The runtime unwraps a single payload/result binding at a task boundary.
  if (type === "end" || type === "call_task") {
    const wrapper = type === "end" ? "result" : "payload";
    if (Object.keys(inputs).length === 1 && hasInputValue(inputs[wrapper]) && !fields.some(field => field.path === wrapper)) {
      return { fields: fields.map(field => ({ ...field, path: `${wrapper}.${field.path}` })), defaults: {} };
    }
    return { fields, defaults: {} };
  }
  return { fields, defaults };
}

export function activityMappingIssues(node:any, task:any, tasks:any[], schemas:any[], resources:any[], requiredOnly = false, sharedVariables:SharedVariable[] = []) {
  const config = node.config || {}, issues: Array<{ path: string; error: string; target?: InputTarget }> = [];
  const mapper = isMapperActivity(node.type);
  if (mapper && config.streamEnabled) {
    for (const field of activityContract(node).input) {
      if (field.required && !config.inputMappings?.[field.key])
        issues.push({path:field.key, error:"Map a streaming file path or set a default in Configuration."});
    }
  }
  const contract = mapper ? undefined : resolvedActivityContract(node, task, tasks, schemas, resources, sharedVariables);
  const fields = contract ? dataTreeRows(runtimeMappableInputs(node, contract)) : mapperSchemaFields(config, schemas);
  const types = Object.fromEntries(fields.map(field => [field.path, ("validationType" in field && field.validationType) || field.type || "any"]));
  const rules = mapper ? activeDataComposeRules(dataComposeRuleList(config.mappings)) : activityMappingRules(config.inputMappings || {});
  if (fields.some(field => field.required) && !isEventActivity(node) && !(mapper && (config.xmlStylesheet || config.generatedXmlBinding))) {
    const expressionInputs = contract && isParseRender(node) ? formatInputMappings(config, contract).values : config.inputMappings || {};
    const coverageRules = mapper ? rules : activityMappingRules(expressionInputs);
    const fallback = mapper ? { fields, defaults: {} } : requiredInputDefaults(node, fields, expressionInputs, resources);
    for (const issue of missingRequiredInputs(fallback.fields, coverageRules, fallback.defaults, mapper)) {
      issues.push({ ...issue, error: "Required input is missing. Map a value or configure a supported default." });
    }
  }
  if (requiredOnly || !rules.length) return issues;
  const initialPaths = node.type === "start" ? boundaryFields(task, "start", schemas).map(field => `input.${field.key}`) : [];
  const sources = upstreamActivitySources(node, task, tasks, schemas, resources, false, sharedVariables);
  const paths = mappingCompletionPaths(sources, initialPaths);
  // After a Catch, activities that ran before the fault can still be read.
  const earlier = new Set(sources.some(source => source.activity.type === "catch")
    ? (task.activities || []).flatMap((item: any) => [item.id, activityReferenceName(item.name)]) : []);
  const validateSource = (expression: any, type: string) => {
    const error = validateMapping(expression, type, paths);
    return earlier.has(error.match(/^Unknown mapping source: (.+)\.$/)?.[1]) ? "" : error;
  };
  const check = (target: InputTarget, value:any, constant = false) => {
    const expression = constant || value && typeof value === 'object' ? JSON.stringify(value)
      : typeof value === 'string' ? value.replace(/^__mina_constant__:/, '') : value;
    const error = validateSource(expression, types[target.path] || 'any');
    if (error) issues.push({path:target.path,error,target});
  };
  for (const rule of rules) {
    if (rule.enabled === false) continue;
    const target = { path: rule.target, occurrenceId: rule.occurrenceId };
    const operator = rule.operator || rule.$rule;
    if (['for-each','for-each-group'].includes(operator)) {
      for (const [label, expression] of [["Loop source", rule.select || rule.source], ["Grouping key", rule.groupBy], ["Item value", rule.itemExpression], ["Sort key", rule.sortBy],
          ...(rule.loopVariables || []).map((binding:any) => [`Variable ${binding.name}`, binding.expression])]) {
        const error = validateSource(expression, "expression");
        if (error) issues.push({path:target.path, error:`${label}: ${error}`, target});
      }
      if (rule.itemExpression && rules.some(other => other.enabled !== false && !other.pending &&
          other.target.startsWith(rule.target + ".") &&
          (other.duplicateOf ? other.parentOccurrenceId : other.occurrenceId) === rule.occurrenceId &&
          (!other.duplicateOf || !!mappingSource(other)))) {
        issues.push({path:target.path, error:"Clear Item value or remove the child mappings.", target});
      }
      continue;
    }
    if (rule.constant !== undefined) {check(target,rule.constant,true);continue;}
    if (operator === 'choose') {
      let branches = rule.whens;
      if (!branches) {try {branches = JSON.parse(rule.source || '[]');} catch {branches = [];}}
      if (!Array.isArray(branches) || !branches.length) {issues.push({path:rule.target,error:'At least one When condition is required.',target});continue;}
      for (const branch of branches) {
        if (!String(branch.condition || '').trim()) issues.push({path:rule.target,error:'Enter a When condition.',target});
        check(target,branch.source);
      }
    } else {
      if (['if','when-otherwise'].includes(operator) && !String(rule.condition || '').trim()) issues.push({path:rule.target,error:'Enter a condition.',target});
      check(target,rule.select || rule.source);
    }
    if (rule.otherwise !== undefined) check(target,rule.otherwise);
  }
  return issues;
}

export function mappingImpactFields(node: any, task: any, tasks: any[], schemas: any[], resources: any[]) {
  const config = node.config || {};
  if (isMapperActivity(node.type)) return {
    input: [...mapperSchemaFields(config, schemas), ...(config.streamEnabled ? dataTreeRows(activityContract(node).input) : [])], source: mapperSourceSchemaFields(config, schemas), output: mapperOutputFields(config, schemas),
  };
  const contract = resolvedActivityContract(node, task, tasks, schemas, resources);
  return { input: dataTreeRows(runtimeMappableInputs(node, contract)), source: [], output: dataTreeRows(contract.output) };
}

export default function ActivityEditor({
  projectId,
  node,
  builtInName,
  iconAsset,
  task,
  resources,
  tasks,
  properties,
  schemas,
  sharedVariables = noSharedVariableResources,
  manageSharedVariables,
  customFunctions = [],
  updateCustomFunctions,
  handleExceptions,
  navigateTask,
  createConnection,
  inputTargetRequest,
  removedInputTargets,
  tab,
  update,
}: any) {
  const mappingSources = useActivityMappingSources(node, task, tasks, schemas, resources, sharedVariables);
  const contract = useMemo(() => resolvedActivityContract(node, task, tasks, schemas || [], resources || [], sharedVariables),
    [node, task, tasks, schemas, resources, sharedVariables]),
    storedConfig = node.config || {},
    sharedVariableResource = selectedSharedVariable(node, sharedVariables),
    sharedVariableScope = sharedVariableResource?.scope ?? legacySharedVariableScope(storedConfig),
    selectedTargetSchema = isMapperActivity(node.type) && storedConfig.targetSchemaId ? (schemas || []).find((schema: any) => schema.id === storedConfig.targetSchemaId || schema.name === storedConfig.targetSchemaId) : undefined,
    cfg = selectedTargetSchema ? { ...storedConfig, targetSchemaId: selectedTargetSchema.id, targetSchema: {}, targetSchemaText: selectedSchemaText(selectedTargetSchema.content, storedConfig.targetSchemaText) } : storedConfig,
    selectedSapConnection = node.type === "sap" ? resources.find((resource: any) => resource.id === cfg.resourceId) : null,
    selectedSapConfig = selectedSapConnection?.config || {},
    derivedConfiguration = node.type === "sap" && cfg.operation === "idoc_listener" ? {
      ...cfg,
      release: cfg.release || selectedSapConfig.release || selectedSapConfig.selectedIdoc?.release || "",
      programId: cfg.programId || selectedSapConfig.programId || "",
      messagingSource: cfg.messagingSource || "NoMessaging",
      tidManagerId: selectedSapConfig.tidStorePath || "Managed by SAP JCo durable TID store",
      extensionType: cfg.extensionType || selectedSapConfig.selectedIdoc?.extensionType || "",
      invocationProtocol: "tRFC",
    } : cfg,
    upstreamSources = mappingSources.sources,
    groupVariables = mappingSources.variables,
    selectableVariables = cfg.operation === "assign" ? groupVariables.filter(variable => variable.assignable) : groupVariables,
    [mapperOpen, setMapperOpen] = useState(false),
    set = (key: string, value: any, createdResource?: SharedConnection) => {
      if (node.type === "sap" && cfg.operation === "idoc_listener" && key === "messagingSource") {
        update({ config: { ...cfg, messagingSource: value, messagingResourceId: "", messagingDestination: value === "NoMessaging" ? "" : cfg.messagingDestination || "" } });
        return;
      }
      if (node.type === "sap" && key === "resourceId") {
        const connection = createdResource || resources.find((resource: any) => resource.id === value);
        const connectionConfig = connection?.config || {};
        update({ config: {
          ...cfg,
          resourceId: value,
          ...(cfg.operation === "idoc_listener" ? {
            release: connectionConfig.release || connectionConfig.selectedIdoc?.release || "",
            programId: connectionConfig.programId || "",
            messagingSource: cfg.messagingSource || "NoMessaging",
            tidManagerId: connectionConfig.tidStorePath || "Managed by SAP JCo durable TID store",
            extensionType: connectionConfig.selectedIdoc?.extensionType || "",
            invocationProtocol: "tRFC",
          } : {}),
        } });
        return;
      }
      update({ config: { ...cfg, [key]: value } });
    };
  const exceptionTypes = possibleTaskExceptions(task, tasks, schemas || []);
  const nameField = <ActivityNameField key={node.id} node={node} task={task} update={update}/>;
  const configurationFields = node.type === "timer" ? [] : contract.configuration.filter(field =>
    (!(node.type === "call_task" && field.key === "dynamicTaskId")) && (!field.when || field.when(derivedConfiguration)));
  const renderConfigurationFields = (fields: Field[]) => fields.map((field) => field.type === "dataFormat" ? (
            <label key={field.key}>{field.label}
              <select value={cfg.dataFormatId || ""} onChange={event => {
                const mapping = { ...(cfg.inputMappings || {}) };
                for (const [target, expression] of Object.entries(sharedDataFormatMappings(cfg.dataFormatId, schemas || []))) {
                  if (mapping[target] === expression) delete mapping[target];
                }
                const generated = sharedDataFormatMappings(event.target.value, schemas || []);
                if ("delimiter" in mapping) delete generated["formatOptions.delimiter"];
                const next = { ...cfg, dataFormatId: event.target.value, inputMappings: { ...generated, ...mapping } };
                if (event.target.value) {
                  for (const key of "format delimiter separatorRule lineSeparator lineEnding header fields fieldTypes widths fieldOffsets lineLength fillCharacter strictColumns trimValues skipBlankLines blankLinePolicy includeFinalLineSeparator rootElement recordElement fileEncoding".split(" ")) delete next[key];
                }
                update({ config: next });
              }}>
                <option value="">Configure inline</option>
                {(schemas || []).filter((asset: any) => sharedDataFormat(asset.id, [asset])).map((asset: any) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                {cfg.dataFormatId && !sharedDataFormat(cfg.dataFormatId, schemas || []) && <option value={cfg.dataFormatId}>Missing Data Format asset</option>}
              </select>
              <small>{field.help}</small>
            </label>
          ) : field.type === "schema" ? (
            <EndpointSchemaPicker
              key={`${node.id}:${field.key}`}
              label={field.key === "requestSchema" ? "Request" : "Response"}
              schemas={schemas || []}
              value={savedSchemaChoice(cfg[field.key], cfg[`${field.key}Name`], schemas || [])}
              onChange={choice => {
                const validationKey = field.key === "requestSchema" ? "validateRequest" : "validateResponse";
                const next = { ...cfg };
                if (choice.source) {
                  next[field.key] = choice.text;
                  next[`${field.key}Name`] = schemaChoiceName(choice, schemas || []);
                  next[validationKey] ??= true;
                } else {
                  delete next[field.key];
                  delete next[`${field.key}Name`];
                  if (!next.openApiDocument) delete next[validationKey];
                }
                update({ config: next });
              }}
            />
          ) : field.type === "requestParameters" ? (
            <HttpRequestParameters key={node.id} path={String(cfg.path || "")}
              value={Array.isArray(cfg.requestParameters) ? cfg.requestParameters : []}
              onChange={value => set(field.key, value)}/>
          ) : field.type === "mediaTypes" ? (
            <HttpContentTypeCheckboxes key={`${node.id}:${field.key}`} label={field.label}
              response={field.key === "responseContentTypes"}
              value={savedContentTypes(cfg[field.key], cfg[field.key === "requestContentTypes" ? "contentType" : "responseType"])}
              onChange={value => {
                const next = { ...cfg, [field.key]: value };
                delete next[field.key === "requestContentTypes" ? "contentType" : "responseType"];
                update({ config: next });
              }}/>
          ) : field.type === "taskVariable" ? (
            <label key={field.key}><span className="resource-icon-label"><TaskVariableIcon aria-hidden="true"/>{field.label}</span>
              <select value={cfg.variable || ""} onChange={event => {
                const variable = event.target.value;
                const inputMappings = {...cfg.inputMappings};
                const inputMappingTypes = {...cfg.inputMappingTypes};
                delete inputMappings.variable;
                delete inputMappingTypes.variable;
                const next = {...cfg, variable, inputMappings, inputMappingTypes};
                update({config: {...next, inputMappingTypes: activityInputMappingTypes(
                  {...node, config: next}, task, tasks, schemas || [], resources || [],
                )}});
              }}>
                <option value="" disabled>{cfg.inputMappings?.variable ? "Existing name mapping" : "Select a variable"}</option>
                {!!cfg.variable && !selectableVariables.some(variable => variable.name === cfg.variable) &&
                  <option value={cfg.variable}>{cfg.variable} (existing)</option>}
                {selectableVariables.map(variable =>
                  <option key={variable.name} value={variable.name}>{variable.name} · {variable.scope}</option>)}
              </select>
              {!selectableVariables.length && <small>Declare variables in Resources → Task Variables and select this task as the owner.</small>}
            </label>
          ) : field.type === "mediaType" ? (
            <HttpContentTypePicker key={`${node.id}:${field.key}`} label={field.label}
              value={String(cfg[field.key] ?? "")} onChange={value => set(field.key, value)}/>
          ) : (
            <FieldEditor
              key={field.key}
              field={node.type === "catch" && field.key === "errorType" ? { ...field, type: "select", options: ["", ...exceptionTypes.filter(type => type !== "RUNTIME")] } : field}
              value={derivedConfiguration[field.key] ?? (field.type === "methods" ? cfg.method || "POST" :
                (["representationExists", "raiseForStatus"].includes(field.key) || (["validateRequest", "validateResponse"].includes(field.key) && derivedConfiguration.openApiDocument)
                  || (node.type === "json" && cfg.schemaType === "XSD" && ["validateOutput", "validateInput"].includes(field.key))) ? true
                  : field.key === "blankLinePolicy" ? (cfg.skipBlankLines === false ? "Stop" : "Skip") : undefined)}
              set={set}
              resources={resources}
              tasks={tasks}
              properties={properties}
              selectedResourceId={cfg.resourceId}
              navigateTask={navigateTask}
              createConnection={createConnection}
              httpRole={node.type === "http_listener" || (node.type === "rest" && cfg.operation !== "invoke") || (node.type === "soap" && cfg.operation === "service") ? "http_server" : "http_client"}
            />
          ));
  const setupEditors = (
    <>
        {node.type === "jdbc" && !["metadata", "health_check"].includes(cfg.operation) && <JdbcDesigner config={cfg} resource={resources.find((resource: any) => resource.id === cfg.resourceId)} properties={properties} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>}
        {node.type === "timer" && <SchedulerEditor config={cfg} set={set}/>}
        {node.type === "call_task" && <CallTaskRoutingEditor config={cfg} tasks={tasks} properties={properties} set={set}/>}
        {node.type === "catch" && <CatchAIEditor nodeId={`${task?.id}:${node.id}`} exceptionTypes={exceptionTypes} handleExceptions={handleExceptions}/>}
        {isMapperActivity(node.type) && (
          <>
            <TransformSchemaEditor key={node.id} config={cfg} schemas={schemas || []} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>
            <TransformPoliciesEditor config={cfg} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>

          </>
        )}
        {node.type === "script_transform" && <ScriptTransformScriptEditor config={cfg} schemas={schemas || []} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>}
        {(node.type === "start" || node.type === "end") && (
          <TaskBoundarySchemaEditor node={node} task={task} config={cfg} schemas={schemas || []} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>
        )}
    </>
  );
  if (tab === "documentation") return <Suspense fallback={<div className="activity-tab activity-documentation" role="status">Loading documentation...</div>}><ActivityDocumentation node={node} contract={contract} inputFields={runtimeMappableInputs(node, contract)} structure={(title, fields) => <DocumentationStructure title={title} fields={fields}/>} guidance={<ActivityEditorGuidance type={node.type}/>}/></Suspense>;
  if (tab === "configuration")
    return (
      <div className="activity-tab contract-config">
        <div className="contract-heading activity-configuration-heading">
          {/* The heading is the built-in activity; the user's own name is only in Display name. */}
          <span className="activity-display-name"><SettingsTitle title={builtInName} iconAsset={iconAsset}/></span>
        </div>
        <div className="contract-grid">
          {isSharedVariableActivity(node) && <label><span className="resource-icon-label">
            <SharedVariableIcon scope={sharedVariableScope}/>Shared variable resource
          </span>
            <select value={sharedVariableResource ? sharedVariableKey(sharedVariableResource) : ""}
              onChange={event => {
                const selected = (sharedVariables as SharedVariable[]).find(variable => sharedVariableKey(variable) === event.target.value);
                if (!selected) return;
                const next = bindSharedVariableConfig(cfg, selected);
                update({config: {...next, inputMappingTypes: activityInputMappingTypes(
                  {...node, config: next}, task, tasks, schemas || [], resources || [], sharedVariables,
                )}});
              }}>
              <option value="" disabled>Select a shared variable</option>
              {(sharedVariables as SharedVariable[]).map(variable => <option key={sharedVariableKey(variable)} value={sharedVariableKey(variable)}>
                {variable.name} · {variable.scope === "job" ? "Job" : "Application"}
              </option>)}
            </select>
            {sharedVariableResource && <small>Scope is set in the resource.</small>}
            {!sharedVariableResource && cfg.sharedVariableId && <small role="alert">The selected resource is missing.</small>}
            {!sharedVariableResource && !cfg.sharedVariableId && (cfg.name || cfg.inputMappings?.name) &&
              <small>Existing binding · {cfg.inputMappings?.name || cfg.name} · {cfg.inputMappings?.scope || cfg.scope || "application"}</small>}
            {manageSharedVariables && <button type="button" onClick={manageSharedVariables}>Manage shared variables</button>}
          </label>}
          {nameField}
          {renderConfigurationFields(configurationFields)}
        </div>
        {setupEditors}
        {node.type === "basic" && cfg.operation === "cloudevent_encode" && (
          <div className="contract-grid">
            {["source", "type", "subject", "datacontenttype"].map(key => <label key={key}>CloudEvent {key}
              <input value={cfg.eventAttributes?.[key] ?? ""} disabled={!!cfg.inputMappings?.eventAttributes || typeof cfg.eventAttributes === "string"}
                onChange={event => {
                  const attributes = {...cfg.eventAttributes};
                  if (event.target.value) attributes[key] = event.target.value;
                  else delete attributes[key];
                  set("eventAttributes", attributes);
                }}/>
            </label>)}
            {(cfg.inputMappings?.eventAttributes || typeof cfg.eventAttributes === "string") && <small>Event attributes are supplied by a mapping.</small>}
          </div>
        )}
        {node.type === "basic" && cfg.operation === "validate_document" && (
          <div className="contract-grid">
            <label>Project schema
              <select value={cfg.schemaId || ""} onChange={event => set("schemaId", event.target.value)}>
                <option value="">Inline schema text or no schema</option>
                {(schemas || []).map((asset: any) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
                {cfg.schemaId && !(schemas || []).some((asset: any) => asset.id === cfg.schemaId) && <option value={cfg.schemaId}>Missing schema asset</option>}
              </select>
              <small>A selected JSON Schema, JSON sample or XSD asset replaces the inline schema text.</small>
            </label>
          </div>
        )}
        {node.type === "rethrow" && <p>Rethrows the current exception from its handler. No additional settings are required.</p>}
        {node.type === "basic" && ["edi_ack_read", "cloudevent_decode"].includes(cfg.operation) &&
          <p>Map the document in Input. The parser reads the format from the document.</p>}
        {node.type === "avro" && <AvroSchemaEditor config={cfg} schemas={schemas || []} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>}
        {isParseRender(node) && <DataContractSchemaEditor key={node.id} node={node} config={cfg} schemas={schemas || []} direction={cfg.operation === "parse" ? "output" : "input"} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>}

      </div>
    );
  if (tab === "input")
    return isMapperActivity(node.type) ? (
      <TransformInputEditor key={`${task?.id}:${node.id}`} taskInput={taskInputCallers(task, tasks)} before={<>{cfg.streamEnabled && <details className="mapper-xpath-builder">
        <summary>Map streaming file paths</summary><InputEditor key={`stream:${task?.id}:${node.id}`} node={node} fields={contract.input}
          mappings={cfg.inputMappings || {}} set={(inputMappings: any) => update({config: {...cfg, inputMappings}})}
          properties={properties} sources={upstreamSources} runtimeVariables={groupVariables} customFunctions={customFunctions}
          inputTargetRequest={inputTargetRequest} removedInputTargets={removedInputTargets}/>
      </details>}</>} actions={<>
        <button type="button" className="edit-input-mapping ai-mapper-launcher" aria-label="Open AI-assisted DataCompose" onClick={() => setMapperOpen(true)}>
              <WandSparkles /> AI Mapping
            </button>
        {mapperOpen && (
          <MapperStudio
            caseScope={JSON.stringify([projectId,task?.id,node.id])}
            config={cfg}
            sources={upstreamSources}
            customFunctions={customFunctions}
            schemas={schemas || []}
            onClose={() => setMapperOpen(false)}
            onSave={(next: any) => {
              update({ config: { ...cfg, ...next } });
              setMapperOpen(false);
            }}
          />
        )}</>} config={cfg} schemas={schemas || []} setSourceCoercions={(value:any) => set("sourceCoercions", value)} properties={properties} sources={upstreamSources} runtimeVariables={groupVariables} customFunctions={customFunctions} updateCustomFunctions={updateCustomFunctions} setMappings={(value: any) => set("mappings", value)} saveInputDraft={(mappings: any[], sourceCoercions: any) => update({config: {...cfg, mappings, sourceCoercions}})} inputTargetRequest={inputTargetRequest} removedInputTargets={removedInputTargets}/>
    ) : (
      <InputEditor
        key={`${task?.id}:${node.id}`}
        node={node}
        resourceIcon={variableActivityIcon(node, task, sharedVariables)}
        inputTargetRequest={inputTargetRequest}
        removedInputTargets={removedInputTargets}
        fields={node.type === "http" || (node.type === "rest" && cfg.operation === "invoke") ? contract.input : runtimeMappableInputs(node, contract)}
        mappings={node.type === "http" || (node.type === "rest" && cfg.operation === "invoke") ? httpInputMappings(cfg, contract.configuration) : isParseRender(node) ? formatInputMappings(cfg, contract).values : cfg.inputMappings || {}}
        set={(v: any) => {
          const config = {...cfg,inputMappings:v,inputMappingTypes:activityInputMappingTypes({...node,config:{...cfg,inputMappings:v}},task,tasks,schemas || [],resources || [],sharedVariables)};
          if (isParseRender(node)) for (const [key] of formatInputMappings(cfg, contract).legacy) delete config[key];
          if (node.type === "http" || (node.type === "rest" && cfg.operation === "invoke")) {
            for (const key of ["host","port","scheme","url","method","body","bodyType","query","pathParameters","headers","accept","contentType","timeout","socketTimeoutMs","activityTimeoutSeconds","followRedirects","requestEntityProcessing","sendBodyMode","successStatusCodes","raiseForStatus"]) if (!contract.configuration.some(field => field.key === key)) delete config[key];
            config.requestModel="tree";config.responseMode="envelope";
          }
          update({config});
        }}
        properties={properties}
        sources={upstreamSources}
        initialInputFields={node.type === "start" ? boundaryFields(task, "start", schemas || []) : undefined}
        taskInput={taskInputCallers(task, tasks)}
        runtimeVariables={groupVariables}
        customFunctions={customFunctions}
        updateCustomFunctions={updateCustomFunctions}
      />
    );
  if (tab === "map_test" && isMapperActivity(node.type))
    return <Suspense fallback={<div className="activity-tab transform-map-test" role="status">Loading Map &amp; Test...</div>}><TransformMapTestEditor key={JSON.stringify([projectId, task?.id, node.id])} task={task} config={cfg} schemas={schemas || []} sources={upstreamSources} customFunctions={customFunctions} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/></Suspense>;
  if (tab === "map_test" && node.type === "script_transform")
    return <ScriptTransformTestEditor config={cfg} schemas={schemas || []} setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/>;
  if (tab === "output")
    return isMapperActivity(node.type) && !cfg.streamEnabled ? <TransformOutputEditor config={cfg} schemas={schemas}/> : <OutputEditor fields={contract.output} config={cfg} set={set} before={(["xml", "json", "flat"].includes(node.type) && cfg.operation === "parse") ? <DataContractSchemaEditor key={node.id} node={node} config={cfg} schemas={schemas || []} direction="output" setConfig={(next: any) => update({ config: { ...cfg, ...next } })}/> : null}/>;
  if (tab === "advanced")
    return (
      <AdvancedEditor
        node={node}
        value={cfg.advanced || {}}
        properties={properties}
        set={(v: any) => set("advanced", v)}
      />
    );
  return (
    <ErrorEditor
      errors={supportsActivityCircuit(node.type, cfg.operation) ? [...contract.errors, ...activityCircuitErrors] : contract.errors}
      policy={cfg.errorPolicy || {}}
      set={(v: any) => set("errorPolicy", v)}
    />
  );
}

function InlineMapperFields({ text, save }: { text: string; save: (text: string) => void }) {
  const [path, setPath] = useState("");
  const [type, setType] = useState("string");
  const [required, setRequired] = useState(false);
  const [repeating, setRepeating] = useState(false);
  const [nilPolicy, setNilPolicy] = useState("keep");
  const [message, setMessage] = useState("");
  const xsd = text.trimStart().startsWith("<");
  const update = (remove: boolean) => {
    try {
      const fields = path.trim().split('.');
      if (fields.some(name => !/^[A-Za-z_][\w-]*$/.test(name) || ['__proto__','constructor','prototype'].includes(name))) throw new Error("Enter a field path such as order.items.price");
      if (xsd) {
        save(editMapperXsd(text, fields, type, required, repeating, remove, nilPolicy === "keep" ? undefined : nilPolicy === "allow"));
        setMessage(remove ? "Element removed" : "Element saved");
        return;
      }
      const schema = JSON.parse(text);
      if (!schema || Array.isArray(schema) || typeof schema !== 'object' || schema.$ref || schema.type && schema.type !== 'object' || !schema.properties && Object.keys(schema).length && schema.type !== 'object') {
        throw new Error("Use an inline JSON Schema object to edit fields here");
      }
      let parent = schema;
      const name = fields.pop()!;
      for (const part of fields) {
        const child = parent.properties?.[part];
        if (!child) throw new Error(`Create the parent field ${part} first`);
        parent = child.type === 'array' ? child.items : child;
        if (parent?.type !== 'object' || parent.$ref) throw new Error(`${part} must be an inline object or repeating object`);
      }
      parent.properties ??= {};
      if (remove) delete parent.properties[name];
      else {
        const previous = parent.properties[name];
        const previousItem = previous?.type === 'array' ? previous.items : previous;
        const item = previousItem?.type === type ? previousItem : {type, ...(type === 'object' ? {properties:{}} : {})};
        parent.properties[name] = repeating ? {...(previous?.type === 'array' ? previous : {}), type:'array', items:item} : item;
      }
      const names = Array.isArray(parent.required) ? parent.required.filter((entry: string) => entry !== name) : [];
      if (!remove && required) names.push(name);
      if (names.length) parent.required = names;
      else delete parent.required;
      save(JSON.stringify({...schema, type:'object'}, null, 2));
      setMessage(remove ? "Field removed" : "Field saved");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    }
  };
  return <details><summary>{xsd ? "Edit inline XSD elements" : "Edit inline JSON Schema fields"}</summary><div className="transform-policy-grid">
    <label>Field path<input value={path} onChange={event => setPath(event.target.value)} placeholder="order.items.price"/></label>
    <label>Field type<select value={type} onChange={event => setType(event.target.value)}>{['string','integer','number','boolean','object','null'].map(kind => <option key={kind}>{kind}</option>)}</select></label>
    <label><input type="checkbox" checked={required} onChange={event => setRequired(event.target.checked)}/> Required</label>
    <label><input type="checkbox" checked={repeating} onChange={event => setRepeating(event.target.checked)}/> Repeating</label>
    {xsd && <label>Nillable element<select value={nilPolicy} onChange={event => setNilPolicy(event.target.value)}>
      <option value="keep">Keep existing setting</option><option value="allow">Allow xsi:nil</option><option value="disallow">Disallow xsi:nil</option>
    </select></label>}
    <button type="button" onClick={() => update(false)}>Add or update field</button><button type="button" onClick={() => update(true)}>Remove field</button>
    <span role="status">{message}</span>
  </div></details>;
}

function TransformSchemaEditor({ config, schemas, setConfig }: any) {
  const [schemaStatus, setSchemaStatus] = useState({busy: false, error: ""});
  const choose = (id: string, control?: HTMLSelectElement) => {
    if (id === "inline") {
      setConfig({ targetSchemaId: "", targetSchemaText: config.targetSchemaText || "{\n  \"type\": \"object\",\n  \"properties\": {}\n}" });
      return;
    }
    const schema = schemas.find((item: any) => item.id === id);
    if (schema) {
      const apply = (content: string) => setConfig({ targetSchemaId: schema.id, targetSchema: {}, targetSchemaText: selectXsdStructure(content) });
      const contract = projectSchemaContract(schema);
      if (typeof contract === "string") { setSchemaStatus({busy: false, error: ""}); apply(contract); }
      else {
        setSchemaStatus({busy: true, error: ""});
        void contract.then(content => { if (control?.isConnected === false) return; apply(content); setSchemaStatus({busy: false, error: ""}); },
          error => setSchemaStatus({busy: false, error: error.message}));
      }
    }
  };
  const id = config.targetSchemaId || "inline", text = id === "inline" ? config.targetSchemaText || JSON.stringify(config.targetSchema || {}, null, 2) : "";
  return <div className="transform-schema-editor"><div className="transform-schema-heading"><Braces/><span><b>TARGET TRANSFORMATION CONTRACT</b></span></div><div className="transform-schema-columns single"><section><header><span><b>Target schema</b></span><select aria-label="Target schema" disabled={schemaStatus.busy} value={id} onChange={(event) => choose(event.target.value, event.currentTarget)}><option value="inline">Inline schema…</option>{schemas.filter((schema: any) => !isAvroSchemaAsset(schema)).map((schema: any) => <option key={schema.id} value={schema.id}>{schema.name}</option>)}</select></header>{schemaStatus.error && <p role="alert">{schemaStatus.error}</p>}<XsdStructurePicker label="Target structure" text={schemas.find((schema:any)=>schema.id===config.targetSchemaId)?.content ? selectedSchemaText(schemas.find((schema:any)=>schema.id===config.targetSchemaId).content,config.targetSchemaText) : text} onChange={targetSchemaText=>setConfig({targetSchemaText})}/>{id === "inline" && <><InlineMapperFields text={text} save={targetSchemaText => setConfig({targetSchemaId:"", targetSchemaText})}/><details><summary>Edit inline schema</summary><textarea aria-label="Target inline schema" value={text} onChange={(event) => setConfig({ targetSchemaId: "", targetSchemaText: event.target.value })} placeholder="Paste target JSON Schema or XSD here…" spellCheck={false}/></details><SchemaHierarchyPreview text={text}/></>}</section></div></div>;
}

export function AIMappingAssistance({ config, setConfig, scopeOptions }: any) {
  const change = (key: string, value: any) => setConfig({ [key]: value });
  return <div className="ai-policy-panel">
    <header><Sparkles/><span><b>AI MAPPING ASSISTANCE</b></span></header>
    <div>
      <label>Minimum confidence<input type="range" min="40" max="100" value={config.threshold ?? 70} onChange={event => change("threshold", Number(event.target.value))}/><b aria-hidden="true">{config.threshold ?? 70}%</b></label>
      <label>Matching strategy<select value={config.aiStrategy || "balanced"} onChange={event => setConfig({ aiStrategy: event.target.value, threshold: event.target.value === "exact" ? 90 : 70 })}>
        <option value="balanced">Similar names, types, and hierarchy</option><option value="exact">Exact names</option>
        <option value="strict">Strict schema and type match</option><option value="semantic">Semantic business-name match</option>
      </select></label>
      {scopeOptions && (["source", "target"] as const).map(side => {
        const label = side === "source" ? "Source" : "Target", paths: string[] = scopeOptions[side];
        const scope = paths.includes(config[side + "MatchScope"]) ? config[side + "MatchScope"] : "";
        return <React.Fragment key={side}>
          <label>{label} branch<select value={scope} onChange={event => change(side + "MatchScope", event.target.value)}>
            <option value="">Entire schema</option>{paths.map(path => <option key={path}>{path}</option>)}
          </select></label>
          <label>{label} matching level<select disabled={!scope} value={config[side + "MatchLevel"] ?? 4} onChange={event => change(side + "MatchLevel", Number(event.target.value))}>
            {Array.from({length:10}, (_, index) => <option key={index}>{index + 1}</option>)}
          </select></label>
        </React.Fragment>;
      })}
      <label className="policy-switch"><input type="checkbox" checked={config.requireAiReview !== false} onChange={event => change("requireAiReview", event.target.checked)}/><span><b>Require approval</b></span></label>
      <label className="policy-switch"><input type="checkbox" checked={config.autoMapRepeating !== false} onChange={event => change("autoMapRepeating", event.target.checked)}/><span><b>Infer repeating structures</b></span></label>
    </div>
  </div>;
}

function activityNameError(draft: string, node: any, task: any) {
  if (!draft.trim()) return "Enter an activity name.";
  const candidate = activityReferenceName(draft).toLowerCase();
  const conflict = (task?.activities || []).some((item:any) => item.id !== node.id &&
    [activityReferenceName(item.name),item.id].some(name => name.toLowerCase() === candidate));
  if (conflict) return "An activity with this name already exists in this task.";
  const name = activityReferenceName(draft);
  return name !== node.name && reservedReferenceNames.has(name) ? `“${name}” already has a meaning in mappings. Choose another name.` : "";
}

function ActivityNameField({node,task,update}: any) {
  const [draft,setDraft] = useState(node.name);
  useEffect(() => setDraft(node.name), [node.name]);
  const candidate = activityReferenceName(draft);
  const error = activityNameError(draft, node, task);
  const commit = () => {
    if (error) return;
    setDraft(candidate);
    if (candidate !== node.name) void Promise.resolve(update({name:candidate})).then(done => { if (done === false) setDraft(node.name); });
  };
  return <label>Display name<b>*</b><input value={draft} title={node.name} aria-invalid={!!error}
    onChange={event => setDraft(event.target.value)} onBlur={commit}
    onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); if (event.key === "Escape") setDraft(node.name); }}/>
    {error && <small className="endpoint-setup-error" role="alert">{error}</small>}</label>;
}

function TaskBoundarySchemaEditor({ node, task, config, schemas, setConfig }: any) {
  const choose = (id: string) => {
    if (!id) { setConfig({ interfaceSchemaId: "", interfaceSchemaText: "" }); return; }
    if (id === "inline") {
      setConfig({ interfaceSchemaId: "", interfaceSchemaText: config.interfaceSchemaText || "{\n  \"type\": \"object\",\n  \"properties\": {}\n}" });
      return;
    }
    const schema = schemas.find((item: any) => item.id === id);
    if (schema) setConfig({ interfaceSchemaId: schema.id, interfaceSchemaText: selectXsdStructure(schema.content) });
  };
  const selected = config.interfaceSchemaId || (config.interfaceSchemaText ? "inline" : ""), start = node.type === "start";
  const taskSchema = start ? task?.input_schema : task?.output_schema;
  const hasTaskSchema = taskSchema && Object.keys(taskSchema).length > 0;
  const payloadSchema = config.outputSchemaId
    ? schemas.find((schema: any) => schema.id === config.outputSchemaId) : undefined;
  return <div className="transform-schema-editor task-interface-editor"><div className="transform-schema-heading"><Braces/><span><b>{start ? "TASK INPUT INTERFACE" : "TASK RETURN INTERFACE"}</b></span></div><div className="transform-schema-columns single"><section><header><span><b>{start ? "Input schema" : "Output schema"}</b></span><select aria-label={start ? "Task input schema" : "Task output schema"} value={selected} onChange={(event) => choose(event.target.value)}><option value="">{payloadSchema ? `${payloadSchema.name} (task contract)` : hasTaskSchema ? "Task contract" : "Generic object"}</option><option value="inline">Inline schema…</option>{schemas.filter((schema: any) => !isAvroSchemaAsset(schema)).map((schema: any) => <option key={schema.id} value={schema.id}>{schema.name}</option>)}</select></header><XsdStructurePicker label={start ? "Task input structure" : "Task output structure"} text={schemas.find((schema:any)=>schema.id===selected)?.content ? selectedSchemaText(schemas.find((schema:any)=>schema.id===selected).content,config.interfaceSchemaText) : config.interfaceSchemaText || ""} onChange={interfaceSchemaText=>setConfig({interfaceSchemaText})}/>{selected === "inline" && <><details><summary>Edit inline schema</summary><textarea aria-label={start ? "Task input inline schema" : "Task output inline schema"} value={config.interfaceSchemaText || ""} onChange={(event) => setConfig({ interfaceSchemaId: "", interfaceSchemaText: event.target.value })} placeholder="Paste JSON Schema or XSD here…" spellCheck={false}/></details><SchemaHierarchyPreview text={config.interfaceSchemaText || ""} schemaDocuments={schemas}/></>}
    {payloadSchema && <details><summary>Payload schema · {payloadSchema.source_path || payloadSchema.name}</summary><SchemaHierarchyPreview text={config.outputSchema ? JSON.stringify(config.outputSchema) : payloadSchema.content}/></details>}
    {!selected && hasTaskSchema && <details><summary>View task schema structure</summary><SchemaHierarchyPreview text={JSON.stringify(taskSchema)}/></details>}
  </section></div></div>;
}

function AvroSchemaEditor({ config, schemas, setConfig }: any) {
  const assets = schemas.filter(isAvroSchemaAsset);
  const selector = (key: string, label: string) => <label>{label}<select value={config[key] || ""} onChange={event => setConfig({[key]: event.target.value})}>
    <option value="">{key === "avroReaderSchemaId" ? "Use the writer structure" : "Map a schema or use the container header"}</option>
    {assets.map((asset: any) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
    {config[key] && !assets.some((asset: any) => asset.id === config[key]) && <option value={config[key]}>Missing Avro schema</option>}
  </select></label>;
  return <section className="contract-grid" aria-label="Avro project schemas">
    <label>Default Avro mode<select value={config.avroMode || "container"} onChange={event => setConfig({avroMode: event.target.value})}>
      <option value="container">Container file</option><option value="datum">Binary datum</option><option value="single-object">Single-object encoding</option>
    </select></label>
    {selector("avroSchemaId", "Project writer schema")}
    {config.operation === "parse" && selector("avroReaderSchemaId", "Project reader schema")}
  </section>;
}

function DataContractSchemaEditor({ node, config, schemas, direction, setConfig }: any) {
  const [schemaStatus, setSchemaStatus] = useState({busy: false, error: ""});
  const projectSchema = activitySchemaAsset(node, schemas);
  const selected = config.schemaId ? projectSchema?.id || config.schemaId : config.schemaText ? "inline" : "";
  const text = activitySchemaText(node,schemas);
  const format = node.type === "flat" ? "data record" : node.type.toUpperCase();
  const choose = (id: string, control?: HTMLSelectElement) => {
    if (!id) { setConfig({ schemaId: "", schemaText: "" }); return; }
    if (id === "inline") {
      setConfig({ schemaId: "", schemaText: config.schemaText || "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<xs:schema xmlns:xs=\"http://www.w3.org/2001/XMLSchema\">\n  <xs:element name=\"root\" type=\"xs:string\"/>\n</xs:schema>" });
      return;
    }
    const asset=schemas.find((schema:any)=>schema.id===id);
    if (!asset) return;
    const flag = direction === "output" ? "validateOutput" : "validateInput";
    const apply = (content: string) => setConfig({ schemaId: id, schemaText: selectXsdStructure(content),
      ...(node.type === "json" ? { schemaType: isXsdSchema(content) ? "XSD" : "Native JSON", [flag]: config[flag] ?? true } : {}) });
    const contract = projectSchemaContract(asset, node.type !== "json");
    if (typeof contract === "string") { setSchemaStatus({busy: false, error: ""}); apply(contract); }
    else {
      setSchemaStatus({busy: true, error: ""});
      void contract.then(content => { if (control?.isConnected === false) return; apply(content); setSchemaStatus({busy: false, error: ""}); },
        error => setSchemaStatus({busy: false, error: error.message}));
    }
  };
  return <div className="transform-schema-editor data-contract-editor"><div className="transform-schema-heading"><Braces/><span><b>{direction === "input" ? "INPUT EDITOR" : "OUTPUT EDITOR"} · {format} CONTRACT</b></span></div><div className="transform-schema-columns single"><section><header><span><b>Structure schema</b></span><select aria-label={`${direction} structure schema`} disabled={schemaStatus.busy} value={selected} onChange={(event) => choose(event.target.value, event.currentTarget)}><option value="">{!selected && projectSchema ? `From shared Data Format: ${projectSchema.name}` : "Select schema…"}</option><option value="inline">Inline schema…</option>{schemas.filter((schema:any) => !isAvroSchemaAsset(schema) && !sharedDataFormat(schema.id, [schema])).map((schema: any) => <option key={schema.id} value={schema.id}>{schema.name}</option>)}</select></header>{schemaStatus.error && <p role="alert">{schemaStatus.error}</p>}<XsdStructurePicker label={`${direction} structure`} text={text} onChange={schemaText=>setConfig({schemaText})}/>{selected === "inline" && <details><summary>Edit inline schema</summary><textarea aria-label={`Inline ${direction} schema`} value={config.schemaText || ""} onChange={(event) => setConfig({ schemaId: "", schemaText: event.target.value })} placeholder="Paste an inline XSD or JSON Schema here…" spellCheck={false}/></details>}<SchemaHierarchyPreview text={text} schemaPath={projectSchema?.source_path || projectSchema?.name} schemaDocuments={schemas}/></section></div></div>;
}

function SchemaHierarchyPreview({ text, schemaPath, schemaDocuments }: { text: string; schemaPath?: string; schemaDocuments?: any[] }) {
  const fields = useMemo(() => transformSchemaFields({ targetSchemaText: text, schemaPath, schemaDocuments }), [text,schemaPath,schemaDocuments]);
  const branches = useMemo(() => new Set(fields.filter(field => field.depth > 0).map(field => field.path.slice(0,field.path.lastIndexOf(".")))), [fields]);
  const tree = useTreeCollapse();
  return <div className="schema-hierarchy-preview"><header><Braces/><span><b>Tree preview</b><small>{fields.length} schema elements</small></span></header>{fields.map((field) => { if (!tree.visible(field.path)) return null; const group = branches.has(field.path); return <div className={group ? "tree-branch-row" : ""} key={field.path} style={{ "--schema-depth": field.depth } as React.CSSProperties}>{group ? <TreeToggle path={field.path} label={field.name} collapsed={tree.collapsed.has(field.path)} toggle={tree.toggle}/> : <i className="tree-elbow"/>}<span><b>{field.name}</b><small>{field.type}</small></span></div>; })}{!fields.length && <p>No schema elements are available yet.</p>}</div>;
}

function JdbcDesigner({ config, resource, properties, setConfig }: any) {
  const [metadata, setMetadata] = useState<any>(null), [preview, setPreview] = useState<any>(null), [status, setStatus] = useState(""), [busy, setBusy] = useState(false);
  const propertyValues = Object.fromEntries((properties || []).map((item: any) => [item.key, item.value]));
  const runtimeResource = resource ? { ...resource, config: Object.fromEntries(Object.entries(resource.config || {}).map(([key, value]) => { const match = typeof value === "string" ? value.match(/^\$\{properties\.([^}]+)\}$/) : null; return [key, match ? propertyValues[match[1]] : value]; })) } : null;
  const parameterTypes = ["string", "integer", "number", "decimal", "boolean", "date", "time", "timestamp", "binary", "json",
    ...(["postgresql", "postgres"].includes(String(runtimeResource?.config?.driver).toLowerCase()) ? ["jsonb"] : [])];
  const samples: Record<string, string> = {
    query: "SELECT id, customer_name, status\nFROM orders\nWHERE status = :status AND created_at >= :fromDate",
    insert: "INSERT INTO orders (id, customer_name, status)\nVALUES (:orderId, :customerName, :status)",
    update: "UPDATE orders\nSET status = :status\nWHERE id = :orderId",
    delete: "DELETE FROM orders\nWHERE id = :orderId",
    dynamic: "SELECT * FROM orders WHERE customer_id = :customerId",
  };
  const configuredParameters = Array.isArray(config.preparedParameters) ? config.preparedParameters : [];
  const sqlTokens = /--[^\r\n]*|\/\*[\s\S]*?\*\/|\$(?<tag>[A-Za-z_][A-Za-z0-9_]*|)\$[\s\S]*?\$\k<tag>\$|\bq'\[[\s\S]*?\]'|\bq'\{[\s\S]*?\}'|\bq'\([\s\S]*?\)'|\bq'<[\s\S]*?>'|\bq'(?<delimiter>[^\s'])[\s\S]*?\k<delimiter>'|'(?:''|\\[\s\S]|[^'])*'|"(?:""|[^"])*"|`(?:``|[^`])*`|(?<!:):(?<name>[A-Za-z_][A-Za-z0-9_]*)|(?<position>(?<!\?)\?(?![|&?]))/gi;
  const updateSql = (sql: string) => {
    const tokens = [...sql.matchAll(sqlTokens)];
    const named = tokens.flatMap(token => token.groups?.name ? [token.groups.name] : []);
    const count = tokens.filter(token => token.groups?.position).length;
    const names = [...new Set(named.length ? named : Array.from({ length: count }, (_, index) => `Parameter${index + 1}`))];
    const existing = Object.fromEntries(configuredParameters.map((item: any) => [item.name, item.type]));
    setConfig({ sql, preparedParameterNames: names, preparedParameters: names.map((name) => ({ name, type: existing[name] || "string" })) });
  };
  const addCallParameter = () => {const names=new Set(configuredParameters.map((item:any)=>item.name));let index=1;while(names.has('Parameter'+index))index++;const entries=[...configuredParameters,{name:'Parameter'+index,type:'string',direction:'IN'}];setConfig({preparedParameters:entries,preparedParameterNames:entries.map(item=>item.name)});};
  const updateCallParameter = (index:number,patch:any) => {const entries=configuredParameters.map((item:any,current:number)=>current===index?{...item,...patch}:item);setConfig({preparedParameters:entries,preparedParameterNames:entries.map((item:any)=>item.name)});};
  const procedureParameterError = config.operation === 'call' && configuredParameters.some((item:any,index:number)=>!/^[A-Za-z_][\w-]*$/.test(String(item.name||'')) || configuredParameters.findIndex((other:any)=>other.name===item.name)!==index) ? 'Procedure parameter names must be unique identifiers.' : '';
  const setParameterType = (name: string, type: string) => setConfig({ preparedParameters: configuredParameters.map((item: any) => item.name === name ? { ...item, type } : item) });
  const request = async (path: string, body: any) => {
    if (!runtimeResource) { setStatus("Select a JDBC shared connection first."); return null; }
    setBusy(true); setStatus("");
    try { const response = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }); const output = await response.json(); if (!response.ok) throw new Error(output.detail || "JDBC operation failed"); return output; }
    catch (error: any) { setStatus(error?.message || "JDBC operation failed"); return null; }
    finally { setBusy(false); }
  };
  const fetchMetadata = async () => { const output = await request("/api/jdbc/metadata", { resource: runtimeResource }); if (output) { setMetadata(output); setStatus(`${output.tables?.length || 0} tables and views fetched.`); } };
  const tableSelect = (table: {schema?: string; name: string}) => {
    const quote = ["mysql", "mariadb"].includes(String(runtimeResource?.config?.driver).toLowerCase()) ? "`" : '"';
    const identifier = (value: string) => quote + value.split(quote).join(quote + quote) + quote;
    return "SELECT * FROM " + (table.schema ? identifier(table.schema) + "." : "") + identifier(table.name);
  };
  const run = async () => { const output = await request("/api/jdbc/test-query", { resource: runtimeResource, operation: config.operation, config: { ...config, parameters: Object.fromEntries((config.preparedParameterNames || []).map((name: string) => [name, null])) } }); if (output) { setPreview(output); const columns = output.columns || Object.keys(output.rows?.[0] || {}).map((name) => ({ name, dataType: typeof output.rows[0][name] })); setConfig({ outputColumns: columns }); setStatus(`${output.rowCount ?? output.noOfUpdates ?? 0} rows returned/affected. Output schema refreshed.`); } };
  return <section className="jdbc-designer"><header><span><Database/><b>JDBC SQL DESIGNER</b></span><span>{config.operation === "call" && <button type="button" onClick={addCallParameter}>Add procedure parameter</button>}<button type="button" onClick={fetchMetadata} disabled={busy || !resource}><RefreshCw/> Fetch metadata</button><button type="button" onClick={run} disabled={busy || !resource || !!procedureParameterError || (!String(config.sql || "").trim() && config.operation !== "call")}><FlaskConical/> Run &amp; fetch</button></span></header>{config.operation !== "call" && <><div className="jdbc-editor-toolbar"><span><b>SQL statement</b></span><button type="button" onClick={() => updateSql(samples[config.operation] || samples.query)}>Insert sample {config.operation || "query"}</button></div><div className="jdbc-code-editor"><span aria-hidden="true">SQL</span><textarea aria-label="JDBC SQL statement" value={config.sql || ""} onChange={(event) => updateSql(event.target.value)} placeholder={samples[config.operation] || samples.query} spellCheck={false}/></div></>} {!!configuredParameters.length && <div className="jdbc-parameters"><header><b>Derived input parameters</b></header>{configuredParameters.map((parameter: any, index: number) => <label key={`${parameter.name}-${index}`}><code>{index + 1}</code><span>{config.operation === "call" ? <input aria-label={`Name for procedure parameter ${index+1}`} value={parameter.name} onChange={event=>updateCallParameter(index,{name:event.target.value.replace(/\s+/g,"-")})}/> : <b>:{parameter.name}</b>}<small>parameters.{parameter.name}</small></span>{config.operation === "call" && <select aria-label={`Direction for ${parameter.name}`} value={parameter.direction||"IN"} onChange={event=>updateCallParameter(index,{direction:event.target.value})}><option>IN</option><option>OUT</option><option>INOUT</option></select>}<select aria-label={`Datatype for ${parameter.name}`} value={parameter.type || "string"} onChange={(event) => setParameterType(parameter.name, event.target.value)}>{parameterTypes.map((type) => <option key={type}>{type}</option>)}</select>{config.operation === "call" && <button type="button" className="jdbc-remove-parameter" aria-label={`Remove parameter ${parameter.name}`} onClick={()=>{const entries=configuredParameters.filter((_:any,current:number)=>current!==index);setConfig({preparedParameters:entries,preparedParameterNames:entries.map((item:any)=>item.name)});}}>Remove parameter</button>}</label>)}</div>} {metadata && <div className="jdbc-schema-browser">{metadata.tables?.map((table: any) => <button type="button" key={`${table.schema}.${table.name}`} onClick={["query", "dynamic"].includes(config.operation) ? () => updateSql(tableSelect(table)) : undefined}><span><b>{table.name}</b><small>{table.schema} · {table.type}</small></span><code>{table.columns?.length || 0} columns</code></button>)}</div>} {preview && <pre>{JSON.stringify(preview, null, 2)}</pre>} {procedureParameterError && <p role="alert" className="mapping-validation-error">{procedureParameterError}</p>} {status && <p>{status}</p>}</section>;
}

function FieldEditor({ field, value, set, resources, tasks, properties = [], selectedResourceId, navigateTask, createConnection, httpRole }: any) {
  const change = (v: any) => set(field.key, v);
  const taskReference = field.type === "task" && value ? resolveWorkspaceSubtask<any>(tasks, String(value)) : undefined;
  const openTask = taskReference && !taskReference.library_origin && navigateTask ? () => navigateTask(taskReference.id) : undefined;
  const propertyPanel = useRef<HTMLDetailsElement>(null);
  const [propertySearch, setPropertySearch] = useState("");
  const mappedKey = typeof value === "string" ? value.match(/^\$\{properties\.([^}]+)\}$/)?.[1] : "";
  const mappedProperty = mappedKey ? properties.find((property: any) => property.key === mappedKey) : null;
  const propertyText = (property: any) => field.secret || property.data_type === "password" ? (String(property.value ?? "") ? "••••••" : "empty") : String(property.value ?? "") || "empty";
  const compatibleProperties = properties.filter((property: any) => {
    if (field.secret) return ["password", "string"].includes(property.data_type);
    if (field.type === "number") return ["integer", "long", "number"].includes(property.data_type);
    return ["string", "dateTime", "integer", "long", "number"].includes(property.data_type);
  }).filter((property: any) => !propertySearch || property.key.toLowerCase().includes(propertySearch.toLowerCase()));
  return (
    <label
      className={field.type === "textarea" ? "wide" : ""}
    >
      {field.label}
      {field.required && <b>*</b>}
      {field.type === "textarea" ? (
        <textarea
          value={typeof value === "object" && value !== null ? JSON.stringify(value, null, 2) : value || ""}
          readOnly={field.readOnly}
          onChange={(e) => change(e.target.value)}
        />
      ) : field.type === "boolean" ? (
        <span className="switch-row">
          <input
            type="checkbox"
            checked={booleanFieldValue(field.key, value)}
            onChange={(e) => change(e.target.checked)}
          />
          {booleanFieldValue(field.key, value) ? "Enabled" : "Disabled"}
        </span>
      ) : field.type === "methods" ? (
        <span className="http-method-picker" role="group" aria-label={field.label}>
          {HTTP_METHODS.map((method) => {
            const selected = String(value || "")
              .split(",")
              .map((item) => item.trim().toUpperCase())
              .includes(method);
            return (
              <button
                type="button"
                key={method}
                className={selected ? "selected" : ""}
                aria-pressed={selected}
                onClick={() => {
                  const current = String(value || "")
                    .split(",")
                    .map((item) => item.trim().toUpperCase())
                    .filter((item) => HTTP_METHODS.includes(item));
                  const next = selected
                    ? current.filter((item) => item !== method)
                    : HTTP_METHODS.filter((item) => [...current, method].includes(item));
                  change(next.join(","));
                }}
              >
                {method}
              </button>
            );
          })}
          <small>{String(value || "").split(",").filter(Boolean).length} methods enabled</small>
          {String(value||'').split(',').some(method=>method.trim() && !HTTP_METHODS.includes(method.trim().toUpperCase())) && <span role="alert" className="mapping-validation-error">Unsupported methods: {String(value).split(',').filter(method=>method.trim() && !HTTP_METHODS.includes(method.trim().toUpperCase())).join(', ')}. <button type="button" onClick={()=>change(String(value).split(',').map(method=>method.trim().toUpperCase()).filter(method=>HTTP_METHODS.includes(method)).join(','))}>Remove unsupported methods</button></span>}
        </span>
      ) : field.type === "select" ? (
        <select
          value={value ?? field.options?.[0] ?? ""}
          onChange={(e) => change(e.target.value)}
        >
          {value != null && !field.options?.includes(String(value)) && <option value={value}>{value || "Default"}</option>}
          {(field.options || []).map((x: string) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
      ) : field.type === "resource" ? (
        <SharedConnectionSelect
          value={value || ""}
          resources={resources}
          kinds={field.resourceTypes ?? [field.resourceType === "http" ? httpRole : field.resourceType]}
          onChange={(id, resource) => set(field.key, id, resource)}
          onCreate={createConnection}
        />
      ) : field.type === "artifact" ? (
        <span className="artifact-picker"><input value={value || ""} placeholder={`Select a ${field.artifactType} artifact…`} onChange={(e) => change(e.target.value)}/><button type="button" onClick={async () => { const selected = await window.minaDesktop?.selectCodeArtifact(field.artifactType || "java"); if (selected?.path) change(selected.path); }}>Browse…</button></span>
      ) : field.type === "idoc" ? (
        <select value={value || resources.find((resource: any) => resource.id === selectedResourceId)?.config?.selectedIdoc?.idocType || ""} onChange={(e) => change(e.target.value)}>
          <option value="">Select an IDoc fetched by the SAP connection…</option>
          {(resources.find((resource: any) => resource.id === selectedResourceId)?.config?.idocCatalog || []).map((item: any) => (
            <option value={item.idocType} key={`${item.idocType}-${item.extensionType || ""}-${item.release || ""}`}>
              {item.idocType}{item.extensionType ? ` / ${item.extensionType}` : ""}{item.release ? ` · ${item.release}` : ""}
            </option>
          ))}
        </select>
      ) : field.type === "snowflake_entity" ? (
        <select value={value || ""} onChange={(e) => {
          const selected = resources.find((resource: any) => resource.id === selectedResourceId)?.config?.entityCatalog?.find((item: any) => `${item.database}.${item.schema}.${item.name}` === e.target.value || item.name === e.target.value);
          change(e.target.value);
          if (selected) set("entityMetadata", selected);
        }}>
          <option value="">Select an entity retrieved by the Snowflake connection…</option>
          {(resources.find((resource: any) => resource.id === selectedResourceId)?.config?.entityCatalog || []).map((item: any) => {
            const qualified = [item.database, item.schema, item.name].filter(Boolean).join(".");
            return <option value={qualified || item.name} key={qualified || item.name}>{qualified || item.name} · {item.entityType || "TABLE"}</option>;
          })}
        </select>
      ) : field.type === "task" ? (
        <span className="task-reference-picker"><select value={taskReference?.id ?? (value || "")} onChange={(e) => change(e.target.value)} onDoubleClick={openTask}>
            <option value="">Select Sub Task…</option>
            {value && !taskReference && <option value={value} disabled>Unavailable · {value}</option>}
            {tasks.filter((t: any) => t.kind === "subtask").map((t: any) => <option value={t.id} key={t.id}>{`${t.package_path || "Default"}/${t.name}`}</option>)}
          </select>{openTask && <button type="button" title="Open selected Sub Task" aria-label="Open selected Sub Task" onClick={openTask}><ExternalLink/></button>}</span>
      ) : (
        field.propertyBrowse ? <span className="configuration-property-field">
          <input
            type={field.type === "number" && !mappedKey ? "number" : field.secret && !String(value ?? "").startsWith("${") ? "password" : "text"}
            autoComplete={field.secret ? "off" : undefined}
            value={value ?? ""}
            readOnly={field.readOnly}
            onChange={(e) => change(field.type === "number" && !e.target.value.startsWith("${") ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)}
          />
          <details ref={propertyPanel} className="configuration-property-picker" onToggle={(event) => { const panel = event.currentTarget; if (panel.open) { setPropertySearch(""); window.setTimeout(() => panel.querySelector<HTMLInputElement>("input")?.focus(), 0); } }}>
            <summary aria-label={`Browse environment properties for ${field.label}`} title={`Browse environment properties for ${field.label}`}><DataNodeIcon/></summary>
            <div><header><PropertiesIcon aria-hidden="true" size={16}/><span><b>ENVIRONMENT PROPERTY</b><small>Map {field.label}</small></span></header><input aria-label={`Search properties for ${field.label}`} value={propertySearch} onChange={(event) => setPropertySearch(event.target.value)} placeholder="Search active environment…"/>
              <section>{compatibleProperties.map((property: any) => <button type="button" key={property.key} onClick={() => { change(`\${properties.${property.key}}`); if (propertyPanel.current) propertyPanel.current.open = false; }}><PropertiesIcon aria-hidden="true" size={14}/><span><b>{property.key}</b><small>{property.data_type} · {propertyText(property)}</small></span></button>)}{!compatibleProperties.length && <p>No compatible properties match.</p>}</section>
            </div>
          </details>
          {mappedProperty && <small className="configuration-property-resolution">{mappedProperty.key} = {propertyText(mappedProperty)}</small>}
        </span> : <input
        type={field.type === "number" ? "number" : "text"}
        value={value ?? ""}
        readOnly={field.readOnly}
        onChange={(e) => change(field.type === "number" ? (e.target.value === "" ? undefined : Number(e.target.value)) : e.target.value)}
        />
      )}{" "}

    </label>
  );
}
function useSourcePaneWidth(initial = 250) {
  const [width, setWidth] = useState(initial), drag = useRef<number | null>(null);
  useEffect(() => {
    const move = (event: PointerEvent) => drag.current != null && setWidth(Math.max(190, Math.min(480, event.clientX - drag.current)));
    const up = () => { drag.current = null; };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
    return () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
  }, []);
  return { width, begin: (event: React.PointerEvent) => { const box = event.currentTarget.parentElement!.getBoundingClientRect(); drag.current = box.left; event.preventDefault(); } };
}
type ActivitySource = { activity: any; distance: number; fields: DataField[]; inputFields?: DataField[]; scope?: string; reference?: string; resourceIcon?: React.ReactNode; certain?: boolean; passes?: string[] | null };
function useActivityMappingSources(node:any, task:any, tasks:any[] = [], schemas:any[] = [], resources:any[] = [], sharedVariables?:SharedVariable[]) {
  const cache = useRef<{keys:any[]; sources:ActivitySource[]; variables:any[]} | null>(null);
  const keys = [node.id, task.id, task.transitions, task.groups, task.task_variables, task.input_schema, task.output_schema, schemas, resources, sharedVariables,
    ...tasks.filter(item => item.id !== task.id), ...(task.activities || []).filter((item:any) => item.id !== node.id)];
  if (!cache.current || cache.current.keys.length !== keys.length || keys.some((key,index) => key !== cache.current!.keys[index])) {
    const sources = upstreamActivitySources(node,task,tasks,schemas,resources,false,sharedVariables)
      .map(source => ({...source, ...sourceCertainty(node, source.activity, task)}));
    const variables = activityGroupVariables(node,task,tasks,schemas,resources);
    const names = new Set(variables.map(entry => entry.name));
    for (const {activity} of sources) {
      const name = String(activity.config?.variable || '').trim();
      if (activity.type !== 'basic' || activity.config?.operation !== 'assign' || !name || names.has(name)) continue;
      variables.push({name, label:name, type:'any', scope:'Task variable'});
      names.add(name);
    }
    cache.current = {keys, sources, variables};
  }
  return cache.current;
}
export function upstreamActivityDistances(node: any, task: any) {
  const distance = new Map<string, number>();
  if (!node || !task) return distance;
  const reverse = new Map<string, string[]>();
  (task.transitions || []).forEach((edge: any) => reverse.set(edge.target, [...(reverse.get(edge.target) || []), edge.source]));
  const queue: Array<{ id: string; distance: number }> = [{ id: node.id, distance: 0 }];
  while (queue.length) {
    const current = queue.shift()!;
    for (const source of reverse.get(current.id) || []) {
      const nextDistance = current.distance + 1;
      if (source === node.id || (distance.has(source) && distance.get(source)! <= nextDistance)) continue;
      distance.set(source, nextDistance); queue.push({ id: source, distance: nextDistance });
    }
  }
  return distance;
}
export function upstreamActivitySources(node: any, task: any, tasks: any[] = [], schemas: any[] = [], resources: any[] = [], includeSource = false, sharedVariables:SharedVariable[] = []): ActivitySource[] {
  const dataTask = node && task?.groups?.some((group: any) => group.type === "async")
    ? { ...task, transitions: synchronousGroupDataEdges(task.groups, task.transitions || [], node.id) } : task;
  const distance = upstreamActivityDistances(node, dataTask);
  if (includeSource && node) distance.set(node.id, 0);
  return [...distance.entries()].map(([id, pathDistance]) => {
    const activity = (task.activities || []).find((item: any) => item.id === id);
    if (!activity) return null;
    const fields = isMapperActivity(activity.type) && !activity.config?.streamEnabled
      ? mapperOutputFields(activity.config || {}, schemas).map((field) => ({ key: field.path, label: field.name, type: field.type, repeating: field.repeating, minOccurs: field.minOccurs, maxOccurs: field.maxOccurs, xmlName: field.xmlName, xmlNamespace: field.xmlNamespace, xmlChoices: field.xmlChoices }))
      : resolvedActivityContract(activity, task, tasks, schemas, resources, sharedVariables).output;
    const sourceReference = includeSource ? (pathDistance === 0 ? "last" : `activities.${activity.id}.output`) : undefined;
    const resourceIcon = activity.type === "basic" ? variableActivityIcon(activity, task, sharedVariables) : undefined;
    return { activity, distance: pathDistance, fields, reference: sourceReference, resourceIcon,
      ...(activity.type === "start" ? { inputFields: boundaryFields(task, "start", schemas) } : {}),
      ...(pathDistance === 0 ? { scope: "Transition source output" } : {}) };
  }).filter(Boolean).sort((a: any, b: any) => a.distance - b.distance) as ActivitySource[];
}

export function activityGroupVariables(node: any, task: any, tasks: any[] = [], schemas: any[] = [], resources: any[] = [], includeFields = true, groupId?: string) {
  const groups = task?.groups || [], byId = new Map<string, any>(groups.map((group: any) => [group.id, group]));
  const active: any[] = [];
  const visited = new Set<string>();
  const include = (group: any) => {
    if (!group || visited.has(group.id)) return;
    visited.add(group.id);
    include(byId.get(group.parent_group_id));
    active.push(group);
  };
  groups.filter((group: any) => group.id === groupId || group.member_activity_ids?.includes(node?.id)).forEach(include);
  const variables: any[] = [];
  const add = (variable: any) => {
    const index = variables.findIndex(item => item.name === variable.name);
    if (index < 0) variables.push(variable);
    else variables[index] = variable;
  };
  for (const variable of task?.task_variables || []) {
    const {type, fields} = includeFields ? variableValueContract(variable, schemas) : {type: variable.data_type || "any", fields: []};
    add({name: variable.name, label: variable.name, type, fields, taskDeclaration: variable, scope: "Task variable", assignable: true});
  }
  let iterationDepth = 0;
  let currentFields: DataField[] = [];
  active.forEach((group) => {
    const config = group.config || {}, looping = ["iterate", "for_each", "parallel_for_each", "while", "repeat", "repeat_on_error"].includes(group.type);
    if (["scope", "none", "transaction_jdbc"].includes(group.type) && Array.isArray(config.localVariables)) {
      for (const variable of config.localVariables) if (variable?.name) add({ name: variable.name, label: `${group.name} · local variable`, type: "any", scope: group.name, assignable: true });
    }
    if (looping) {
      iterationDepth += 1;
      for (const name of new Set([config.indexVariable || "index", "currentIndex"])) {
        add({ name, label: `${group.name} · iteration index`, type: "integer", scope: group.name, iterationIndex: true, iterationDepth });
      }
    }
    if (["iterate", "for_each", "parallel_for_each"].includes(group.type)) {
      const name = config.currentElementName || config.itemVariable || "currentElement", source = String(config.collection ?? config.source ?? ""), match = source.match(/^\$\{activities\.([^.}]+)\.output(?:\.([^}]+))?\}$/) || source.match(/^\$\{([^.}]+)(?:\.([^}]+))?\}$/);
      const relative = source.trim().match(/^(?:\.|current\(\)|current-element\(\))((?:\[\d+\])*(?:\/[\w@#%~:-]+(?:\[\d+\])*)*)$/);
      let fields: DataField[] = [];
      if (includeFields && (match || relative)) {
        let root = match?.[2] || "";
        let sourceFields: DataField[] = [];
        if (relative) {
          root = relative[1].replace(/\[\d+\]/g, "").split("/").filter(Boolean).join(".");
          sourceFields = currentFields;
        } else if (match?.[1] === "input") sourceFields = boundaryFields(task, "start", schemas);
        else if (match?.[1] === "vars") {
          const [variableName, ...path] = root.split(".");
          sourceFields = variables.find(variable => variable.name === variableName)?.fields || [];
          root = path.join(".");
        } else if (match) {
          const sourceActivity = (task.activities || []).find((item: any) => item.id === match[1] || activityReferenceName(item.name) === match[1]);
          if (sourceActivity) sourceFields = resolvedActivityContract(sourceActivity, task, tasks, schemas, resources).output;
        }
        fields = sourceFields.filter(field => !root || field.key.startsWith(`${root}.`))
          .map(field => ({ ...field, key: root ? field.key.slice(root.length + 1) : field.key }));
      }
      currentFields = fields;
      const elementType = !source && group.type === "for_each" && config.start != null && config.end != null ? "integer" : fields.length ? "object" : "any";
      add({ name, label: `${group.name} · current element`, type: elementType, scope: group.name, fields, iterationItem: true, iterationDepth });
      if (name !== "currentElement") add({ name: "currentElement", label: `${group.name} · current element alias`, type: elementType, scope: group.name, fields, iterationItem: true, iterationDepth });
      if (group.type !== "parallel_for_each" && config.accumulateOutput) add({ name: config.accumulatorVariable || `${group.id}Results`, label: `${group.name} · accumulated output`, type: "array", scope: group.name });
    }
    if (group.type === "repeat_on_error") add({ name: "error", label: `${group.name} · current error`, type: "object", scope: group.name });
  });
  return variables;
}
function CreateFunctionDialog({ names, close, create }: {
  names: string[];
  close: () => void;
  create: (name: string, parameters: string[], expression: string) => void;
}) {
  const [name, setName] = useState(""), [parameters, setParameters] = useState("value"), [expression, setExpression] = useState("");
  const functionName = name.trim();
  const argumentsList = parameters.split(",").map(parameter => parameter.trim()).filter(Boolean);
  const validParameters = argumentsList.every(parameter => /^[A-Za-z_][\w.-]*$/.test(parameter)) && new Set(argumentsList).size === argumentsList.length;
  const error = functionName && !/^[A-Za-z_][\w.-]*$/.test(functionName) ? "Enter a valid function name."
    : names.includes(functionName) ? "A function with this name already exists."
    : !validParameters ? "Enter distinct parameter names separated by commas." : "";
  const ready = !!functionName && !!expression.trim() && !error;
  return <ModalLayer><form className="runtime-modal function-create-dialog" role="dialog" aria-modal="true" aria-label="New project function"
    onSubmit={event => { event.preventDefault(); if (ready) create(functionName, argumentsList, expression.trim()); }}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); close(); } }}>
    <header><b>New project function</b><button type="button" aria-label="Close" onClick={close}>×</button></header>
    <main>
      <label>Function name<input autoFocus value={name} onChange={event => setName(event.target.value)} placeholder="normalizeCustomerId"/></label>
      <label>Parameters<input value={parameters} onChange={event => setParameters(event.target.value)} placeholder="value, prefix"/></label>
      <label className="function-expression">Expression<textarea value={expression} onChange={event => setExpression(event.target.value)} placeholder="upperCase(trim($value))"/></label>
      {error && <p role="alert">{error}</p>}
    </main>
    <footer><button type="button" onClick={close}>Cancel</button><button type="submit" className="primary" disabled={!ready}>Create function</button></footer>
  </form></ModalLayer>;
}
function LookupSources({query,source,item}:any) {
  const names=Object.keys(useLookups()).filter(name=>name.toLowerCase().includes(query)).sort();
  if(!names.length)return null;
  const key = source || "${input.code}";
  return <><h4>LOOKUP TABLES</h4>
    <small>Select a source key, then drag a table to a target.</small>
    {names.map(name=>item(name, `requireLookup(${key}, ${JSON.stringify(name)})`, "any"))}
  </>;
}

export function DataSourcePane({ properties, sources = [], customFunctions = [], updateCustomFunctions, runtimeVariables = [], mappingIterationPaths = [], coercions = {}, xpathFunctions = true, onInsert, initialInputFields, dataOnly = false, insertLabel = "Insert selected", taskInput = "" }: any) {
  customFunctions = customFunctions.length ? customFunctions : properties?.customFunctions || [];
  updateCustomFunctions = updateCustomFunctions || properties?.updateCustomFunctions;
  const [tab, setTab] = useState<"data" | "functions" | "constants">("data"), [search, setSearch] = useState(""), [selectedSource, setSelectedSource] = useState("");
  const [creatingFunction, setCreatingFunction] = useState(false);
  const [functionHelp, setFunctionHelp] = useState<{kind: "built-in" | "project"; name: string} | null>(null);
  const firstFunctionClick = useRef<{name: string; kind: string; source: string} | null>(null);
  const tree = useTreeCollapse();
  const taskVariableNames = new Set(runtimeVariables.filter((variable: any) => variable.scope === "Task variable").map((variable: any) => variable.name));
  const item = (label: string, expression: string, type = "object", showExpression = true, depth = 0, group = false, enabled = true, treePath = expression, repeating = /\[\]|array/i.test(type), resourceIcon?: React.ReactNode) => {
    const branch = group ? <TreeToggle path={treePath} label={label} collapsed={tree.collapsed.has(treePath)} toggle={tree.toggle}/> : <i className="tree-elbow"/>;
    const variableName = expression.match(/^\$\{vars\.([A-Za-z_][\w]*)/)?.[1];
    const Icon = expression.startsWith("${properties.") ? PropertiesIcon : taskVariableNames.has(variableName) ? TaskVariableIcon : Braces;
    const icon = resourceIcon ?? <Icon aria-hidden="true"/>;
    return enabled ? <button className={`source-tree-node ${group ? "tree-group-node" : ""} ${selectedSource === expression ? "source-selected" : ""}`} aria-pressed={selectedSource === expression} style={{ "--tree-depth": depth } as React.CSSProperties} data-expression={expression} key={`${label}-${expression}`} draggable onDragStart={(event) => { event.dataTransfer.effectAllowed = "copy"; event.dataTransfer.setData("expression", expression); event.dataTransfer.setData("sourceType", type); event.dataTransfer.setData("sourceLabel", label); event.dataTransfer.setData("sourceComplex", String(group || /^(?:object|complex)(?:\[\])?$/.test(type.toLowerCase()))); event.dataTransfer.setData("sourceRepeating", String(repeating)); setSelectedSource(expression); }} onClick={() => setSelectedSource(expression)} title={`Drag ${label} onto the desired target field`}>{branch}{icon}<span><b>{label}</b>{showExpression && <small>{expression}</small>}</span><code>{type}</code></button> : <div className="source-tree-node tree-group-node" style={{ "--tree-depth": depth } as React.CSSProperties} key={`${label}-${depth}`}>{branch}{icon}<span><b>{label}</b></span><code>{type}</code></div>;
  };
  const functionItems = mapperFunctionCatalog.filter((definition) => !search || `${definition.name} ${definition.signature} ${definition.description} ${definition.category}`.toLowerCase().includes(search.toLowerCase()));
  const functionRow = (name: string, signature: string, expression: string, kind: "built-in" | "project") => {
    const showHelp = () => setFunctionHelp({kind, name});
    return <button type="button" className="source-tree-node mapper-function-source" key={name} draggable
      aria-keyshortcuts="F1" title={`${signature}. Double-click for help or press F1.`}
      onDragStart={event => {
        event.dataTransfer.effectAllowed = "copy";
        event.dataTransfer.setData("expression", expression);
        event.dataTransfer.setData("sourceType", kind === "project" ? "custom" : "function");
        event.dataTransfer.setData("sourceLabel", name);
        event.dataTransfer.setData("text/plain", expression);
        if (kind === "project") setSelectedSource(expression);
      }}
      onClick={event => {
        if (event.detail > 1) return;
        firstFunctionClick.current = event.detail === 1 ? {name, kind, source: selectedSource} : null;
        setSelectedSource(expression);
      }}
      onDoubleClick={() => {
        const first = firstFunctionClick.current;
        if (first?.name === name && first.kind === kind) setSelectedSource(first.source);
        firstFunctionClick.current = null;
        showHelp();
      }}
      onKeyDown={event => {
        if (event.key !== "F1") return;
        event.preventDefault(); event.stopPropagation(); showHelp();
      }}><DataNodeIcon/><span><b>{name}</b><small>{signature}</small></span><code>{kind === "project" ? "custom" : "fx"}</code></button>;
  };
  const functionItem = (definition: (typeof mapperFunctionCatalog)[number]) =>
    functionRow(definition.name, definition.signature, functionExpression(definition, selectedSource || "${last}"), "built-in");
  const projectSignature = (fn: {name: string; parameters: string[]}) =>
    `custom:${fn.name}(${fn.parameters.map(name => `$${name}`).join(", ")})`;
  const builtInHelp = functionHelp?.kind === "built-in" ? mapperFunctionCatalog.find(item => item.name === functionHelp.name) : undefined;
  const projectHelp = functionHelp?.kind === "project" ? customFunctions.find((fn: any) => fn.name === functionHelp.name) : undefined;
  const constantItem = (label: string, value: any, type: string) => {
    const literal = JSON.stringify(value);
    const selected = selectedSource === literal;
    return <button type="button" className={`source-tree-node constant-source ${selected ? "source-selected" : ""}`} aria-pressed={selected} key={label}
      draggable onDragStart={event => { event.dataTransfer.effectAllowed = "copy"; event.dataTransfer.setData("expression", `__mina_constant__:${literal}`); event.dataTransfer.setData("sourceType", type); }}
      onClick={() => setSelectedSource(literal)} title={`Select ${label} as a function input or drag it onto a target field`}>
      <Braces/><span><b>{label}</b><small>{literal}</small></span><code>{type}</code>
    </button>;
  };
  const createFunction = (name: string, parameters: string[], expression: string) => {
    updateCustomFunctions?.([...customFunctions, { id: `function-${Date.now()}`, name, parameters, expression, description: "Project custom XPath function" }]);
    setCreatingFunction(false);
  };
  const query = search.toLowerCase(), visibleSources = sources.map((source: ActivitySource) => ({ ...source, fields: source.fields.filter((field) => !query || field.label.toLowerCase().includes(query) || field.key.toLowerCase().includes(query) || source.activity.name.toLowerCase().includes(query)) })).filter((source: ActivitySource) => !query || source.activity.name.toLowerCase().includes(query) || source.fields.length);
  const hasGroupItem = runtimeVariables.some((variable: any) => variable.iterationItem);
  const iterationSources = [
    { label: "Current item", expression: "current-element()", available: hasGroupItem || mappingIterationPaths.includes("current-element()") },
    { label: "Parent item", expression: "parent-item()", available: (hasGroupItem && runtimeVariables.some((variable: any) => variable.iterationDepth > 1)) || mappingIterationPaths.includes("parent-item()") },
  ].filter(({ label, expression, available }) => available && `${label} ${expression}`.toLowerCase().includes(query));
  const inputRows = dataTreeRows(initialInputFields ?? sources.find((source: ActivitySource) => source.activity.type === "start")?.inputFields ?? []);
  const inputParents = new Set(inputRows.filter(field => field.depth > 0).map(field => field.path.slice(0, field.path.lastIndexOf("."))));
  const propertyFields = properties.filter((property: any) => property.key.toLowerCase().includes(query)).map((property: any) => d(property.key, property.key.split(".").pop() || property.key, property.data_type));
  // Upstream activities come first: mappings normally read from them, so their arrows stay in view.
  const taskInputTree = () => <>
    {!query && item("Initial task input", "${input}", "object", false, 0, !!inputRows.length, true, "input")}
    {!query && taskInput && taskInput !== "task input" && <small className="task-input-origin">Supplied by {taskInput}</small>}
    {inputRows.filter(field => query ? field.path.toLowerCase().includes(query) || field.label.toLowerCase().includes(query)
      : tree.visible(`input.${field.path}`)).map(field => item(field.label, "${input." + field.path + "}", field.type, false, field.depth + 1,
        inputParents.has(field.path), true, `input.${field.path}`, field.repeating))}
  </>;
  const renderData = () => <div className="source-list">
    {iterationSources.length > 0 && <><h4>ITERATION CONTEXT</h4>{iterationSources.map(({ label, expression }) => item(label, expression, "any"))}</>}
    {!dataOnly && <LookupSources query={query} source={selectedSource} item={item}/>}
    <h4>EXECUTION PATH OUTPUTS · {visibleSources.length}</h4>
    {!visibleSources.length && taskInputTree()}
    {Object.keys(coercions).length > 0 && !query && <h4>SOURCE VIEWS</h4>}
    {Object.entries(coercions).filter(([name]) => !query || name.toLowerCase().includes(query)).map(([name, value]: [string, any]) => {
      const fields = sourceCoercionFields(value);
      const reference = "coerced." + name;
      const occurrence = value.cardinality || "?";
      const type = occurrence === "*" || occurrence === "+" ? "object[]" : "object";
      return <details className="activity-source" key={reference} open>
        <summary><Braces/><span><b>{name} ({occurrence})</b><small>{value.path}{value.type ? ` · ${value.type}` : ""}</small></span></summary>
        {item(name, "${" + reference + "}", type, false)}
        {fields.filter(field => tree.visible(reference + "." + field.path)).map(field => item(field.name,
          "${" + reference + "." + field.path + "}", field.type, false, field.depth + 1,
          fields.some(child => child.path.startsWith(field.path + ".")), true, reference + "." + field.path, field.repeating))}
      </details>;
    })}
    {visibleSources.map((source: ActivitySource) => {
      const sourceRows = dataTreeRows(source.fields), reference = source.reference || activityReferenceName(source.activity.name);
      return <details className="activity-source" key={source.activity.id} open={source.distance === 1 || !!source.scope || !!query}>
        <summary><span className="tree-disclosure"/>{source.resourceIcon ?? <Braces aria-hidden="true"/>}<span><b>{source.activity.name}</b><small>{source.scope || (source.distance === 1 ? "Immediate predecessor" : `${source.distance} steps upstream`)} · {source.activity.type}</small></span><code>{source.fields.length}</code></summary>
        {item("Output", `\${${reference}}`, source.activity.type === "start" ? source.activity.config?.outputSchema?.type || "object" : "object", false, 0, false, true, undefined, undefined, source.resourceIcon)}
        {sourceRows.map((field) => {
          const path = `${source.activity.id}.${field.path}`;
          return !query && !tree.visible(path) ? null : item(field.label, `\${${reference}.${field.path}}`, field.type, false, field.depth + 1, field.group, true, path, field.repeating, source.resourceIcon);
        })}
      </details>;
    })}
    {visibleSources.length > 0 && <><h4>TASK INPUT</h4>{taskInputTree()}</>}
    {!visibleSources.length && <p className="source-empty">No connected upstream activity matches this search.</p>}
    {runtimeVariables.length > 0 && <><h4 className="resource-icon-label"><TaskVariableIcon aria-hidden="true"/>TASK AND LOOP VARIABLES</h4>{runtimeVariables.filter((variable: any) => !query || `${variable.name} ${variable.label}`.toLowerCase().includes(query)).map((variable: any) => variable.fields?.length ? <details className="activity-source group-variable-source" key={variable.name} open><summary><span className="tree-disclosure"/>{taskVariableNames.has(variable.name) ? <TaskVariableIcon aria-hidden="true"/> : <Braces aria-hidden="true"/>}<span><b>{variable.label || variable.name}</b><small>{variable.scope || "Current loop"} · ${variable.name}</small></span><code>{variable.fields.length}</code></summary>{item("Current element", `\${vars.${variable.name}}`, variable.type || "object", false)}{dataTreeRows(variable.fields).map((field) => item(field.label, `\${vars.${variable.name}.${field.path}}`, field.type, false, field.depth + 1, field.group, true, `${variable.name}.${field.path}`, field.repeating))}</details> : item(variable.label || variable.name, `\${vars.${variable.name}}`, variable.type || "any", true))}</>}
    <h4>PROCESS CONTEXT</h4>{item("Task ID", "${context.taskId}", "string", false)}{item("Environment", "${context.environment}", "string", false)}{item("Current activity ID", "${context.activityId}", "string", false)}{item("Application name", "${context.applicationName}", "string", false)}{item("Application version", "${context.applicationVersion}", "string", false)}{item("Host name", "${context.hostName}", "string", false)}
    {!dataOnly && <h4 className="resource-icon-label"><PropertiesIcon aria-hidden="true"/>ENVIRONMENT PROPERTIES</h4>}{!dataOnly && dataTreeRows(propertyFields).map((property) => { const path = `properties.${property.path}`; return !query && !tree.visible(path) ? null : item(property.label, `\${properties.${property.path}}`, property.type, false, property.depth, property.group, property.explicit, path); })}
  </div>;
  return <aside className="source-pane">{!dataOnly && <div className="source-tabs"><button className={tab === "data" ? "active" : ""} onClick={() => setTab("data")}>Data</button><button className={tab === "functions" ? "active" : ""} onClick={() => setTab("functions")}>Functions</button><button className={tab === "constants" ? "active" : ""} onClick={() => setTab("constants")}>Constants</button></div>}<input className="source-search" aria-label={`Search ${tab}`} value={search} onChange={(event) => setSearch(event.target.value)} placeholder={`Search ${tab}…`}/>{tab === "data" ? renderData() : tab === "functions" ? <div className="source-list function-list"><div className="custom-function-heading"><h4>PROJECT FUNCTIONS · {customFunctions.length}</h4><button type="button" disabled={!updateCustomFunctions} onClick={() => setCreatingFunction(true)}><Plus/> New</button></div>{customFunctions.filter((fn: any) => fn.name.toLowerCase().includes(query)).map((fn: any) => functionRow(fn.name, projectSignature(fn), projectSignature(fn), "project"))}{xpathFunctions && <XPathFunctionPalette search={search} onSelect={setSelectedSource}/>}<h4>BUILT-IN FUNCTIONS · {functionItems.length}</h4>{mapperFunctionCategories.map((category) => { const definitions = functionItems.filter((item) => item.category === category); return definitions.length ? <details className="function-category" key={category} open={!!query || category === "String"}><summary><span className="tree-disclosure"/><b>{category}</b><code>{definitions.length}</code></summary>{definitions.map(functionItem)}</details> : null; })}</div> : <div className="source-list constants-list"><h4>TYPED CONSTANTS</h4>{constantItem("Empty string", "", "string")}{constantItem("True", true, "boolean")}{constantItem("False", false, "boolean")}{constantItem("Zero", 0, "integer")}{constantItem("Empty object", {}, "object")}{constantItem("Empty array", [], "array")}{constantItem("Null", null, "null")}</div>}{creatingFunction && <CreateFunctionDialog names={customFunctions.map((fn: any) => fn.name)} close={() => setCreatingFunction(false)} create={createFunction}/>}
    {onInsert && <div className="condition-source-actions"><button type="button" disabled={!selectedSource} onClick={() => onInsert(selectedSource)}>{insertLabel}</button></div>}
    {builtInHelp && <FunctionHelpDialog {...builtInHelp} onClose={() => setFunctionHelp(null)}/>}
    {projectHelp && <FunctionHelpDialog name={projectHelp.name} category="Project function" signature={projectSignature(projectHelp)}
      description={projectHelp.description || "A reusable expression defined in this project. Supply arguments in signature order."}
      onClose={() => setFunctionHelp(null)}>
      <ProjectFunctionExample definition={projectHelp} functions={customFunctions}/>
    </FunctionHelpDialog>}
  </aside>;
}
function isComplexSchemaType(fieldType: any): boolean {
  const type = String(fieldType || "").toLowerCase();
  // A leaf object can be assigned from a complete object source. Only
  // complex schema branches with child fields remain structural nodes.
  return type === "complex" || type === "json" || type.includes("array") || type.endsWith("[]") || type.includes("complex[]") || type.includes("object[]");
}
const completionPathCache = new WeakMap<any[], string[]>();
export function mappingCompletionPaths(sources: any[] = [], extraPaths: string[] = []): string[] {
  const cached = completionPathCache.get(sources);
  if (cached) return extraPaths.length ? markOpenPaths([...cached,...extraPaths], openPathsOf(cached)) : cached;
  const open = new Set<string>();
  const paths = ["input", "last", ...(sources || []).flatMap((source: ActivitySource) => {
    const root = source.reference || activityReferenceName(source.activity.name);
    // Native Parse JSON returns the document itself. Its single placeholder
    // describes the whole output, not a closed schema with a "value" key.
    const config = source.activity.config;
    if (source.activity.type === "json" && config?.operation === "parse" &&
        !config.schemaId && !config.schemaText && source.fields.length === 1 &&
        source.fields[0].key === "value" && source.fields[0].type === "json") return [root];
    // A Start without an interface returns whatever the caller sends.
    if (source.activity.type === "start" && !config?.outputSchema && source.inputFields?.length === 0) return [root];
    const fields = dataTreeRows(source.fields);
    for (const field of source.fields) {
      if (!["xml", "json", "object", "any"].includes(String(field.type || "").toLowerCase()) || source.fields.some(other => other.key.startsWith(field.key + "."))) continue;
      open.add(`${root}.${field.key}`); open.add(`activities.${source.activity.id}.output.${field.key}`);
      if (source.distance === 1) open.add(`last.${field.key}`);
    }
    return [root, ...fields.map(field => `${root}.${field.path}`), ...fields.map(field => `activities.${source.activity.id}.output.${field.path}`),
      ...(source.activity.type === "start" ? dataTreeRows(source.inputFields ?? source.fields).map(field => `input.${field.path}`) : []),
      ...(source.distance === 1 ? fields.map(field => `last.${field.path}`) : [])];
  })];
  markOpenPaths(paths, open);
  completionPathCache.set(sources, paths);
  return extraPaths.length ? markOpenPaths([...paths,...extraPaths], open) : paths;
}
const MemoizedDataSourcePane = React.memo(DataSourcePane);

function MappingBinding(props: any) {
  const callbacks = useRef(props);
  callbacks.current = props;
  const handlers = useMemo(() => ({
    onChange: (value:any) => callbacks.current.onChange(expandLoopExpression(value, callbacks.current.sourceScope, mappingCompletionPaths(callbacks.current.sources,callbacks.current.extraPaths))),
    onConstantChange: (value:any) => (callbacks.current.onConstantChange || callbacks.current.onChange)(value),
  }), []);
  return <MemoizedMappingBinding {...props} onChange={handlers.onChange} onConstantChange={props.onConstantChange ? handlers.onConstantChange : undefined}/>;
}

const MemoizedMappingBinding = React.memo(MappingBindingContent);
function MappingBindingContent({ expression, sources, extraPaths, onChange, onConstantChange, fieldType = "string", validationType = fieldType, structural = false, fieldLabel = "Value", multiline = false, sourceScope, onAssist, assistId, inherited = false }: any) {
  const completionPaths = useMemo(()=>mappingCompletionPaths(sources,extraPaths),[sources,extraPaths]);
  const hasValue = expression !== undefined && expression !== null && expression !== "";
  const sourceValue = mappingSource(expression);
  const editableExpression = sourceValue && typeof sourceValue === "object" ? JSON.stringify(sourceValue) : relativeLoopExpression(sourceValue, sourceScope, completionPaths);
  const [conditionsCollapsed, setConditionsCollapsed] = useState(false);
  const mappingError = validateMapping(expandLoopExpression(editableExpression, sourceScope, completionPaths), validationType, completionPaths);
  const commitMapping = (raw: string) => {
    if (validateMapping(expandLoopExpression(raw, sourceScope, completionPaths), validationType, completionPaths)) return false;
    const type = String(fieldType).toLowerCase().replace(/^xs[d]?:/, '');
    if (/^[\[{]/.test(raw.trim()) && /array|\[\]|object|json/.test(String(validationType).toLowerCase())) {
      try { (onConstantChange || onChange)(JSON.parse(raw)); } catch { /* Preserve expressions; they resolve at runtime. */ }
    }
    else if (/^(true|false)$/.test(raw.trim()) && type === "boolean") (onConstantChange || onChange)(raw.trim() === "true");
    else if (/^(number|integer|int|long|short|byte|decimal|double|float)$/.test(type) && Number.isFinite(Number(raw)) && raw.trim()) {
      const number = Number(raw);
      if (!/^-?\d+$/.test(raw.trim()) || Number.isSafeInteger(number)) (onConstantChange || onChange)(number);
    }
    else if (onConstantChange && /^(['"])[\s\S]*\1$/.test(raw)) onConstantChange(raw.slice(1, -1));
    return true;
  };
  const mappingInput = <MappingExpressionInput value={editableExpression} paths={completionPaths} onChange={onChange} onCommit={commitMapping} error={mappingError} multiline={multiline}/>;

  const statement = expression?.$rule || expression?.operator;
  if (['choose', 'when-otherwise', 'if'].includes(statement)) {
    let branches = expression.whens;
    if (statement === 'choose' && !branches?.length) {
      try { branches = JSON.parse(expression.source || '[]'); } catch { branches = []; }
    }
    if (statement !== 'choose') branches = [{ condition: expression.condition || '', source: expression.select ?? expression.source ?? '' }];
    const updateBranch = (index: number, patch: any) => {
      if (statement !== 'choose') { onChange({...expression, ...patch, ...('source' in patch ? {select: undefined} : {})}); return; }
      const whens = branches.map((branch: any, current: number) => current === index ? {...branch, ...patch} : branch);
      onChange({...expression, whens, source: JSON.stringify(whens)});
    };
    const removeBranch = (index: number) => {
      if ((branches || []).length <= 1) return;
      const whens = (branches || []).filter((_: any, current: number) => current !== index);
      onChange({...expression, $rule: 'choose', operator: 'choose', condition: undefined, select: undefined, whens, source: JSON.stringify(whens)});
    };
    const drop = (event: React.DragEvent, change: (value: string) => void) => {
      event.preventDefault(); event.stopPropagation();
      const value = event.dataTransfer.getData('expression');
      if (value) change(value);
    };
    return <div className="field-condition-tree compact-condition-tree" onContextMenu={event => event.stopPropagation()} onDragOver={event => {event.preventDefault(); event.stopPropagation();}} onDrop={event => {event.preventDefault(); event.stopPropagation();}}>
      <div className="field-condition-heading"><button type="button" aria-label={`${conditionsCollapsed ? "Expand" : "Collapse"} field conditions`} aria-expanded={!conditionsCollapsed} onClick={() => setConditionsCollapsed(!conditionsCollapsed)}>{conditionsCollapsed ? "▸" : "▾"}</button><b>{fieldLabel} · {statement === 'if' ? '[If]' : '[Choose]'}</b>{onAssist && <button type="button" className="condition-assist" title="Edit the conditions in the guided mapping assistant" aria-label={`Edit ${fieldLabel} conditions in the mapping assistant`} onClick={() => onAssist(assistId)}>Edit…</button>}<button type="button" title="Remove conditions" onClick={() => onChange('')} aria-label="Remove field conditions">×</button></div>
      {!conditionsCollapsed && (branches || []).map((branch: any, index: number) => <details open className="field-condition-branch" key={index}>
        <summary><span>{statement === 'if' ? '[If]' : `[When ${index + 1}]`}{statement !== 'if' && <button type="button" className="remove-when-branch" disabled={(branches || []).length <= 1} title={(branches || []).length <= 1 ? 'At least one When condition is required' : `Delete When ${index + 1}`} aria-label={`Delete When ${index + 1}`} onClick={event => {event.preventDefault(); event.stopPropagation(); removeBranch(index);}} onKeyDown={event => event.stopPropagation()}>×</button>}</span><div onClick={event => event.stopPropagation()} onKeyDown={event => event.stopPropagation()} onDrop={event => drop(event, condition => updateBranch(index, {condition}))}><MappingExpressionInput multiline label={`When ${index + 1} condition`} value={branch.condition} paths={completionPaths} onChange={(condition: string) => updateBranch(index, {condition})}/></div></summary>
        <div className="condition-value-row" onDrop={event => drop(event, source => updateBranch(index, {source}))}><b>{fieldLabel}</b><MappingBinding multiline extraPaths={extraPaths} sourceScope={sourceScope} fieldLabel={fieldLabel} expression={branch.source ?? ''} fieldType={fieldType} validationType={validationType} sources={sources} onChange={(source: any) => updateBranch(index, {source})}/></div>
      </details>)}
      {!conditionsCollapsed && statement !== 'if' && <details open className="field-condition-branch" onDrop={event => drop(event, otherwise => onChange({...expression, otherwise}))}><summary><span>[Otherwise]</span></summary><div className="condition-value-row"><b>{fieldLabel}</b><MappingBinding multiline extraPaths={extraPaths} sourceScope={sourceScope} fieldLabel={fieldLabel} expression={expression.otherwise ?? ''} fieldType={fieldType} validationType={validationType} sources={sources} onChange={(otherwise: any) => onChange({...expression, otherwise})}/></div></details>}
    </div>;
  }

  return <div className={`mapping-binding compact-mapping-binding ${structural || isComplexSchemaType(fieldType) ? "structural-binding" : ""} ${hasValue ? "mapped" : ""} ${inherited ? "inherited-binding" : ""} ${mappingError ? "mapping-invalid" : ""}`}>
    {mappingInput}
    {hasValue && !inherited && <button type="button" title="Clear value" aria-label="Clear mapping value" onClick={(event) => { event.stopPropagation(); onChange(""); }}>×</button>}
  </div>;
}

function ExpandedInputMappingDialog({ title, mappingCount, onClose, onApply, isDirty, children }: { title: string; mappingCount: number; onClose: () => void; onApply: () => void; isDirty?: () => boolean; children: React.ReactNode }) {
  const latest = useRef({ onClose, isDirty });
  latest.current = { onClose, isDirty };
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      // Esc while typing belongs to the field (completion lists, inline
      // editors); it must not discard the whole mapping draft.
      const target = event.target as HTMLElement | null;
      if (target?.closest?.("input, textarea, select, [contenteditable='true'], [contenteditable='']")) return;
      if (latest.current.isDirty?.() && !window.confirm("Discard the input mapping changes you have not applied?")) return;
      latest.current.onClose();
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, []);
  return createPortal(<ModalLayer className="modal-backdrop input-mapper-backdrop" role="presentation">
    <div className="input-mapper-dialog" role="dialog" aria-modal="true" aria-label={`${title} input mapping`}>
      <header><div><Pencil/><span><b>{title}</b></span></div><i>{mappingCount} MAPPED</i><button type="button" aria-label="Close input mapping" title="Close" onClick={onClose}><X/></button></header>
      <div className="input-mapper-content">{children}</div>
      <footer><span>Changes remain local until you apply the mappings.</span><button type="button" onClick={onClose}>Cancel</button><button type="button" className="primary" onClick={onApply}><CheckCircle2/> Apply mappings</button></footer>
    </div>
  </ModalLayer>, document.body);
}

function mappingLoopScopes(rows: MappingTreeRow[]) {
  return new Map(rows.filter(row => row.rule?.enabled !== false && (row.kind === "loop" || row.duplicateRoot && ["for-each", "for-each-group"].includes(row.rule?.operator)))
    .map(row => [row.key, row.rule]));
}

function mappingFocusPaths(row: MappingTreeRow, scopes: Map<string, any>, processVariables: any[] = []) {
  const grouping = row.kind === "grouping";
  const ownScope = row.loopKey || `${row.occurrenceId || "primary"}:${row.field.path}`;
  const loops = row.ancestors.filter(key => !grouping || key !== ownScope).map(key => scopes.get(key)).filter(Boolean);
  const processItem = processVariables.some(variable => variable.iterationItem);
  const processDepth = processVariables.reduce((depth, variable) => Math.max(depth, variable.iterationDepth || 0), 0);
  if (!loops.length && !grouping && !processItem) {
    return processVariables.some(variable => variable.iterationIndex) ? ["position()"] : [];
  }
  return [".", "current()", "current-element()", "position()", "..",
    ...(loops.length + Number(grouping) + processDepth > 1 ? ["parent-item()"] : []),
    ...(loops.some(rule => (rule.operator || rule.$rule) === "for-each-group") ? ["current-group()", "current-grouping-key()", "vars.currentGroup", "vars.groupKey"] : []),
    ...loops.flatMap(rule => (rule.loopVariables || []).map((variable:any) => `vars.${variable.name}`))];
}

function mappingIterationPaths(rows: MappingTreeRow[], scopes: Map<string, any>, variables: any[]) {
  if (!scopes.size) return [];
  const paths = new Set<string>();
  for (const row of rows) {
    for (const expression of mappingFocusPaths(row, scopes, variables)) {
      if (expression === "current-element()" || expression === "parent-item()") paths.add(expression);
    }
    if (paths.size === 2) break;
  }
  return [...paths];
}

function isIterationSource(expression: string) {
  return expression === "current-element()" || expression === "parent-item()";
}

function LoopMappingRow({ row, highlighted, collapsed, toggle, patch, remove, duplicate, sources, focusPaths, computedGrouping = false, onContextMenu, onLoopDrop }: { row: MappingTreeRow; highlighted?: boolean; collapsed: boolean; toggle: (key: string) => void; patch: (value: any) => void; remove: () => void; duplicate?: () => void; sources: any[]; focusPaths: string[]; computedGrouping?: boolean; onContextMenu?: React.MouseEventHandler<HTMLDivElement>; onLoopDrop?: (event: React.DragEvent) => boolean }) {
  const grouped = (row.rule.operator || row.rule.$rule) === "for-each-group";
  const item = row.kind === "item";
  const paths = ["input", "last", ...focusPaths, ...(computedGrouping ? ["vars.current"] : []), ...(sources || []).flatMap((source: ActivitySource) => [activityReferenceName(source.activity.name), ...source.fields.map(field => `${activityReferenceName(source.activity.name)}.${field.key}`)])];
  return <div tabIndex={-1} data-input-row={row.key} data-input-jump={highlighted || undefined} className={`mapping-loop-row ${row.kind === "grouping" ? "mapping-grouping-row" : ""}`} data-target={row.kind === "loop" ? `${row.key}:source` : undefined} style={{ paddingLeft: 10 + row.depth * 16 }} onContextMenu={event => {event.stopPropagation(); if (row.kind === "loop") onContextMenu?.(event);}} onDragOver={event => {event.preventDefault();event.stopPropagation();}} onDrop={event => {
    event.preventDefault();event.stopPropagation();const value=event.dataTransfer.getData("expression");if(!value)return;
    if (isIterationSource(value) && !focusPaths.includes(value)) return;
    if(row.kind === "grouping") {
      const source = String(mappingSource(row.rule) || "").replace(/^\$\{|\}$/g, "");
      const path = value.replace(/^\$\{|\}$/g, "");
      patch({groupBy:path.startsWith(`${source}.`) ? path.slice(source.length+1) : computedGrouping ? value : path});
    } else if (item) patch({itemExpression:value});
    else if (!onLoopDrop?.(event)) patch({source:value,select:value});
  }}>
    {row.kind === "loop" ? <TreeToggle path={row.key} label={`${row.field.name} loop`} collapsed={collapsed} toggle={toggle}/> : <i className="tree-elbow"/>}
    <span className="mapping-loop-label" title={item ? "Optional expression evaluated for each item or group." : computedGrouping && row.kind === "grouping" ? "Drag a field or enter a formula evaluated for each record. Use vars.current for the record." : undefined}><Braces/><b>{item ? "Item value" : row.kind === "grouping" ? "Grouping key" : `${row.field.name} - [${grouped ? "For-Each-Group" : "For-Each"}]`}</b></span>
    <MappingExpressionInput label={item ? `${row.field.name} item value` : row.kind === "grouping" ? `${row.field.name} grouping key` : `${row.field.name} loop source`} paths={paths} value={item ? row.rule.itemExpression || "" : row.kind === "grouping" ? row.rule.groupBy || "" : mappingSource(row.rule)} onChange={(value: string) => patch(item ? { itemExpression: value || undefined } : row.kind === "grouping" ? { groupBy: value } : { source: value, select: value })}/>
    {row.kind === "loop" && <span className="mapping-loop-actions">{duplicate && <button type="button" aria-label={`Duplicate ${row.field.name} loop`} onClick={duplicate}><Plus/></button>}<button type="button" aria-label={`Remove ${row.field.name} loop`} onClick={remove}><X/></button></span>}
  </div>;
}

function RemovedInputMappings({ targets, fields, rules, jumpKey, onRemove }: {
  targets?: InputTarget[]; fields: Array<{ path: string }>; rules: any[]; jumpKey?: string; onRemove: (rules: any[]) => void;
}) {
  const removed = targets?.flatMap(target => {
    if (fields.some(field => field.path === target.path)) return [];
    const rule = rules.find(rule => rule.target === target.path && rule.occurrenceId === target.occurrenceId);
    return rule ? [{ target, rule }] : [];
  });
  if (!removed?.length) return null;
  return <section className="sample-removed-mappings" aria-label="Mappings to removed fields">
    <strong>Mappings to removed fields</strong>
    {removed.map(({ target, rule }) => {
      const key = removedInputTargetKey(target);
      const value = rule.inputValue ?? (rule.operator ? rule : rule.constant !== undefined ? rule.constant : rule.source);
      return <div key={key} tabIndex={-1} data-input-row={key} data-input-jump={jumpKey === key || undefined}>
        <label><code>{target.path}</code><textarea rows={1} readOnly value={typeof value === 'string' ? value : JSON.stringify(value, null, 2)}/></label>
        <button type="button" onClick={() => onRemove(removeMappingSubtree(rules, target.path, target.occurrenceId, !!rule.duplicateOf))}>Remove mapping</button>
      </div>;
    })}
  </section>;
}

function ComplexMappingNotice({ report, rules, onField, onClose }: {
  report: ComplexDropReport | null; rules: any[]; onField: (path: string) => void; onClose: () => void;
}) {
  if (!report) return null;
  const remaining = remainingComplexFields(report, rules);
  return <section className="complex-mapping-notice" aria-label="Automatic field mapping">
    <div><span role="status">{report.blocked ? "This subtree is covered by an existing parent mapping." :
      `${report.mapped} ${report.mapped === 1 ? "field" : "fields"} mapped automatically${remaining.length ? ` · ${remaining.length} still need mapping` : ""}`}</span>
      <button type="button" aria-label="Dismiss automatic mapping results" onClick={onClose}><X/></button></div>
    {!!report.orderBindings && <small>XML child order binding added.</small>}
    {!!remaining.length && report.choiceConflicts && <small>Map competing XSD alternatives using mutually exclusive source fields or conditions.</small>}
    {!!remaining.length && <details open><summary>Fields to map</summary><ul>{remaining.map(field => <li key={field.path}>
      <button type="button" onClick={() => onField(field.path)}>{field.path}</button>{field.required && <small>Required</small>}
    </li>)}</ul></details>}
  </section>;
}

function InputEditor({ node, fields, mappings, set: commitSet, properties, sources, initialInputFields, runtimeVariables = [], customFunctions, updateCustomFunctions, before, inputTargetRequest, removedInputTargets, resourceIcon, taskInput = "task input", expanded = false }: any) {
  properties = useMemo(() => Object.assign([...(properties || [])], { customFunctions, updateCustomFunctions }), [properties, customFunctions, updateCustomFunctions]);
  const requestTree = node.type === "http" || node.type === "http_response" || (node.type === "rest" && node.config?.operation === "invoke");
  const buildRows = (values:DataField[]) => dataTreeRows(values).map(field => ({...field,
    repeating:field.repeating ?? (/array|\[\]/i.test(field.type) || Number(field.maxOccurs) > 1 || field.maxOccurs === "unbounded")}));
  const schemaRows = useMemo(() => buildRows(fields), [fields]);
  const rows = useMemo(() => requestTree ? buildRows(httpRequestOccurrences(fields,mappings)) : schemaRows, [requestTree,fields,mappings,schemaRows]), firstTarget = rows.find((row) => row.explicit)?.path || "";
  const nestedMime = useMemo(() => rows.filter(row => /\.mimePart(?:\.\d+)?\.mimeEnvelopeElement$/.test(row.path)).map(row => `primary:${row.path}`), [rows]);
  const resize = useSourcePaneWidth(expanded ? 350 : undefined), tree = useTreeCollapse(nestedMime), root = useRef<HTMLDivElement>(null), [selected, setSelected] = useState(firstTarget), [contextMenu, setContextMenu] = useState<any>(null), [dialogOpen, setDialogOpen] = useState(false), [draftMappings, setDraftMappings] = useState<any>({});
  const [repeatingDrop, setRepeatingDrop] = useState<RepeatingDrop | null>(null);
  const [complexDrop, setComplexDrop] = useState<ComplexDropReport | null>(null);
  const history = useMappingHistory(mappings, commitSet), {set, setPrecise, onDropCapture} = usePreciseDrops(history.set, sources), [assistKey, setAssistKey] = useState<string | null>(null);
  const openAssist = React.useCallback((key: string) => setAssistKey(key), []);
  const assistSources = useMemo(() => mappingAssistSources(sources, activityReferenceName, [
    {prefix: "input", fields: initialInputFields ?? sources.find((entry: ActivitySource) => entry.activity.type === "start")?.inputFields ?? []},
    ...runtimeVariables.filter((variable: any) => variable.fields?.length).map((variable: any) => ({prefix: "vars." + variable.name, fields: variable.fields})),
  ]), [sources, initialInputFields, runtimeVariables]);
  const rules = useMemo(() => activityMappingRules(mappings), [mappings]);
  const ruleIndex = useMemo(() => new Map(rules.map(rule => [`${rule.occurrenceId || "primary"}:${rule.target}`,rule])), [rules]);
  const initialInputPaths = useMemo(() => dataTreeRows(initialInputFields ?? []).map(field => `input.${field.path}`), [initialInputFields]);
  const displayRows = useMemo(() => mappingTreeRows(rows, rules, schemaRows), [rows,rules,schemaRows]);
  const focusScopes = useMemo(() => mappingLoopScopes(displayRows), [displayRows]);
  const iterationPaths = useMemo(() => mappingIterationPaths(displayRows, focusScopes, runtimeVariables), [displayRows, focusScopes, runtimeVariables]);
  const selectInputRow = React.useCallback((row: MappingTreeRow) => setSelected(row.field.path), []);
  const targetSearch = useInputTargetSearch(displayRows, root, inputTargetRequest, tree.reveal, selectInputRow);
  const mappingSources = useMemo(() => [{prefix:"input", fields:initialInputFields ?? sources.find((entry: ActivitySource) => entry.activity.type === "start")?.inputFields ?? []},
    ...runtimeVariables.filter((variable:any) => variable.fields?.length)
    .map((variable:any) => ({prefix:"vars." + variable.name, fields:variable.fields})),
    ...sources.map((entry:any) => ({...entry, reference:activityReferenceName(entry.activity.name)}))], [sources,runtimeVariables,initialInputFields]);
  const openDialog = () => { setDraftMappings(structuredClone(mappings)); setDialogOpen(true); };

  const setValue = (path: string, value: any) => set({ ...mappings, [path]: mappings[path]?.customChild && typeof value === 'string'
    ? {$rule:'direct', source:value, customChild:true} : value });
  const offerDrop = (row:MappingTreeRow, event:React.DragEvent) => {
    const source = event.dataTransfer.getData("expression");
    if (!source || !row.field.repeating || !row.field.group ||
      event.dataTransfer.getData("sourceRepeating") !== "true" || event.dataTransfer.getData("sourceComplex") !== "true") return false;
    setRepeatingDrop({row,source,label:event.dataTransfer.getData("sourceLabel") || source});
    return true;
  };
  const finishDrop = (mode:RepeatingDropMode) => {
    if (!repeatingDrop) return;
    const {row,source} = repeatingDrop;
    const base = mapActivityRepeatingDrop(schemaRows,mappings,row.field.path,source,[],mode,row.occurrenceId);
    if (mode === "copy-of") {
      setPrecise(base);
      setComplexDrop(null);
    } else {
      const planned = mapComplexSubtree(schemaRows,activityMappingRules(base),row.field.path,source,mappingSources,row.occurrenceId,mode === "smart-map");
      setPrecise(activityMappingsFromRules(planned.rules));
      setComplexDrop(planned.report);
    }
    const keyPrefix = `${row.occurrenceId || "primary"}:${row.field.path}`;
    if (mode !== "copy-of") for (const key of [keyPrefix,keyPrefix + ":loop"]) {
      if (tree.collapsed.has(key)) tree.toggle(key);
    }
    setRepeatingDrop(null);
  };
  const setRowValue = (path:string, value:any, occurrenceId?:string) => {
    if (!occurrenceId) {setValue(path,value);return;}
    const previous = ruleIndex.get(`${occurrenceId}:${path}`);
    const rule = value && typeof value === "object" && value.$rule
      ? {...value,operator:value.$rule} : {source:value,operator:"direct",select:undefined,autoGenerated:undefined,omitMissing:undefined,xmlOrderAliases:undefined};
    const next = {...previous,...rule,target:path,occurrenceId};
    if (next.operator !== "for-each" && next.operator !== "for-each-group") {delete next.mapChildren; delete next.smartMatch; delete next.itemExpression; delete next.sortBy; delete next.sortOrder; delete next.loopVariables;}
    if (next.operator === "copy-of") delete next.select;
    set(activityMappingsFromRules(previous ? rules.map(item => item === previous ? next : item) : [...rules,next]));
  };
  const patchLoop = (row:MappingTreeRow, patch:any) => {
    const path = row.field.path, previous = row.rule;
    if ((previous?.mapChildren || row.duplicateRoot) && previous?.operator !== "for-each-group" && ("source" in patch || "select" in patch)) {
      set(mapActivityRepeatingDrop(schemaRows,mappings,path,patch.select || patch.source || "",mappingSources,previous.smartMatch ? "smart-map" : "for-each",row.occurrenceId));
    } else setRowValue(path,{...(row.occurrenceId ? previous : mappings[path]),$rule:previous.operator,...patch},row.occurrenceId);
  };
  const deleteRule = (path:string, occurrenceId?:string, duplicateRoot?:boolean) => {
    set(activityMappingsFromRules(removeMappingSubtree(rules,path,occurrenceId,duplicateRoot)));
  };
  const duplicateRow = (path:string, occurrenceId?:string) => {
    const field = schemaRows.find(item => item.path === path);
    if (!field?.repeating) return;
    set(activityMappingsFromRules([...rules,emptyRepeatOccurrence(path,field.type,`occurrence-${newStudioId()}`,occurrenceId,
      ruleIndex.get(`${occurrenceId || "primary"}:${path}`))]));
  };
  const sourceScope = (row:MappingTreeRow) => {
    let path = row.field.path;
    const owner = row.duplicateRoot ? row.rule?.parentOccurrenceId : row.occurrenceId;
    while (path.includes(".")) {
      path = path.slice(0,path.lastIndexOf("."));
      const rule = ruleIndex.get(`${owner || "primary"}:${path}`);
      if (["for-each","for-each-group"].includes(rule?.operator)) return mappingSource(rule);
    }
  };
  const connectionMappings = useMemo(() => Object.fromEntries(displayRows.filter(row => row.rule && (row.kind === "loop" || row.kind === "field" && !row.loopKey))
    .map(row => [row.kind === "loop" ? row.key + ":source" : row.occurrenceId ? row.key : row.field.path, mappingReferences(row.rule.operator ? row.rule : row.rule.source, sourceScope(row))])), [displayRows, ruleIndex]); // eslint-disable-line react-hooks/exhaustive-deps
  const contentTypePicker = (path: string, label: string) => {
    const expression = mappings[path];
    let literal: string | undefined;
    if (typeof expression === "string") {
      try {
        const parsed = JSON.parse(expression);
        if (typeof parsed === "string") literal = parsed;
      } catch {
        const match = expression.match(/^'([^'\\]*)'$/);
        if (match) literal = match[1];
      }
    }
    return <HttpContentTypePicker label={label} value={literal ?? ""}
      mapped={literal === undefined && expression != null && expression !== ""}
      onChange={value => {
        if (value) setValue(path, JSON.stringify(value));
        else {
          const next = { ...mappings };
          delete next[path];
          set(next);
        }
      }}/>;
  };
  const addOccurrence = (path:string) => {
    const next={...mappings};
    const indices=Object.keys(next).filter(key=>key.startsWith(`${path}.`)).map(key=>key.slice(path.length+1).split('.')[0]).filter(key=>/^\d+$/.test(key)).map(Number);
    if(!indices.length) for(const key of Object.keys(next)) if(key.startsWith(`${path}.`)) {next[`${path}.0${key.slice(path.length)}`]=next[key];delete next[key];}
    const index=indices.length ? Math.max(...indices)+1 : Object.keys(next).some(key=>key.startsWith(`${path}.0`)) ? 1 : 0;
    next[`${path}.${index}`]='{}';set(next);
  };
  const removeOccurrence = (path:string) => set(Object.fromEntries(Object.entries(mappings).filter(([key])=>key!==path && !key.startsWith(`${path}.`))));
  const requestRows = requestTree;
  const wholeMapping = (rule: any) => rule && rule.enabled !== false && !rule.pending && (!rule.operator || rule.operator === "direct" || rule.operator === "copy-of") && mappingSource(rule);
  const mappedParent = (path: string) => {
    if (requestRows) return;
    while (path.includes(".")) {
      path = path.slice(0, path.lastIndexOf("."));
      if (wholeMapping(ruleIndex.get(`primary:${path}`))) return path;
    }
  };
  const copied = useMemo(() => {
    const result = new Map<string, {parent: string; expression?: string; missing?: boolean; fixed: boolean}>();
    const repeating = new Set(rows.filter(row => row.repeating).map(row => row.path));
    const inputFields = initialInputFields ?? sources.find((entry: ActivitySource) => entry.activity.type === "start")?.inputFields ?? [];
    for (const row of displayRows) {
      if (row.kind !== "field" || row.occurrenceId || row.rule) continue;
      const parent = mappedParent(row.field.path);
      if (!parent) continue;
      let fixed = repeating.has(parent);
      for (let path = row.field.path; !fixed && path.length > parent.length; path = path.slice(0, path.lastIndexOf("."))) fixed = path !== row.field.path && repeating.has(path);
      result.set(row.field.path, {parent, fixed, ...inheritedMapping(parent, mappingSource(ruleIndex.get(`primary:${parent}`)), row.field.path, sources, inputFields)});
    }
    return result;
  }, [displayRows, rows, ruleIndex, sources, initialInputFields]); // eslint-disable-line react-hooks/exhaustive-deps
  const copiedConnections = useMemo(() => Object.fromEntries([...copied].filter(([, value]) => value.expression && !value.missing)
    .map(([path, value]) => [path, value.expression!])), [copied]);
  const mapEachField = (row: MappingTreeRow) => {
    const path = row.field.path, source = mappingSource(row.rule);
    let planned;
    if (row.field.repeating) {
      const base = mapActivityRepeatingDrop(schemaRows,mappings,path,source,[],"for-each",row.occurrenceId);
      planned = mapComplexSubtree(schemaRows,activityMappingRules(base),path,source,mappingSources,row.occurrenceId);
    } else planned = mapComplexSubtree(rows,rules.filter(rule => rule !== row.rule),path,source,mappingSources,row.occurrenceId);
    if (planned.report.mapped) setPrecise(activityMappingsFromRules(planned.rules));
    setComplexDrop(planned.report);
    tree.reveal([...row.ancestors,row.key]);
  };

  return <><div ref={root} className={`activity-tab mapping-editor resizable-mapper visual-field-mapper ${expanded ? "expanded-input-workspace" : ""}`} onDropCapture={onDropCapture} style={{ "--source-width": `${resize.width}px` } as React.CSSProperties}>
    <MemoizedDataSourcePane taskInput={taskInput} properties={properties} sources={sources} initialInputFields={initialInputFields} runtimeVariables={runtimeVariables} mappingIterationPaths={iterationPaths} customFunctions={customFunctions} updateCustomFunctions={updateCustomFunctions}/><div className="source-splitter" title="Drag left or right to resize data sources" onPointerDown={resize.begin}/>
    <section><div className="contract-heading mapping-editor-heading"><SettingsTitle title="Activity input" icon={resourceIcon}/><MappingHistoryButtons history={history}/><ExactSourceButton mappings={mappings} sources={sources} apply={setPrecise}/>{!expanded && <button type="button" className="edit-input-mapping open-mapping-draft" onClick={openDialog}><Pencil/> Edit mappings</button>}</div>{before}
      {node.type === "xml" && node.config?.operation === "render" && <FormatCdataPicker fields={fields} expression={mappings["formatOptions.cdataElements"]} set={value => setValue("formatOptions.cdataElements", value)}/>}
      {displayRows.length > 0 && <InputTargetSearch query={targetSearch.query} search={targetSearch.search} count={targetSearch.count}
        collapseAll={() => tree.collapseAll(displayRows.filter(row => row.hasChildren).map(row => row.key))} expandAll={tree.expandAll}/>}
      <RemovedInputMappings targets={removedInputTargets} fields={rows} rules={rules} jumpKey={targetSearch.jumpKey} onRemove={rules => set(activityMappingsFromRules(rules))}/>
      <ComplexMappingNotice report={complexDrop} rules={rules} onField={targetSearch.search} onClose={() => setComplexDrop(null)}/>
      <div className="input-contract-tree"><header><Braces/><b>{node.name}</b></header>{targetSearch.rows.map(row => {
        if (!targetSearch.active && row.ancestors.some(key => tree.collapsed.has(key))) return null;
        const field = row.field;
        const mediaLabel = requestTree && field.path === "RestInputRequest.Headers.content-type"
          ? "Request content type"
          : requestTree && field.path === "RestInputRequest.Headers.accept"
            ? "Accept response type"
            : node.type === "http_response" && ["contentType","HTTPHeaders.Content-Type"].includes(field.path) ? "Response content type" : "";
        const showMenu = (event: React.MouseEvent) => { event.preventDefault(); setSelected(field.path); setContextMenu({x:event.clientX, y:event.clientY, path:field.path, label:field.label || field.name,
          occurrenceId:row.occurrenceId,duplicateRoot:row.duplicateRoot,required:field.required, defaultLoopSource:defaultGroupedLoopSource(row, displayRows), ...mappingChildOptions(row,displayRows,true),
          ...(row.kind === "field" ? {assist: () => setAssistKey(row.key)} : {})}); };
        if (row.kind !== "field") return <LoopMappingRow key={row.key} row={row} highlighted={targetSearch.jumpKey === row.key} collapsed={tree.collapsed.has(row.key)} toggle={tree.toggle} sources={sources}
          focusPaths={mappingFocusPaths(row, focusScopes, runtimeVariables)} onLoopDrop={event => offerDrop(row,event)} onContextMenu={showMenu} duplicate={field.repeating ? () => duplicateRow(field.path,row.occurrenceId) : undefined}
          patch={patch => patchLoop(row,patch)} remove={() => deleteRule(field.path,row.occurrenceId,row.duplicateRoot)}/>;
        const structural = field.group || isComplexSchemaType(field.validationType || field.type || ''), canMapStructure = structural && (field.group || field.repeating);
        const isCustomHeaders = ["RestInputRequest.CustomHeaders","DynamicHTTPHeaders.Headers"].includes(field.path);
        const isMimePart = /^RestInputRequest(?:\.mimeEnvelopeElement\.mimePart(?:\.\d+)?)*\.mimeEnvelopeElement\.mimePart$/.test(field.path);
        const isHeaderOccurrence = /^(?:RestInputRequest\.CustomHeaders|DynamicHTTPHeaders\.Headers|RestInputRequest(?:\.mimeEnvelopeElement\.mimePart(?:\.\d+)?)*\.mimeEnvelopeElement\.mimePart)\.\d+$/.test(field.path);
        const addLabel = isCustomHeaders ? "Add header" : `Add ${field.name}`;
        const copy = row.rule?.operator === "copy-of";
        const rowValue = row.occurrenceId ? row.rule : mappings[field.path];
        const inherited = row.occurrenceId ? undefined : copied.get(field.path), parent = inherited?.parent;
        const wholeCopy = !copy && row.hasChildren && !row.loopKey && !row.duplicateRoot && !!wholeMapping(row.rule) && !requestTree;
        const origin = row.kind === "field" && row.rule ? mappingOrigin(row.rule.operator ? row.rule : row.rule.source, sources, taskInput, sourceScope(row)) : "";
        const change = (value:any) => {
          if (row.duplicateRoot && !value) {
            patchLoop(row,{source:"",select:undefined});
          } else if (row.duplicateRoot && ["for-each","for-each-group"].includes(row.rule?.operator)) patchLoop(row,{source:value,select:value});
          else if (value === "" && (copy || !row.occurrenceId && mappedParent(field.path))) deleteRule(field.path,row.occurrenceId);
          else setRowValue(field.path,copy && value ? {$rule:"copy-of",source:value} : value,row.occurrenceId);
        };
        const applyAssist = (next: AssistChange) => {
          if (next.kind === "clear") deleteRule(field.path,row.occurrenceId,row.duplicateRoot);
          else if (next.kind === "constant") change(typeof next.value === "string" ? JSON.stringify(next.value) : next.value);
          else if (next.kind === "rule") setRowValue(field.path,next.value,row.occurrenceId);
          else if (next.kind === "structure") {
            const planned = mapComplexSubtree(rows,rules,field.path,next.source,mappingSources,row.occurrenceId);
            if (planned.report.mapped || planned.report.orderBindings) set(activityMappingsFromRules(planned.rules));
            setComplexDrop(planned.report); tree.reveal([...row.ancestors,row.key]);
          } else if (!row.occurrenceId && rowValue && typeof rowValue === "object") setValue(field.path,next.value);
          else change(next.value);
        };
        const assistable = !(requestTree && (isCustomHeaders || isHeaderOccurrence)) && !parent;
        const binding = inherited?.fixed && inherited.expression ? <div className="mapping-binding compact-mapping-binding inherited-binding"><code title={`Copied with ${parent}`}>{inherited.expression}</code></div> : <MappingBinding inherited={!!inherited?.expression && !inherited.missing} onAssist={assistable ? openAssist : undefined} assistId={row.key} structural={structural} sourceScope={sourceScope(row)} expression={copy || row.occurrenceId && !["if","choose","when-otherwise"].includes(row.rule?.operator) ? mappingSource(rowValue) : rowValue ?? (inherited?.missing ? "" : inherited?.expression) ?? ""}
          fieldType={field.type} fieldLabel={`${field.label || field.name}${cardinalitySymbol(field)}`}
          validationType={field.validationType || field.type} sources={sources} extraPaths={[...initialInputPaths, ...runtimeVariables.map((variable:any) => `vars.${variable.name}`), ...mappingFocusPaths(row, focusScopes, runtimeVariables)]} onChange={change}/>;
        return <React.Fragment key={row.key}><div tabIndex={-1} data-input-row={row.key} data-input-jump={targetSearch.jumpKey === row.key || undefined} data-target={row.loopKey || (structural && !canMapStructure) ? undefined : row.occurrenceId ? row.key : field.path} className={`input-tree-row${row.occurrenceId ? " mapping-duplicate-row" : ""} ${row.duplicateRoot ? "mapping-duplicate-root" : ""} ${structural ? "structural-row" : ""} ${selected === field.path ? "selected" : ""}`} style={{"--target-depth":row.depth + 1} as React.CSSProperties} onClick={() => setSelected(field.path)} onContextMenu={showMenu} onDragOver={event => {event.preventDefault();event.dataTransfer.dropEffect="copy";}} onDrop={event => {
          event.preventDefault();event.stopPropagation();const value=event.dataTransfer.getData("expression");if(!value)return;
          if (isIterationSource(value)) {
            if (row.loopKey || !mappingFocusPaths(row, focusScopes, runtimeVariables).includes(value)) return;
            if ((canMapStructure || field.repeating) && !row.duplicateRoot) {
              setRowValue(field.path, field.repeating ? {$rule:"copy-of",source:value} : value, row.occurrenceId);
              return;
            }
          }
          if (offerDrop(row,event)) return;
          if (field.group && event.dataTransfer.getData("sourceComplex") === "true") {
            const sameCardinality = !!field.repeating === (event.dataTransfer.getData("sourceRepeating") === "true");
            const planned = mapComplexSubtree(rows,rules,field.path,value,sameCardinality ? mappingSources : [],row.occurrenceId);
            if (planned.report.mapped || planned.report.orderBindings) set(activityMappingsFromRules(planned.rules));
            setComplexDrop(planned.report);
            tree.reveal([...row.ancestors,row.key]);
            return;
          }
          if(row.loopKey || row.duplicateRoot && row.rule?.operator !== "copy-of") patchLoop(row,{source:value,select:value});
          else if(!row.occurrenceId && canMapStructure && event.dataTransfer.getData("sourceRepeating")==="true") setValue(field.path,{$rule:"for-each",source:value,select:value});
          else change(value);
        }}>
          {row.hasChildren ? <TreeToggle path={row.key} label={field.name} collapsed={tree.collapsed.has(row.key)} toggle={tree.toggle}/> : <i className="tree-elbow"/>}
          <span className="target-tree-field"><b>{row.loopKey ? field.name : field.label || field.name}{copy || wholeCopy ? " - [Copy-Of]" : <sup className="cardinality-symbol">{cardinalitySymbol(field)}</sup>}</b><small>{field.type}{parent && !inherited?.missing && ` · Copied with ${parent}`}</small>{inherited?.missing && <small className="mapping-missing" title={`${parent} is copied whole, but its source has no ${field.name}. Map this field yourself.`}>Not in the source structure</small>}{origin && <small className="mapping-origin" title={origin}>From {origin}</small>}{wholeCopy && <button type="button" className="map-each-field" title="Replace this copy with one mapping per field, using for-each for repeating fields" onClick={event => {event.stopPropagation(); mapEachField(row);}}>Map each field</button>}{assistable && <MappingAssistTrigger label={field.label || field.name} open={assistKey === row.key} onToggle={() => { setSelected(field.path); setAssistKey(assistKey === row.key ? null : row.key); }}/>}{row.duplicateRoot && <button type="button" className="remove-duplicate-mapping" aria-label={`Delete duplicate ${field.name}`} onClick={event => {event.stopPropagation(); deleteRule(field.path,row.occurrenceId,true);}}>×</button>}
          {!row.occurrenceId && requestTree && (isCustomHeaders || isMimePart) && !mappings[field.path] && <button type="button" className={isCustomHeaders ? "add-custom-header" : undefined} aria-label={addLabel} title={addLabel} onClick={event=>{event.stopPropagation();addOccurrence(field.path);}}><Plus/>{isCustomHeaders && addLabel}</button>}
          {requestTree && isHeaderOccurrence && <button type="button" aria-label={`Remove ${field.label}`} title={`Remove ${field.label}`} onClick={event=>{event.stopPropagation();removeOccurrence(field.path);}}><X/></button>}
          </span>
          {row.loopKey || (requestTree && isHeaderOccurrence) || (row.hasChildren && !rowValue && !inherited) ? <span/> : mediaLabel
            ? <div className="input-media-type-controls">{contentTypePicker(field.path, mediaLabel)}{binding}</div>
            : binding}
        </div>{assistKey === row.key && <MappingAssistPanel label={field.label || field.name} type={field.type} repeating={!!field.repeating} structural={!!structural}
          required={field.required} duplicateRoot={row.duplicateRoot} value={rowValue} sources={assistSources} customFunctions={customFunctions} autoMapsChildren={false}
          paths={mappingCompletionPaths(sources, [...initialInputPaths, ...runtimeVariables.map((variable:any) => `vars.${variable.name}`), ...mappingFocusPaths(row, focusScopes, runtimeVariables)])}
          apply={applyAssist} onClose={() => setAssistKey(null)}/>}</React.Fragment>;
      })}</div>{!fields.length && <div className="contract-empty">No configurable input.</div>}
    </section><MappingConnections root={root} mappings={connectionMappings} inherited={copiedConnections} sources={sources} targetRows={targetSearch.rows} collapsed={tree.collapsed}/><MappingContextMenu menu={contextMenu} value={contextMenu ? (contextMenu.occurrenceId ? ruleIndex.get(`${contextMenu.occurrenceId}:${contextMenu.path}`) : mappings[contextMenu.path]) : null}
      canDelete={!!contextMenu && removeMappingSubtree(rules,contextMenu.path,contextMenu.occurrenceId,contextMenu.duplicateRoot).length < rules.length}
      canDuplicate={!!contextMenu && schemaRows.some(row => row.path === contextMenu.path && row.repeating)}
      duplicate={() => contextMenu && duplicateRow(contextMenu.path,contextMenu.occurrenceId)}
      close={() => setContextMenu(null)} change={(value: any) => contextMenu && setRowValue(contextMenu.path,value,contextMenu.occurrenceId)}
      addChild={(path:string, expression:string, custom:boolean) => {
        setRowValue(path,{$rule:'direct',source:expression,...(custom ? {customChild:true} : {})},contextMenu.occurrenceId);
        tree.reveal(contextMenu.revealKeys);
      }}
      remove={() => contextMenu && deleteRule(contextMenu.path,contextMenu.occurrenceId,contextMenu.duplicateRoot)}/>
  </div>{repeatingDrop && <RepeatingDropDialog drop={repeatingDrop} close={() => setRepeatingDrop(null)} finish={finishDrop}/>}{dialogOpen && <ExpandedInputMappingDialog title={`${node.name} · Input Mapping`} mappingCount={Object.keys(draftMappings).length} isDirty={() => JSON.stringify(draftMappings) !== JSON.stringify(mappings)} onClose={() => setDialogOpen(false)} onApply={() => {set(draftMappings);setDialogOpen(false);}}><InputEditor node={node} fields={fields} mappings={draftMappings} set={setDraftMappings} properties={properties} sources={sources} initialInputFields={initialInputFields} runtimeVariables={runtimeVariables} customFunctions={customFunctions} updateCustomFunctions={updateCustomFunctions} before={before} resourceIcon={resourceIcon} taskInput={taskInput} expanded/></ExpandedInputMappingDialog>}</>;
}

function FormatCdataPicker({ fields, expression, set }: { fields: DataField[]; expression: unknown; set: (value: string) => void }) {
  const [path, setPath] = useState("");
  const choices = fields.filter(field => !field.key.startsWith("formatOptions.") && !["value","byteEncoding","xmlString"].includes(field.key) && !field.label.startsWith("@"));
  if (!choices.length) return null;
  let selected: string[] | undefined = [];
  if (typeof expression === "string" && expression) {
    try {
      const literal = JSON.parse(expression.replace(/^__mina_constant__:/,""));
      selected = typeof literal === "string" ? literal.split(",").map(value => value.trim()).filter(Boolean) : Array.isArray(literal) ? literal : undefined;
    } catch { selected = undefined; }
  } else if (expression) selected = undefined;
  return <div className="contract-grid">
    <label>Add CDATA schema path
      <select value={path} onChange={event => setPath(event.target.value)} aria-label="Choose a CDATA element">
        <option value="">Select an element…</option>
        {choices.map(field => <option key={field.key} value={field.key}>{field.key}</option>)}
      </select>
    </label>
    <button type="button" disabled={!path || !selected} onClick={() => {
      set(JSON.stringify([...new Set([...(selected || []), path])].join(", "))); setPath("");
    }}>Add CDATA element</button>
  </div>;
}

export { transformSchemaFields };

type SchemaTreeField = { path: string; name: string; type: string; depth: number; repeating: boolean; required?: boolean; minOccurs?: string; maxOccurs?: string; xmlNamespace?: string; xmlName?: string; xmlChoices?: readonly XmlChoice[]; acceptsCustomChildren?: boolean };
function transformSchemaFields(config: any): SchemaTreeField[] {
  const text = config.targetSchemaText || JSON.stringify(config.targetSchema || {});
  try {
    const schema = mappingSchemaDefinition(JSON.parse(text)), fields = new Map<string, SchemaTreeField>();
    let remaining = 20000;
    const resolve = (node: any) => {
      const visited = new Set<string>();
      while (typeof node?.$ref === "string" && node.$ref.startsWith("#") && !visited.has(node.$ref) && visited.size < 32) {
        const { $ref: reference, ...annotations } = node;
        let pointer: string;
        try { pointer = decodeURIComponent(reference.slice(1)); }
        catch { break; }
        if (pointer && !pointer.startsWith("/")) break;
        let resolved: any = schema;
        for (const token of pointer ? pointer.slice(1).split("/") : []) {
          const key = token.replaceAll("~1", "/").replaceAll("~0", "~");
          if (/~(?![01])/.test(token) || !resolved || !Object.prototype.hasOwnProperty.call(resolved, key) ||
              (Array.isArray(resolved) && !/^(0|[1-9][0-9]*)$/.test(key))) {
            resolved = undefined;
            break;
          }
          resolved = resolved[key];
        }
        if (!resolved || typeof resolved !== "object" || Array.isArray(resolved)) break;
        visited.add(reference);
        node = { ...resolved, ...annotations };
      }
      return node;
    };
    const hasComposition = (node: any) => ["allOf", "oneOf", "anyOf"].some(key => Array.isArray(node?.[key]) && node[key].length);
    const walk = (raw: any, prefix = "", depth = 0, active: string[] = [], optional = false, layers = 0) => {
      if (layers > 64 || remaining-- <= 0 || raw?.$ref && active.includes(raw.$ref)) return;
      const node = resolve(raw), nextActive = raw?.$ref ? [...active, raw.$ref] : active;
      Object.entries(node?.properties || (node?.type || node?.$defs || node?.definitions || node?.$ref || hasComposition(node) ? {} : node || {})).forEach(([name, rawChild]: any) => {
        if (remaining-- <= 0) return;
        const child = resolve(rawChild), path = prefix ? `${prefix}.${name}` : name, repeating = child?.type === "array" || Array.isArray(child), rawItem = repeating ? child?.items || child?.[0] || {} : rawChild, item = resolve(rawItem);
        const scalarType = (value: any) => Array.isArray(value?.type) ? value.type.join("|") : value?.type || (value?.properties || hasComposition(value) ? "object" : value !== null && typeof value !== "object" ? typeof value : "any");
        const previous = fields.get(path);
        const required = previous?.required || !optional && Array.isArray(node?.required) && node.required.includes(name);
        const candidateType = repeating ? `${scalarType(item)}[]` : scalarType(child);
        const type = previous && previous.type !== candidateType ? "any" : candidateType;
        const acceptsCustomChildren = previous?.acceptsCustomChildren !== false && item?.additionalProperties !== false && item?.unevaluatedProperties !== false
          && !hasComposition(item) && ["object", "any"].includes(scalarType(item));
        fields.set(path, {path, name, type, depth, repeating: repeating || !!previous?.repeating, required, minOccurs: repeating ? String(child?.minItems ?? 0) : required ? "1" : "0", maxOccurs: child?.maxItems != null ? String(child.maxItems) : repeating ? "unbounded" : undefined, acceptsCustomChildren});
        if (item?.properties || hasComposition(item)) walk(rawItem, path, depth + 1, nextActive, optional, layers + 1);
      });
      for (const keyword of ["allOf", "oneOf", "anyOf"]) {
        if (Array.isArray(node?.[keyword])) {
          for (const branch of node[keyword]) walk(branch, prefix, depth, nextActive, optional || keyword !== "allOf", layers + 1);
        }
      }
    };
    walk(config.rootArrayItems ? resolve(schema)?.items : schema); return [...fields.values()];
  } catch {
    try {
      const document = new DOMParser().parseFromString(text, "application/xml");
      if (document.querySelector("parsererror")) return [];
      const local = (element: Element) => element.localName.toLowerCase();
      const scope = new Map<Document, string>(), globals = new Map<string, Element>(), roots: Element[] = [];
      const visited = new Set<string>();
      const assets = new Map<string, string | null>();
      const relative = (reference: string, base = "") => {
        const value = decodeURIComponent(reference.replaceAll("\\", "/"));
        if (/^(?:[a-z][\w+.-]*:|\/)|[?#\\]/i.test(value)) return "";
        const parts: string[] = [];
        for (const part of (base + value).split("/")) {
          if (part === "..") { if (!parts.length) return ""; parts.pop(); }
          else if (part && part !== ".") parts.push(part);
        }
        return parts.join("/");
      };
      if (Array.from(document.documentElement.children).some(el => ["import","include"].includes(local(el)))) {
        for (const asset of config.schemaDocuments || []) {
          const name = relative(asset.source_path || asset.name);
          if (name && /\.xsd$/i.test(name)) assets.set(name, assets.has(name) ? null : asset.content);
        }
      }
      const visit = (doc: Document, path: string, fallback = "", entry = true, depth = 0) => {
        if (depth > 32 || visited.size >= 128 || doc.documentElement.namespaceURI !== "http://www.w3.org/2001/XMLSchema") return;
        const ns = doc.documentElement.getAttribute("targetNamespace") || fallback;
        const token = `${path}\0${ns}`;
        if (visited.has(token)) return;
        visited.add(token); scope.set(doc, ns);
        const children = Array.from(doc.documentElement.children);
        for (const child of children) {
          const name = child.getAttribute("name");
          if (!name) continue;
          globals.set(`${ns}\0${local(child)}\0${name}`, child);
          if (entry && local(child) === "element") roots.push(child);
        }
        for (const child of children) {
          const include = local(child) === "include";
          if (!include && local(child) !== "import") continue;
          const location = child.getAttribute("schemaLocation"), target = include ? ns : child.getAttribute("namespace") || "";
          if (location) {
            const key = relative(location, path.slice(0,path.lastIndexOf("/") + 1));
            const body = assets.get(key);
            if (body) visit(new DOMParser().parseFromString(body,"application/xml"), key, target, entry && include, depth+1);
          } else if (!include) {
            const matches: [string, Document][] = [];
            for (const [key, body] of assets) if (body && key !== path) {
              const imported = new DOMParser().parseFromString(body,"application/xml");
              if ((imported.documentElement.getAttribute("targetNamespace") || "") === target) matches.push([key, imported]);
              if (matches.length > 1) break;
            }
            if (matches.length === 1) visit(matches[0][1],matches[0][0],target,false,depth+1);
          }
        }
      };
      visit(document, relative(config.schemaPath || "__inline__.xsd"));
      const resolve = (node: Element, kind: string, value: string | null) => {
        if (!value) return undefined;
        const segments = value.split(":"), name = segments.pop();
        const namespace = node.lookupNamespaceURI(segments[0] || null);
        const fallback = segments.length ? undefined : scope.get(node.ownerDocument);
        return globals.get(`${namespace || ""}\0${kind}\0${name}`) || (fallback ? globals.get(`${fallback}\0${kind}\0${name}`) : undefined);
      };
      type XsdMember = {node: Element; optional: boolean; maxOccurs: string; choices: readonly XmlChoice[]; orderGroup?: Element};
      let nextChoice = 0;
      const multiply = (a: string, b: string) => a === "0" || b === "0" ? "0" :
        a === "unbounded" || b === "unbounded" ? "unbounded" : String(Math.min(Number.MAX_SAFE_INTEGER, Number(a) * Number(b)));
      const declarations = (container: Element, kind: string, active: Element[] = [], optional = false, maximum = "1", choices: readonly XmlChoice[] = [], orderGroup?: Element): XsdMember[] => {
        if (active.includes(container) || active.length >= 64 || maximum === "0") return [];
        const id = local(container) === "choice" && maximum === "1" && (container.getAttribute("maxOccurs") || "1") === "1"
          ? ++nextChoice : 0;
        return Array.from(container.children).flatMap((child, arm) => {
          const branch = id ? [...choices, {id, arm}] : choices;
          const tag = local(child), max = child.getAttribute("maxOccurs") || "1";
          if (max === "0" || child.getAttribute("use") === "prohibited") return [];
          if (tag === kind) return [{node: child, optional, maxOccurs: multiply(maximum, max), choices: branch, orderGroup}];
          if (!["complextype", "complexcontent", "simplecontent", "sequence", "all", "choice", "group", "extension", "restriction", "attributegroup"].includes(tag)) return [];
          const base = tag === "extension" ? resolve(child,"complextype",child.getAttribute("base"))
            : ["group","attributegroup"].includes(tag) ? resolve(child,tag,child.getAttribute("ref")) : undefined;
          const childOptional = optional || tag === "choice" || child.getAttribute("minOccurs") === "0";
          const modelGroup = ["sequence", "all", "choice", "group"].includes(tag);
          const ordered = orderGroup ?? (modelGroup && max !== "1" ? child : undefined);
          const limit = multiply(maximum, max);
          const next = [...active, container];
          return [...(base ? declarations(base, kind, next, childOptional, limit, branch, ordered) : []),
            ...declarations(child, kind, next, childOptional, limit, branch, ordered)];
        });
      };
      const identity = (occurrence: Element, global = false) => {
        const kind = local(occurrence), ref = occurrence.getAttribute("ref");
        const declaration = resolve(occurrence, kind, ref) || occurrence;
        const qualified = global || !!ref || (occurrence.getAttribute("form") ||
          occurrence.ownerDocument.documentElement.getAttribute(kind + "FormDefault")) === "qualified";
        const namespace = qualified ? scope.get(declaration.ownerDocument) || "" : "";
        const name = declaration.getAttribute("name") || ref?.split(":").pop() || kind;
        return {declaration, namespace, name: (kind === "attribute" ? "@" : "") + name};
      };
      const keyFor = (name: string, namespace: string) =>
        (name.startsWith("@") ? "@" : "") + "Q~" + encodeURIComponent(namespace).replace(/[.!'()*~]/g, char => "%" + char.charCodeAt(0).toString(16).toUpperCase()) + "~" + name.replace(/^@/, "");
      const siblingKeys = (members: XsdMember[]) => {
        const namespaces = new Map<string, Set<string>>();
        for (const {node} of members) {
          const {name, namespace} = identity(node);
          const values = namespaces.get(name) ?? new Set<string>();
          values.add(namespace);
          namespaces.set(name, values);
        }
        return members.map(member => {
          const {name, namespace} = identity(member.node);
          return {...member, key: (namespaces.get(name)?.size ?? 0) > 1 ? keyFor(name, namespace) : name};
        });
      };
      const primitiveTextType = (node: Element, base: string, active: Element[] = []): string => {
        const simple = resolve(node,"simpletype",base);
        if (!simple) return base.split(":").pop() || "string";
        if (active.includes(simple) || active.length >= 32) return "string";
        const restriction = Array.from(simple.children).find(child => local(child) === "restriction");
        return restriction ? primitiveTextType(restriction,restriction.getAttribute("base") || "string",[...active,simple]) : "string";
      };
      const textType = (container: Element, active: Element[] = []): string | undefined => {
        if (active.includes(container) || active.length >= 32) return undefined;
        const wrapper = Array.from(container.children).find(child => local(child) === "simplecontent");
        const derivation = wrapper && Array.from(wrapper.children).find(child => ["extension","restriction"].includes(local(child)));
        if (!derivation) return undefined;
        const base = derivation.getAttribute("base") || "string";
        const complex = resolve(derivation,"complextype",base);
        return complex ? textType(complex,[...active,container]) : primitiveTextType(derivation,base);
      };
      const fields: SchemaTreeField[] = [];
      const walkElement = (occurrence: Element, prefix = "", depth = 0, active: Element[] = [],
                           optional = false, maxOccurs = "1", key?: string, choices: readonly XmlChoice[] = []) => {
        const {declaration: element, name, namespace} = identity(occurrence, depth === 0);
        const path = prefix ? prefix + "." + (key || name) : name;
        const label = key && key !== name ? name + " {" + (namespace || "no namespace") + "}" : name;
        const rawType = element.getAttribute("type") || "complex";
        const minOccurs = optional ? "0" : occurrence.getAttribute("minOccurs") || "1";
        const required = Number(minOccurs) > 0;
        const repeating = maxOccurs === "unbounded" || Number(maxOccurs) > 1;
        const simple = Array.from(element.children).find(child => local(child) === "simpletype");
        const restriction = simple && Array.from(simple.children).find(child => local(child) === "restriction");
        const baseType = primitiveTextType(restriction || element, restriction?.getAttribute("base") || rawType);
        const type = repeating ? baseType + "[]" : baseType;
        const ownField = {path, name: label, type, depth, repeating, required, minOccurs, maxOccurs, xmlName: name, xmlNamespace: namespace, xmlChoices: choices};
        fields.push(ownField);
        const inline = Array.from(element.children).find(child => local(child) === "complextype");
        const referenced = resolve(element, "complextype", rawType);
        const container = inline || referenced || element;
        if (depth >= 64 || active.includes(container) || fields.length >= 16000) return;
        const attributes = siblingKeys(declarations(container, "attribute"));
        for (const {node, key: attributeKey} of attributes) {
          const {declaration, name: attributeName, namespace: attributeNamespace} = identity(node);
          const required = node.getAttribute("use") === "required";
          fields.push({path: path + "." + attributeKey, name: attributeKey === attributeName ? attributeName :
            attributeName + " {" + (attributeNamespace || "no namespace") + "}",
            type: primitiveTextType(declaration, declaration.getAttribute("type") || "string"), depth: depth+1,
            repeating: false, required, minOccurs: required ? "1" : "0", maxOccurs: "1",
            xmlName: attributeName, xmlNamespace: attributeNamespace, xmlChoices: choices});
        }
        const text = textType(container);
        if (text) {
          if (attributes.length) fields.push({path:`${path}.#text`,name:'#text',type:text,depth:depth+1,repeating:false,required:true,minOccurs:'1',maxOccurs:'1'});
          else ownField.type = repeating ? `${text}[]` : text;
        }
        const groups = new Map<Element, Set<string>>();
        for (const child of siblingKeys(declarations(container, "element", [], false, "1", choices))) {
          if (child.orderGroup) {
            const keys = groups.get(child.orderGroup) ?? new Set<string>();
            keys.add(child.key);
            groups.set(child.orderGroup, keys);
          }
          walkElement(child.node, path, depth + 1, [...active, container], child.optional, child.maxOccurs, child.key, child.choices);
        }
        if ([...groups.values()].some(keys => keys.size > 1)) fields.push({
          path: path + "." + XML_ORDER_FIELD, name: "XML child order", type: "string[]", depth: depth + 1,
          repeating: true, required: false, minOccurs: "0", maxOccurs: "unbounded",
        });
      };
      const selected = document.documentElement.getAttributeNS("urn:mina:schema-selection","element");
      const entries = selected ? roots.filter(element => `{${scope.get(element.ownerDocument) || ""}}${element.getAttribute("name")}` === selected) : roots.slice(0,1);
      entries.forEach((element) => walkElement(element));
      return fields;
    } catch { return []; }
  }
}
const xpathTemplates = [
  { name: "string", args: ["value"], version: 1 },
  { name: "normalize-space", args: ["value"], version: 1 },
  { name: "concat", args: ["first string", "second string"], version: 1 },
  { name: "contains", args: ["text", "search text"], version: 1 },
  { name: "substring", args: ["text", "start", "length"], version: 1 },
  { name: "sum", args: ["numbers"], version: 1 },
  { name: "count", args: ["items"], version: 1 },
  { name: "upper-case", args: ["value"], version: 2 },
  { name: "lower-case", args: ["value"], version: 2 },
  { name: "string-join", args: ["items", "separator"], version: 2 },
  { name: "exists", args: ["items"], version: 2 },
  { name: "xs:integer", args: ["value"], version: 2 },
  { name: "xs:decimal", args: ["value"], version: 2 },
  { name: "xs:boolean", args: ["value"], version: 2 },
];

const XSD_NAMESPACE = "http://www.w3.org/2001/XMLSchema";
function coercionXsd(schema: unknown) {
  if (typeof schema !== "string" || !schema.trimStart().startsWith("<")) return;
  const document = new DOMParser().parseFromString(schema, "application/xml");
  if (document.documentElement.namespaceURI === XSD_NAMESPACE) return document;
}

function sourceCoercionFields(rule: any): SchemaTreeField[] {
  const xml = coercionXsd(rule.schema);
  let schema = rule.schema;
  if (xml && rule.type) {
    const elements = Array.from(xml.documentElement.children).filter(node => node.namespaceURI === XSD_NAMESPACE && node.localName === "element");
    const namespace = xml.documentElement.getAttribute("targetNamespace");
    const prefix = "minaCoercionType";
    if (namespace) xml.documentElement.setAttributeNS("http://www.w3.org/2000/xmlns/", "xmlns:" + prefix, namespace);
    for (const element of elements) {
      for (const child of Array.from(element.children)) if (child.localName === "complexType" || child.localName === "simpleType") child.remove();
      element.setAttribute("type", namespace ? prefix + ":" + rule.type : rule.type);
    }
    schema = new XMLSerializer().serializeToString(xml);
  }
  const fields = transformSchemaFields(typeof schema === "string" ? {targetSchemaText:schema} : {targetSchema:schema});
  return xml ? fields.filter(field => field.depth > 0).map(field => ({ ...field,
    depth:field.depth - 1, path:field.path.slice(field.path.indexOf(".") + 1) })) : fields;
}

function MapperCoercionEditor({ values, schemas, sources, sourcePaths, mappings, update }: {
  values: any; schemas: any[]; sources: ActivitySource[]; sourcePaths: string[]; mappings: any[]; update: (next:any)=>void;
}) {
  const [name, setName] = useState(""), [path, setPath] = useState(""), [range, setRange] = useState("?");
  const [schemaId, setSchemaId] = useState(""), [schema, setSchema] = useState(""), [type, setType] = useState("");
  const [message, setMessage] = useState("");
  const [editing, setEditing] = useState("");
  const pathList = useId();
  const availablePaths = [...new Set(["input", "last", ...sourcePaths, ...sources.flatMap(({activity, fields}) => {
    const reference = activityReferenceName(activity.name);
    return [reference, ...fields.map(field => reference + "." + field.key)];
  })])];
  const document = useMemo(() => coercionXsd(schema), [schema]);
  const types = document ? Array.from(document.documentElement.children).filter(node => node.namespaceURI === XSD_NAMESPACE && node.localName === "complexType")
    .map(node => node.getAttribute("name")).filter(Boolean) : [];
  const save = () => {
    const alias = name.trim(), source = path.trim().replace(/^\$\{(.+)\}$/, "$1");
    if (!/^[A-Za-z_][\w-]*$/.test(alias)) {
      setMessage("Start the view name with a letter or underscore. Use letters, numbers, underscores, or hyphens."); return;
    }
    if (!/^[\w@#-]+(?:\[\d+\]|\.[\w@#-]+)*$/.test(source) || /^coerced(?:\.|\[|$)/.test(source)) {
      setMessage("Choose an original source such as input.orders, last, or an upstream activity output."); return;
    }
    if (!editing && Object.prototype.hasOwnProperty.call(values, alias)) {
      setMessage("That view name already exists. Select it below to edit it."); return;
    }
    if (schema.trim() && !document) {
      try {
        const contract = JSON.parse(schema);
        if (!contract || typeof contract !== "object" || Array.isArray(contract) || !Object.keys(contract).length) throw new Error();
      } catch {setMessage("Choose an XSD or enter a JSON Schema object.");return;}
    }
    const asset = schemas.find(item => item.id === schemaId);
    const schemaPath = asset?.source_path || asset?.name;
    const head = source.split(/[.\[]/, 1)[0];
    const upstream = !["input", "last", "activities", "vars", "properties", "context", "tasks"].includes(head)
      && sources.find(item => activityReferenceName(item.activity.name) === head);
    const runtimePath = upstream ? `activities.${upstream.activity.id}.output${source.slice(head.length)}` : source;
    update({...values, [alias]:{path:runtimePath, cardinality:range, ...(schema.trim() ? {schema} : {}), ...(type ? {type} : {}),
      ...(asset ? {schemaId, schemaPath} : {})}});
    setEditing(alias);
    setMessage(`Saved ${alias}. Drag it from the Data pane onto a target. Use Map & Test to check it with sample data.`);
  };
  const reset = () => { setEditing(""); setName(""); setPath(""); setRange("?"); setSchemaId(""); setSchema(""); setType(""); setMessage(""); };
  const remove = (alias: string) => {
    const reference = new RegExp(`(?:^|[^\\w.-])coerced\\.${alias.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w-])`);
    if (mappings.some(rule => reference.test(JSON.stringify([rule.source, rule.select, rule.condition, rule.whens, rule.otherwise, rule.groupBy])))) {
      setMessage(`Remove or change mappings that use ${alias} before deleting this view.`); return;
    }
    const next = {...values};
    delete next[alias];
    update(next);
    if (editing === alias) reset();
    setMessage(`Removed ${alias}.`);
  };
  return <details className="mapper-xpath-builder"><summary>Source views{Object.keys(values).length > 0 && ` (${Object.keys(values).length})`}</summary>
    <p className="mapper-input-tool-hint">Use a source view to treat a single value as a list, require a value, or validate items against a schema. The original data stays available.</p>
    <div className="transform-policy-grid">
    <label>Source view name<input value={name} readOnly={!!editing} onChange={event=>setName(event.target.value)}/></label>
    <label>Original source path<input placeholder="Choose, drop, or type a path" list={pathList} value={path} onChange={event=>setPath(event.target.value)}
      onDragOver={event=>{if (event.dataTransfer.types.includes("expression")) event.preventDefault();}}
      onDrop={event=>{const expression=event.dataTransfer.getData("expression"); if (expression) { event.preventDefault(); setPath(expression.replace(/^\$\{(.+)\}$/, "$1")); }}}/>
      <datalist id={pathList}>{availablePaths.map(value=><option key={value} value={value}/>)}</datalist></label>
    <label>Expected occurrences<select value={range} onChange={event=>setRange(event.target.value)}>
      <option value="?">Optional (0..1)</option><option value="1">Exactly one (1)</option>
      <option value="*">Repeating (0..unbounded)</option><option value="+">At least one (1..unbounded)</option>
    </select></label>
    <label>Coercion schema<select value={schemaId} onChange={event=>{
      const id = event.target.value;setSchemaId(id);setSchema(selectXsdStructure(schemas.find(asset=>asset.id===id)?.content || ""));setType("");
    }}><option value="">Inline or cardinality only</option>{schemas.filter((schema: any) => !isAvroSchemaAsset(schema)).map(asset=><option key={asset.id} value={asset.id}>{asset.name}</option>)}</select></label>
    <XsdStructurePicker label="Source view structure" text={schema} onChange={value=>{setSchema(value);setType("");}}/>
    {!schemaId && <label>Inline coercion contract<textarea value={schema} onChange={event=>{setSchema(event.target.value);setType("");}} spellCheck={false}/></label>}
    {!!types.length && <label>XSD complex type<select value={type} onChange={event=>setType(event.target.value)}>
      <option value="">Declared element type</option>{types.map(item=><option key={item}>{item}</option>)}
    </select></label>}
    <div className="mapper-input-tool-actions"><button type="button" onClick={save}>Save source view</button>
      {editing && <button type="button" onClick={reset}>New source view</button>}
    </div>
    {Object.entries(values).map(([alias, view]:[string,any])=><div className="mapper-input-tool-actions" key={alias}>
      <button type="button" aria-label={`Edit source view ${alias}`} onClick={()=>{setEditing(alias);setName(alias);setPath(view.path);setRange(view.cardinality || "?");setSchemaId(schemas.some(asset=>asset.id===view.schemaId) ? view.schemaId : "");setSchema(typeof view.schema==="string" ? view.schema : view.schema ? JSON.stringify(view.schema) : "");setType(view.type || "");setMessage("");}}>{alias} ({view.cardinality || "?"})</button>
      <button type="button" aria-label={`Remove source view ${alias}`} onClick={()=>remove(alias)}>Remove</button>
    </div>)}
    {message && <output aria-live="polite">{message}</output>}
  </div></details>;
}

function xpathSamplePaths(sample: string) {
  let xml = sample.trim();
  if (!xml.startsWith("<")) {
    try {
      const envelope = JSON.parse(sample);
      xml = envelope?.xmlString || envelope?.xml || envelope?.content || envelope?.body || "";
    } catch { return []; }
  }
  if (typeof xml !== "string" || !xml || xml.length > 8 * 1024 * 1024 || /<!DOCTYPE/i.test(xml)) return [];
  const document = new DOMParser().parseFromString(xml, "application/xml");
  if (document.querySelector("parsererror")) return [];
  const literal = (value: string) => !value.includes("'") ? `'${value}'`
    : !value.includes('"') ? `"${value}"` : `concat(${value.split("'").map(piece => `'${piece}'`).join(`, "'", `)})`;
  const fields = new Map<string, string>();
  const stack: {node: Element; path: string; label: string}[] = [{ node: document.documentElement, path: "", label: "" }];
  let visited = 0;
  while (stack.length && visited++ < 2000 && fields.size < 250) {
    const {node, path, label} = stack.pop()!;
    const selector = (item: Element | Attr) => item.namespaceURI
      ? `*[local-name()=${literal(item.localName)} and namespace-uri()=${literal(item.namespaceURI)}]` : item.localName;
    const elementPath = `${path}/${selector(node)}`, elementLabel = `${label}/${node.nodeName}`;
    fields.set(elementPath, elementLabel);
    for (const attribute of Array.from(node.attributes).slice(0, 50)) {
      if (attribute.namespaceURI === "http://www.w3.org/2000/xmlns/") continue;
      fields.set(`${elementPath}/@${selector(attribute)}`, `${elementLabel}/@${attribute.name}`);
    }
    for (const child of Array.from(node.children).slice(0, 250).reverse()) {
      stack.push({node: child, path: elementPath, label: elementLabel});
    }
  }
  return [...fields].map(([path, label]) => ({path, label}));
}

function MapperXPathBuilder({ config, target, targetType, savedSource, apply }: { config: any; target: string; targetType?: string; savedSource?: string; apply?: (source: string) => void }) {
  const [formula, setFormula] = useState("");
  const [sample, setSample] = useState(() => typeof config.sampleInput === "string" ? config.sampleInput : config.sampleInput === undefined ? "" : JSON.stringify(config.sampleInput, null, 2));
  const [diagnostic, setDiagnostic] = useState("");
  const [testing, setTesting] = useState(false);
  const [functionName, setFunctionName] = useState("");
  const [argumentsByIndex, setArguments] = useState<string[]>([]);
  const [fieldPath, setFieldPath] = useState("");
  const [open, setOpen] = useState(false);
  const [palette, setPalette] = useState<{version:string; functions:Array<{name:string;args:string[];category:string;signature:string;description:string}>}>();
  const [functionFilter, setFunctionFilter] = useState("");
  const [migration, setMigration] = useState<{key:string; candidate?:string; message:string}>();
  const [expressionVersion,setExpressionVersion] = useState<string>();
  const savedPattern = /^xpath([12]?)\(("(?:\\.|[^"\\])*")\)$/s;
  const saved = typeof savedSource === "string" ? savedSource.match(savedPattern) : null;
  const version = expressionVersion || (saved?.[1] ? saved[1] + ".0" : config.xpathVersion || "1.0");
  useEffect(() => {
    // Parse inside the effect so it depends only on the saved source.
    const restored = typeof savedSource === "string" ? savedSource.match(/^xpath([12]?)\(("(?:\\.|[^"\\])*")\)$/s) : null;
    try {setFormula(restored ? JSON.parse(restored[2]) : "");}
    catch {setFormula("");}
    setDiagnostic("");setExpressionVersion(undefined);
  }, [savedSource, target]);
  useEffect(() => {
    if (!open) return;
    const request = new AbortController();
    fetch("/api/mapper/xpath/functions?version=" + version, {signal:request.signal})
      .then(response=>response.ok ? response.json() : null)
      .then(result=>{if (result && !request.signal.aborted) setPalette({version, functions:result.functions});})
      .catch(()=>{});
    return () => request.abort();
  }, [open, version]);
  const templates = xpathTemplates.filter(item => item.version <= Number(version));
  const entries = designerXPathFunctions(version,palette?.version===version ? palette?.functions : undefined);
  const preferred = new Map<string, number>();
  for (const item of entries) if (!preferred.has(item.name)) {
    preferred.set(item.name, templates.find(template=>template.name===item.name)?.args.length ?? item.args.length);
  }
  const functions = entries.map(item=>{
    const template=templates.find(template=>template.name===item.name && template.args.length===item.args.length);
    return {...item,args:template?.args || item.args,
      id:preferred.get(item.name)===item.args.length ? item.name : `${item.name}#${item.args.length}`};
  });
  const selectedFunction = functions.find(item => item.id === functionName);
  const [showFunctionHelp,setShowFunctionHelp] = useState(false);
  const helpEntry = selectedFunction && bundledXPathFunctions(version).find(entry =>
    entry.name === selectedFunction.name && entry.args.length === selectedFunction.args.length);
  const query = (functionFilter || "").trim().toLowerCase();
  const visibleFunctions = functions.filter(item=>item.id===functionName || !query ||
    `${item.name} ${item.category} ${item.signature || ""}`.toLowerCase().includes(query));
  const fields = useMemo(() => xpathSamplePaths(sample), [sample]);
  const setArgument = (index: number, value: string) => setArguments(previous => previous.map((entry, current) => current === index ? value : entry));
  const setExpression = (value: string) => {setFormula(value); setDiagnostic("");};
  const insert = (value: string) => setExpression(formula ? `${formula} ${value}` : value);
  const castType = (targetType || "").replace(/\[\]$/, "").toLowerCase();
  const constructor = ({ string:"string", int:"int", integer:"integer", long:"long", decimal:"decimal",
    number:"decimal", double:"double", float:"float", boolean:"boolean", date:"date", datetime:"dateTime" } as Record<string,string>)[castType];
  const source = `xpath${expressionVersion ? version[0] : saved?.[1] || ""}(${JSON.stringify(formula.trim())})`;
  const preview = async (expression:string) => {
    const input = sample.trimStart().startsWith("<") ? sample : JSON.parse(sample);
    const response = await fetch("/api/mapper/test", {method:"POST", headers:{"content-type":"application/json"}, body:JSON.stringify({
      input, mappings:[{target:"value", source:expression}], options:{xpathVersion:version, xmlSource:config.xmlSource,
        xmlNamespaces:config.xmlNamespaces, xmlVariables:config.xmlVariables, sourceTypeOverrides:config.sourceTypeOverrides, validateOutput:false},
    })});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "XPath test failed");
    return result.output?.value ?? null;
  };
  const test = async () => {
    setTesting(true);
    try {
      setDiagnostic(JSON.stringify(await preview(source), null, 2));
    } catch (error) {
      setDiagnostic(error instanceof Error ? error.message : String(error));
    } finally { setTesting(false); }
  };
  const alternateVersion = version === "1.0" ? "2.0" : "1.0";
  const migrationKey = JSON.stringify([target, source, sample, version, config.xmlSource, config.xmlNamespaces, config.xmlVariables, config.sourceTypeOverrides]);
  const compareVersions = async () => {
    setTesting(true);
    try {
      const candidate = `xpath${alternateVersion[0]}(${JSON.stringify(formula.trim())})`;
      const [current, alternate] = await Promise.allSettled([preview(source), preview(candidate)]);
      if (alternate.status === "rejected") {
        setMigration({key:migrationKey, message:`XPath ${alternateVersion} could not run this expression. ${String(alternate.reason)}`});
      } else if (current.status === "fulfilled" && JSON.stringify(current.value) !== JSON.stringify(alternate.value)) {
        setMigration({key:migrationKey, message:"The XPath versions returned different results for this sample."});
      } else {
        setMigration({key:migrationKey, candidate, message:current.status === "fulfilled"
          ? "Both XPath versions returned the same result for this sample."
          : `XPath ${alternateVersion} passed this sample. The current version failed.`});
      }
    } finally {setTesting(false);}
  };
  return <details className="mapper-xpath-builder" onToggle={event=>setOpen(event.currentTarget.open)}><summary>XPath expression builder</summary>
    <p className="mapper-input-tool-hint">{apply ? <>Build or test an XML expression for <strong>{target}</strong>, then apply it to that mapping.</> : "Select an editable target field or a loop on the right to apply an XML expression."}</p>
    <div className="transform-policy-grid"><label>Expression XPath version<select aria-label="Expression XPath version" value={version} onChange={event=>{setExpressionVersion(event.target.value);setFunctionName("");setArguments([]);setDiagnostic("");}}><option>1.0</option><option>2.0</option></select></label>
    <label>XPath {version}<textarea value={formula} onChange={event => setExpression(event.target.value)}
      onDragOver={event => { if (event.dataTransfer.types.includes("application/x-mina-xpath")) event.preventDefault(); }}
      onDrop={event => {const path = event.dataTransfer.getData("application/x-mina-xpath"); if (path) {event.preventDefault(); insert(path);}}}
      placeholder="string(/orders/order[1]/@id)" spellCheck={false}/></label>
    <label>Sample XML or JSON envelope<textarea value={sample} onChange={event => {setSample(event.target.value); setDiagnostic("");}} placeholder={config.xmlSource ? "Match the configured XML source path" : "<orders><order id=\"1\"/></orders>"} spellCheck={false}/></label>
    <label>XPath result or error<textarea readOnly value={diagnostic} aria-live="polite"/></label>
    <button type="button" disabled={testing || !formula.trim() || !sample.trim()} onClick={test}>{testing ? "Testing…" : "Test XPath"}</button>
    <button type="button" disabled={!formula.trim() || !apply} onClick={() => apply?.(source)}>Apply to {target || "selected target"}</button>
    {!config.generatedXmlBinding && <button type="button" disabled={testing || !formula.trim() || !sample.trim()} onClick={compareVersions}>
      Check XPath {alternateVersion} quick fix</button>}
    {migration?.key === migrationKey && <div><output aria-live="polite">{migration.message}</output>
      {migration.candidate && apply && <button type="button" onClick={()=>apply(migration.candidate!)}>Apply XPath {alternateVersion} quick fix</button>}
    </div>}
    {version === "2.0" && constructor && <button type="button" disabled={!formula.trim()} onClick={() => setExpression(`xs:${constructor}(${formula.trim()})`)}>Cast XPath result to {constructor}</button>}
    <label>Filter XPath functions<input value={functionFilter || ""} onChange={event=>setFunctionFilter(event.target.value)}/></label>
    <label>XPath function · {functions.length} signatures<select value={selectedFunction?.id || ""} onChange={event => {
      const id = event.target.value;
      setFunctionName(id);
      setArguments(functions.find(item => item.id === id)?.args.map(() => "") || []);
    }}><option value="">Select a function</option>{[...new Set(visibleFunctions.map(item=>item.category))].map(category=>
      <optgroup key={category} label={category}>{visibleFunctions.filter(item=>item.category===category).map(item=>
        <option key={item.id} value={item.id}>{item.id===item.name ? item.name : `${item.name} (${item.args.length} arguments)`}</option>)}</optgroup>)}</select></label>
    {selectedFunction && <div className="mapper-xpath-arguments">
      <div onDoubleClick={()=>setShowFunctionHelp(true)}>
        {selectedFunction.description && <p>{selectedFunction.description}</p>}{selectedFunction.signature && <code>{selectedFunction.signature}</code>}
      </div>
      {helpEntry && <button type="button" onClick={()=>setShowFunctionHelp(true)}>Function help</button>}
      {showFunctionHelp && helpEntry && <XPathFunctionHelp entry={helpEntry} version={version} onClose={()=>setShowFunctionHelp(false)}/>}
      {selectedFunction.args.map((label, index) => <label key={label}>{label}<input value={argumentsByIndex[index] || ""}
        placeholder="Drop a field or enter XPath" onChange={event => setArgument(index, event.target.value)}
        onDragOver={event => {if (event.dataTransfer.types.includes("application/x-mina-xpath")) event.preventDefault();}}
        onDrop={event => {const path = event.dataTransfer.getData("application/x-mina-xpath"); if (path) {event.preventDefault(); setArgument(index, path);}}}/>
        <button type="button" disabled={!fieldPath} onClick={() => setArgument(index, fieldPath)}>Use selected field for {label}</button>
      </label>)}
      <button type="button" disabled={argumentsByIndex.some(argument => !argument.trim())}
        onClick={() => setExpression(`${selectedFunction.name}(${argumentsByIndex.join(", ")})`)}>Use function expression</button>
    </div>}
    <div className="mapper-xpath-fields"><b>Sample XML fields</b>
      {fields.length ? fields.map(({path, label}) => <button type="button" key={path} aria-pressed={fieldPath === path}
        draggable onClick={() => setFieldPath(path)} onDoubleClick={() => insert(path)}
        onDragStart={event => {event.dataTransfer.effectAllowed = "copy"; event.dataTransfer.setData("application/x-mina-xpath", path);}}>{label}</button>)
        : <small>Enter sample XML to select or drag fields into function arguments.</small>}
    </div>
  </div></details>;
}

type RepeatingDrop = { row: MappingTreeRow; source: string; label: string };

function RepeatingDropDialog({ drop, close, finish }: { drop: RepeatingDrop; close: () => void; finish: (mode: RepeatingDropMode) => void }) {
  const [choice, setChoice] = useState<RepeatingDropMode>("copy-of");
  const title = useId();
  const options: [RepeatingDropMode, string, string][] = [
    ["copy-of", `Make a copy of each "${drop.label}"`, "Copy the collection as it is, with one mapping for the whole structure."],
    ["smart-map", "SmartMap", "Match child paths, ignoring case, underscores, and hyphens where the match is unique."],
    ["for-each", `For each "${drop.label}", create a "${drop.row.field.name}"`, "Map children whose names match, ignoring case, and let you edit each binding."],
  ];
  return <ModalLayer className="modal-backdrop">
    <form className="runtime-modal rename-modal mapper-repeat-drop" role="dialog" aria-modal="true" aria-labelledby={title}
      onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); close(); } }}
      onSubmit={event => { event.preventDefault(); finish(choice); }}>
      <header><b id={title}>Drop on repeating component</b><button type="button" aria-label="Close mapping choices" onClick={close}>×</button></header>
      <main><p><code>{drop.source}</code> → <b>{drop.row.field.name}</b></p>
        {options.map(([mode, label, description]) => <label key={mode}>
          <input type="radio" name="repeating-drop-mode" checked={choice === mode} autoFocus={mode === "copy-of"} onChange={() => setChoice(mode)}/>
          <span><b>{label}</b><small>{description}</small></span>
        </label>)}
      </main>
      <footer><button type="button" onClick={close}>Cancel</button><button className="primary" type="submit">Finish</button></footer>
    </form>
  </ModalLayer>;
}

function mapperSourceSchemaFields(config: any, schemas: any[]) {
  const asset = (schemas.find(schema => schema.id === config.sourceSchemaId) ?? schemas.find(schema => schema.name === config.sourceSchemaId));
  return transformSchemaFields({targetSchemaText: asset ? selectedSchemaText(asset.content, config.sourceSchemaText) : config.sourceSchemaText,
    targetSchema: config.sourceSchema, schemaPath: asset?.source_path || asset?.name, schemaDocuments: schemas});
}

function TransformInputEditor({ config, properties, sources, schemas = [], setSourceCoercions, runtimeVariables = [], setMappings: commitMappings, saveInputDraft, customFunctions, updateCustomFunctions, expanded = false, before, actions, editorTitle = "DataCompose · Expanded Input Editor", inputTargetRequest, removedInputTargets, taskInput = "task input" }: any) {
  const sourcePaths = useMemo(() => mapperSourceSchemaFields(config, schemas).map(field => 'last.' + field.path),
    [config.sourceSchemaText,config.sourceSchema,config.sourceSchemaId,schemas]);
  properties = useMemo(() => Object.assign([...(properties || [])], { customFunctions, updateCustomFunctions }), [properties, customFunctions, updateCustomFunctions]);
  const fields = useMemo<SchemaTreeField[]>(() => mapperSchemaFields(config, schemas), [config.targetSchemaText, config.targetSchema, config.targetSchemaId, schemas]), resize = useSourcePaneWidth(expanded ? 360 : 280), tree = useTreeCollapse(), root = useRef<HTMLDivElement>(null), [selected, setSelected] = useState(fields[0]?.path || ""), [contextMenu, setContextMenu] = useState<any>(null), [dialogOpen, setDialogOpen] = useState(false), [draftMappings, setDraftMappings] = useState<any[]>([]), mappings = useMemo(() => dataComposeRuleList(config.mappings), [config.mappings]);
  const history = useMappingHistory(mappings, commitMappings), {set: setMappings, setPrecise, onDropCapture} = usePreciseDrops(history.set, sources), [assistKey, setAssistKey] = useState<string | null>(null);
  const openAssist = React.useCallback((key: string) => setAssistKey(key), []);
  const assistSources = useMemo(() => mappingAssistSources(sources, activityReferenceName, [
    {prefix: "input", fields: sources.find((entry: ActivitySource) => entry.activity.type === "start")?.inputFields ?? []},
    {prefix: "last", fields: mapperSourceSchemaFields(config, schemas).map(field => ({key: field.path, type: field.type, repeating: field.repeating}))},
  ]), [sources, config.sourceSchemaText, config.sourceSchema, config.sourceSchemaId, schemas]); // eslint-disable-line react-hooks/exhaustive-deps
  const [selectedConnectionsOnly, setSelectedConnectionsOnly] = useState(false);
  const [selectedOccurrence, setSelectedOccurrence] = useState<string>();
  const [repeatingDrop, setRepeatingDrop] = useState<RepeatingDrop | null>(null);
  const [complexDrop, setComplexDrop] = useState<ComplexDropReport | null>(null);
  const [draftSourceCoercions, setDraftSourceCoercions] = useState(config.sourceCoercions);
  const visualMapping = !config.xmlStylesheet && !config.generatedXmlBinding;
  const mappingSources = useMemo(() => [
    {prefix: "input", fields: sources.find((entry: ActivitySource) => entry.activity.type === "start")?.inputFields ?? []},
    ...Object.entries(config.sourceCoercions || {}).map(([name, value]) => ({
      prefix: "coerced." + name, fields: sourceCoercionFields(value).map(field => ({...field, key:field.path})),
    })),
    ...runtimeVariables.filter((variable: any) => variable.fields?.length).map((variable: any) => ({prefix: "vars." + variable.name, fields: variable.fields})),
    ...sources.map((entry:any) => ({...entry, reference:activityReferenceName(entry.activity.name)})),
  ], [sources, config.sourceCoercions, runtimeVariables]);
  const loopScopes = useMemo(() => new Map(mappings.filter((rule:any) => ['for-each','for-each-group'].includes(rule.operator)).map((rule:any) => [`${rule.occurrenceId || 'primary'}:${rule.target}`, rule.select || rule.source])), [mappings]);
  const sourceScopeFor = (row:MappingTreeRow):string | undefined => {
    let path=row.field.path;
    while(path.includes('.')) { path=path.slice(0,path.lastIndexOf('.')); const scope=loopScopes.get(`${row.occurrenceId || 'primary'}:${path}`); if (typeof scope==='string' && scope !== 'current-group()') return scope; }
  };
  const structuralPaths = useMemo(() => {
    const parents = new Set<string>();
    for (const field of fields) { let path = field.path; while (path.includes('.')) { path = path.slice(0,path.lastIndexOf('.')); parents.add(path); } }
    return parents;
  }, [fields]);
  const mapTo = (target: string, source: any, sourceRepeating = false) => {
    if (typeof source === "string" && source.startsWith("__mina_constant__:")) {
      try { mapConstant(target, JSON.parse(source.slice(20))); } catch { /* Ignore malformed drag data. */ }
      return;
    }
    const targetField = fields.find((field) => field.path === target), explicitlyIndexed = typeof source === "string" && /\[\d+\]/.test(source);
    const targetIsComplex = !!targetField && (structuralPaths.has(targetField.path) || isComplexSchemaType(targetField.type));
    if (targetIsComplex && !targetField?.repeating) return;
    const repeat = !!targetField?.repeating && sourceRepeating && !explicitlyIndexed;
    const next = mappings.filter((rule: any) => !(rule.target === target && !rule.occurrenceId));
    next.push({ target, source, ...(mappings.some(rule => rule.target === target && !rule.occurrenceId && rule.customChild) ? {customChild:true} : {}), targetType: targetField?.type || "any", ...(repeat ? { select: source, operator: "for-each" } : {}), functions: [], enabled: true });
    setMappings(repeat ? autoMapLoopChildren(fields, next, target, source, mappingSources) : next);
  };
  const mapConstant = (target: string, constant: any) => {
    const prev = mappings.find(rule => rule.target === target && !rule.occurrenceId);
    setMappings([...mappings.filter(rule => rule !== prev), {target, constant, ...(prev?.customChild ? {customChild:true} : {}),
      targetType:fields.find(field => field.path === target)?.type || "any", functions:[], enabled:true}]);
  };
  const duplicateOccurrence = (target: string, selectedOccurrence?: string) => {
    const field = fields.find(field => field.path === target);
    if (!field?.repeating) return;
    const selectedRule = mappings.find((rule: any) => rule.target === target && rule.occurrenceId === selectedOccurrence);
    const occurrenceId = `occurrence-${newStudioId()}`;
    setMappings([...mappings, emptyRepeatOccurrence(target, field.type, occurrenceId, selectedOccurrence, selectedRule)]);
  };
  const removeOccurrence = (occurrenceId: string) => setMappings(removeRepeatOccurrence(mappings, occurrenceId));
  const displayRows = useMemo(() => mappingTreeRows(fields, mappings), [fields, mappings]);
  const focusScopes = useMemo(() => mappingLoopScopes(displayRows), [displayRows]);
  const iterationPaths = useMemo(() => mappingIterationPaths(displayRows, focusScopes, runtimeVariables), [displayRows, focusScopes, runtimeVariables]);
  const fieldCompletionPaths = (row: MappingTreeRow) => [...sourcePaths, ...runtimeVariables.map((variable:any) => `vars.${variable.name}`), ...mappingFocusPaths(row, focusScopes, runtimeVariables)];
  const selectRow = React.useCallback((row: MappingTreeRow) => { setSelected(row.field.path); setSelectedOccurrence(row.occurrenceId); }, []);
  const targetSearch = useInputTargetSearch(displayRows, root, inputTargetRequest, tree.reveal, selectRow);
  const updateRule = (target: string, occurrenceId: string | undefined, patch: any) => {
    const previous = mappings.find((item: any) => item.target === target && item.occurrenceId === occurrenceId);
    const next = {...previous, target, occurrenceId, targetType: fields.find(field => field.path === target)?.type || "any", functions: previous?.functions || [], enabled: true, ...(("source" in patch || "select" in patch) ? {autoGenerated: false, omitMissing: false, xmlOrderAliases: undefined} : {}), ...patch};
    const updated = previous ? mappings.map((item: any) => item === previous ? next : item) : [...mappings, next];
    setMappings(['for-each','for-each-group'].includes(next.operator) && ('source' in patch || 'select' in patch)
      ? autoMapLoopChildren(fields, updated, target, next.select || next.source, mappingSources, occurrenceId, next.smartMatch) : updated);
  };
  const connectionMappings = useMemo(() => {
    const loopKeys = new Map(displayRows.filter(row => row.kind === 'loop').map(row => [`${row.occurrenceId || 'primary'}:${row.field.path}`, `${row.key}:source`]));
    return Object.fromEntries(mappings.filter((rule:any) => rule.enabled !== false).map((rule:any) => {
      const key = `${rule.occurrenceId || 'primary'}:${rule.target}`;
      return [loopKeys.get(key) || key, mappingReferences(rule, sourceScopeFor({occurrenceId:rule.occurrenceId, field:{path:rule.target}} as MappingTreeRow))];
    }).filter(([, references]) => references.length));
  }, [mappings, displayRows]); // eslint-disable-line react-hooks/exhaustive-deps
  const visibleConnections = useMemo(() => {
    if (!selectedConnectionsOnly) return connectionMappings;
    const keys = new Set(displayRows.filter(row => row.field.path === selected && row.occurrenceId === selectedOccurrence)
      .map(row => row.kind === 'loop' ? `${row.key}:source` : row.key));
    return Object.fromEntries(Object.entries(connectionMappings).filter(([key]) => keys.has(key)));
  }, [connectionMappings, displayRows, selected, selectedOccurrence, selectedConnectionsOnly]);
  const contextValue = contextMenu ? mappings.find((item: any) => item.target === contextMenu.path && item.occurrenceId === contextMenu.occurrenceId) : null;
  const contextField = contextMenu ? fields.find((field) => field.path === contextMenu.path) : null;
  const selectedRule = mappings.find((rule: any) => rule.target === selected && rule.occurrenceId === selectedOccurrence);
  const selectedField = fields.find(field => field.path === selected);
  const selectedLoop = ["for-each", "for-each-group"].includes(selectedRule?.operator);
  const canApplyXPath = selectedField && selectedRule?.operator !== "choose" &&
    (selectedLoop || selectedField.repeating || !(structuralPaths.has(selected) || isComplexSchemaType(selectedField.type)));

  const openDialog = () => {
    setDraftMappings(structuredClone(mappings));
    setDraftSourceCoercions(config.sourceCoercions);
    setDialogOpen(true);
  };
  const offerRepeatingDrop = (row: MappingTreeRow, event: React.DragEvent) => {
    const source = event.dataTransfer.getData("expression");
    if (!source || !row.field.repeating ||
        !(structuralPaths.has(row.field.path) || isComplexSchemaType(row.field.type)) ||
        event.dataTransfer.getData("sourceRepeating") !== "true" ||
        event.dataTransfer.getData("sourceComplex") !== "true" || /\[\d+\]/.test(source)) return false;
    selectRow(row);
    setRepeatingDrop({row, source, label:event.dataTransfer.getData("sourceLabel") || source});
    return true;
  };
  const finishRepeatingDrop = (mode: RepeatingDropMode) => {
    if (!repeatingDrop) return;
    const {row, source} = repeatingDrop;
    const base = mapRepeatingDrop(fields, mappings, row.field.path, source, [], mode, row.occurrenceId);
    if (mode === "copy-of") {
      setPrecise(base);
      setComplexDrop(null);
    } else {
      const planned = mapComplexSubtree(fields,base,row.field.path,source,mappingSources,row.occurrenceId,mode === "smart-map");
      setPrecise(planned.rules);
      setComplexDrop(planned.report);
    }
    const fieldKey = `${row.occurrenceId || "primary"}:${row.field.path}`;
    if (mode !== "copy-of") for (const key of [fieldKey, `${fieldKey}:loop`]) {
      if (key && tree.collapsed.has(key)) tree.toggle(key);
    }
    setRepeatingDrop(null);
  };
  return <><div ref={root} className={`activity-tab mapping-editor transform-input-editor resizable-mapper visual-field-mapper ${expanded ? "expanded-input-workspace" : ""}`} onDropCapture={onDropCapture} style={{ "--source-width": `${resize.width}px` } as React.CSSProperties}><MemoizedDataSourcePane taskInput={taskInput} properties={properties} sources={sources} runtimeVariables={runtimeVariables} mappingIterationPaths={iterationPaths} customFunctions={customFunctions} updateCustomFunctions={updateCustomFunctions} coercions={config.sourceCoercions} xpathFunctions/><div className="source-splitter" title="Drag left or right to resize data sources" onPointerDown={resize.begin}><span/></div><section><div className="contract-heading mapping-editor-heading"><SettingsTitle title="Target schema mapping" /><MappingHistoryButtons history={history}/><ExactSourceButton mappings={mappings} sources={sources} apply={setPrecise}/>{!expanded && <button type="button" className="edit-input-mapping open-mapping-draft" onClick={openDialog}><Pencil/> Edit mappings </button>}{actions}</div>{before}<InputTargetSearch query={targetSearch.query} search={targetSearch.search} count={targetSearch.count}
    collapseAll={() => tree.collapseAll(displayRows.filter(row => row.hasChildren).map(row => row.key))} expandAll={tree.expandAll}><label><input type="checkbox" checked={selectedConnectionsOnly} onChange={event => setSelectedConnectionsOnly(event.target.checked)}/> Selected connections only</label></InputTargetSearch>
    {visualMapping && setSourceCoercions && <MapperCoercionEditor values={config.sourceCoercions || {}} schemas={schemas} sources={sources} sourcePaths={sourcePaths} mappings={mappings} update={setSourceCoercions}/>}
    {visualMapping && <MapperXPathBuilder config={config} savedSource={selectedRule?.select || selectedRule?.source} target={selected} targetType={selectedField?.type}
      apply={canApplyXPath ? source => updateRule(selected,selectedOccurrence,{source,select:selectedLoop ? source : undefined,constant:undefined}) : undefined}/>}
    <RemovedInputMappings targets={removedInputTargets} fields={fields} rules={mappings} jumpKey={targetSearch.jumpKey} onRemove={setMappings}/>
    <ComplexMappingNotice report={complexDrop} rules={mappings} onField={targetSearch.search} onClose={() => setComplexDrop(null)}/>
    <div className="target-schema-tree">{targetSearch.rows.map(row => {
    if (!targetSearch.active && row.ancestors.some(key => tree.collapsed.has(key))) return null;
    const origin = row.kind === "field" && row.rule ? mappingOrigin(row.rule, sources, taskInput, sourceScopeFor(row)) : "";
    const steps = row.kind === "field" ? mappingSteps(row.rule) : "";
    const field = row.field, rule = row.rule, structural = structuralPaths.has(field.path) || isComplexSchemaType(field.type), canMapStructure = structural && (field.repeating || isIterationSource(rule?.source));
    const showMenu = (event: React.MouseEvent) => {
      event.preventDefault();
      selectRow(row);
      setContextMenu({x:event.clientX,y:event.clientY,path:field.path,label:field.name,required:field.required,
        occurrenceId:row.occurrenceId,duplicateRoot:row.duplicateRoot,defaultLoopSource:defaultGroupedLoopSource(row, displayRows),
        visualTools:visualMapping, ...(visualMapping ? mappingChildOptions(row,displayRows,!isXsdSchema(config.targetSchemaText || config.targetSchema)) : {}),
        ...(row.kind === "field" ? {assist: () => setAssistKey(row.key)} : {})});
    };
    if(row.kind !== "field") return <LoopMappingRow computedGrouping focusPaths={mappingFocusPaths(row, focusScopes, runtimeVariables)} key={row.key} row={row} highlighted={targetSearch.jumpKey === row.key} sources={sources} collapsed={tree.collapsed.has(row.key)} toggle={tree.toggle} patch={patch => updateRule(field.path,row.occurrenceId,patch)} duplicate={field.repeating ? () => duplicateOccurrence(field.path,row.occurrenceId) : undefined} onContextMenu={showMenu} onLoopDrop={event => offerRepeatingDrop(row,event)} remove={() => setMappings(removeMappingSubtree(mappings,field.path,row.occurrenceId,row.duplicateRoot))}/>;
    const change = (value: any, typed = false) => {
      // Typing changes the source only: the steps shown under the field stay, as in a duplicated row.
      if (typed && value && rule?.functions?.length && !rule.operator) {updateRule(field.path,row.occurrenceId,{source:value,select:undefined,constant:undefined});return;}
      if (rule?.operator === "copy-of" && value === "") {
        if (row.duplicateRoot) updateRule(field.path,row.occurrenceId,{operator:"for-each", source:"", select:undefined, constant:undefined});
        else setMappings(mappings.filter((item:any) => item !== rule));
        return;
      }
      if (!row.occurrenceId && rule?.operator !== "copy-of") {mapTo(field.path,value);return;}
      updateRule(field.path,row.occurrenceId,{source:value,constant:undefined,
        ...(["for-each","for-each-group"].includes(rule?.operator) ? {select:value || undefined} : {})});
    };
    const applyAssist = (next: AssistChange) => {
      if (next.kind === "clear") setMappings(removeMappingSubtree(mappings,field.path,row.occurrenceId,row.duplicateRoot));
      else if (next.kind === "constant") { if (row.occurrenceId) updateRule(field.path,row.occurrenceId,{constant:next.value,source:undefined,operator:undefined,$rule:undefined}); else mapConstant(field.path,next.value); }
      else if (next.kind === "rule") updateRule(field.path,row.occurrenceId,{...next.value,operator:next.value.$rule});
      else if (next.kind === "structure") {
        const planned = mapComplexSubtree(fields,mappings,field.path,next.source,mappingSources,row.occurrenceId);
        if (planned.report.mapped || planned.report.orderBindings) setMappings(planned.rules);
        setComplexDrop(planned.report); tree.reveal([...row.ancestors,row.key]);
      } else if (rule?.operator && rule.operator !== "copy-of") updateRule(field.path,row.occurrenceId,{operator:undefined,$rule:undefined,source:next.value,select:undefined,constant:undefined,condition:undefined,whens:undefined,otherwise:undefined,groupBy:undefined,sortBy:undefined,sortOrder:undefined});
      else change(next.value);
    };
    return <React.Fragment key={row.key}><div tabIndex={-1} data-input-row={row.key} data-input-jump={targetSearch.jumpKey === row.key || undefined} data-target={row.loopKey || (structural && !canMapStructure) ? undefined : row.key} className={`schema-tree-row${row.occurrenceId ? " mapping-duplicate-row" : ""} ${row.duplicateRoot ? "mapping-duplicate-root" : ""} ${structural ? "structural-row" : ""} ${selected === field.path ? "selected" : ""}`} style={{paddingLeft:12+row.depth*18}} onClick={() => selectRow(row)} onContextMenu={showMenu} onDragOver={event => {if(structural&&!canMapStructure&&!structuralPaths.has(field.path))return;event.preventDefault();event.dataTransfer.dropEffect="copy";}} onDrop={event => {event.preventDefault();event.stopPropagation();const value=event.dataTransfer.getData("expression");if(!value)return;const repeating = event.dataTransfer.getData("sourceRepeating") === "true";
      if (isIterationSource(value)) {
        if (row.loopKey || !mappingFocusPaths(row, focusScopes, runtimeVariables).includes(value)) return;
        if ((structural || field.repeating) && !row.duplicateRoot) {
          const type = field.type || "any";
          const targetType = field.repeating && !/array|\[\]/i.test(type) ? `${type}[]` : type;
          updateRule(field.path, row.occurrenceId, { operator:field.repeating ? "copy-of" : undefined, source:value, targetType, select:undefined, constant:undefined });
          return;
        }
      }
      if (offerRepeatingDrop(row,event)) return;
      if (structuralPaths.has(field.path) && event.dataTransfer.getData("sourceComplex") === "true") {
        const planned = mapComplexSubtree(fields,mappings,field.path,value,!!field.repeating === repeating ? mappingSources : [],row.occurrenceId);
        if (planned.report.mapped || planned.report.orderBindings) setMappings(planned.rules);
        setComplexDrop(planned.report);
        tree.reveal([...row.ancestors,row.key]);
        selectRow(row);
        return;
      }
      if(row.loopKey)updateRule(field.path,row.occurrenceId,{source:value,select:value});else if(row.occurrenceId)change(value);else mapTo(field.path,value,repeating);}}>
      {row.hasChildren ? <TreeToggle path={row.key} label={field.name} collapsed={tree.collapsed.has(row.key)} toggle={tree.toggle}/> : <span className="tree-node-dot"/>}
      <span className="tree-field"><b>{field.name}{rule?.operator === "copy-of" && rule.enabled !== false ? " - [Copy-Of]" : <sup className="cardinality-symbol">{cardinalitySymbol(field)}</sup>}{row.duplicateRoot && <button type="button" className="remove-duplicate-mapping" aria-label={`Delete duplicate ${field.name}`} title="Delete duplicate occurrence" onClick={event => {event.stopPropagation(); removeOccurrence(row.occurrenceId!);}}>×</button>}</b><small>{field.type} · {field.minOccurs || "1"}..{field.maxOccurs || "1"}</small>{origin && <small className="mapping-origin" title={origin}>From {origin}</small>}{steps && <small className="mapping-steps" title={`This mapping applies ${steps}`}><span>Applies {steps}</span><button type="button" aria-label={`Remove functions from ${field.name}`} title="Remove these functions" onClick={() => updateRule(field.path, row.occurrenceId, {functions: []})}>×</button></small>}{visualMapping && <MappingAssistTrigger label={field.name} open={assistKey === row.key} onToggle={() => { selectRow(row); setAssistKey(assistKey === row.key ? null : row.key); }}/>}</span>
      <span className={`mapping-connection ${rule ? "connected" : ""}`}><i/><ArrowRight/></span>
      {row.loopKey || (structural&&!canMapStructure) ? <span/> : <MappingBinding onAssist={visualMapping ? openAssist : undefined} assistId={row.key} extraPaths={fieldCompletionPaths(row)} sourceScope={sourceScopeFor(row)} structural={structural} expression={rule?.operator && rule.operator !== "copy-of" ? {...rule,$rule:rule.operator} : rule && rule.constant !== undefined ? (typeof rule.constant === "string" ? JSON.stringify(rule.constant) : rule.constant) : rule?.source ?? ""} fieldType={field.type} fieldLabel={`${field.name}${cardinalitySymbol(field)}`} sources={sources} onChange={(value: any) => value?.$rule ? updateRule(field.path,row.occurrenceId,{...value,operator:value.$rule}) : change(value,true)} onConstantChange={(value: any) => row.occurrenceId ? updateRule(field.path,row.occurrenceId,{constant:value,source:undefined}) : mapConstant(field.path,value)}/>}
    </div>{assistKey === row.key && <MappingAssistPanel label={field.name} type={field.type} repeating={!!field.repeating} structural={structural}
      required={field.required} duplicateRoot={row.duplicateRoot} value={rule} sources={assistSources} customFunctions={customFunctions || properties?.customFunctions}
      paths={mappingCompletionPaths(sources, fieldCompletionPaths(row))} apply={applyAssist} onClose={() => setAssistKey(null)}
      sample={typeof config.sampleInputText === "string" ? config.sampleInputText : config.sampleInput !== undefined ? JSON.stringify(config.sampleInput) : undefined}/>}</React.Fragment>;
  })}{!fields.length && <div className="contract-empty">Select a project XSD or enter a valid inline target schema on Configuration.</div>}</div></section><MappingConnections root={root} mappings={visibleConnections} sources={sources} targetRows={targetSearch.rows} collapsed={tree.collapsed}/><MappingContextMenu menu={contextMenu} value={contextValue} canDelete={!!contextMenu && removeMappingSubtree(mappings,contextMenu.path,contextMenu.occurrenceId,contextMenu.duplicateRoot).length < mappings.length} canDuplicate={!!contextField?.repeating} duplicate={() => contextMenu && duplicateOccurrence(contextMenu.path,contextMenu.occurrenceId)} close={() => setContextMenu(null)} change={(value: any) => contextMenu && updateRule(contextMenu.path,contextMenu.occurrenceId,value?.$rule ? {...value,operator:value.$rule} : {source:value,operator:undefined})}
      addChild={(path:string, expression:string, custom:boolean) => {
        updateRule(path,contextMenu.occurrenceId,{source:expression,...(custom ? {customChild:true} : {})});
        tree.reveal(contextMenu.revealKeys);
      }} remove={() => {if (!contextMenu) return; setMappings(removeMappingSubtree(mappings,contextMenu.path,contextMenu.occurrenceId,contextMenu.duplicateRoot));}}/></div>{repeatingDrop && <RepeatingDropDialog drop={repeatingDrop} close={() => setRepeatingDrop(null)} finish={finishRepeatingDrop}/>}{dialogOpen && <ExpandedInputMappingDialog title={editorTitle} mappingCount={draftMappings.length} isDirty={() => JSON.stringify(draftMappings) !== JSON.stringify(mappings) || JSON.stringify(draftSourceCoercions ?? null) !== JSON.stringify(config.sourceCoercions ?? null)} onClose={() => setDialogOpen(false)} onApply={() => {
    if (saveInputDraft) saveInputDraft(draftMappings, draftSourceCoercions);
    else setMappings(draftMappings);
    setDialogOpen(false);
  }}><TransformInputEditor config={{ ...config, mappings: draftMappings, sourceCoercions: draftSourceCoercions }} schemas={schemas} taskInput={taskInput} editorTitle={editorTitle} properties={properties} sources={sources} runtimeVariables={runtimeVariables} setMappings={setDraftMappings} setSourceCoercions={setSourceCoercions && setDraftSourceCoercions} customFunctions={customFunctions} updateCustomFunctions={updateCustomFunctions} expanded/></ExpandedInputMappingDialog>}</>;
}
function mapperSchemaFields(config: any, schemas: any[]) {
  const asset = (schemas.find(schema => schema.id === config.targetSchemaId) ?? schemas.find(schema => schema.name === config.targetSchemaId));
  return transformSchemaFields(asset ? {...config, targetSchemaText: selectedSchemaText(asset.content,config.targetSchemaText), schemaPath: asset.source_path || asset.name,
    schemaDocuments: schemas} : config);
}

function mapperOutputFields(config: any, schemas: any[] = []) {
  const fields = mapperSchemaFields(config, schemas);
  if ((config.xmlStylesheet || config.generatedXmlBinding || config.nativeXmlOutput) && !fields.some(field => field.path === "xmlString")) {
    fields.unshift({path:"xmlString", name:"xmlString", type:"string", depth:0, repeating:false, minOccurs:"1"});
  }
  if (config.nativeXmlOutput && config.includeStructuredDocument && !fields.some(field => field.path === "structuredDocument")) {
    // The runtime returns the mapped target object beside the XML text.
    const mapped = fields.filter(field => field.path !== "xmlString").map(field => ({...field, path:`structuredDocument.${field.path}`, depth:field.depth + 1}));
    fields.push({path:"structuredDocument", name:"structuredDocument", type:"object", depth:0, repeating:false, minOccurs:"1"}, ...mapped);
  }
  return fields;
}

function TransformOutputEditor({ config, schemas = [] }: any) {
  const fields = useMemo(() => mapperOutputFields(config, schemas), [config.targetSchemaText, config.targetSchema, config.targetSchemaId, config.xmlStylesheet, config.generatedXmlBinding, config.nativeXmlOutput, config.includeStructuredDocument, schemas]);
  const branches = useMemo(() => new Set(fields.filter(field => field.depth > 0).map(field => field.path.slice(0,field.path.lastIndexOf(".")))), [fields]);
  const tree = useTreeCollapse();
  return <div className="activity-tab output-editor"><div className="contract-heading"><SettingsTitle title="Transformer output structure" /></div><div className="output-schema-tree transform-output-schema">{fields.map((field) => { if (!tree.visible(field.path)) return null; const group = branches.has(field.path); return <div className={group ? "tree-parent-target" : ""} key={field.path} style={{ paddingLeft: 14 + field.depth * 18 }}>{group ? <TreeToggle path={field.path} label={field.name} collapsed={tree.collapsed.has(field.path)} toggle={tree.toggle}/> : <span className="tree-node-dot"/>}<code>{field.name}<sup className="cardinality-symbol">{cardinalitySymbol(field)}</sup></code><small>{field.type}</small></div>; })}{!fields.length && <div className="contract-empty">No target schema is configured.</div>}</div></div>;
}

export function mapperXmlSchemaDocuments(schemas: any[]) {
  return Object.fromEntries(schemas.map(asset => [asset.source_path || asset.name, asset.content]).filter(([path]) => /\.xsd$/i.test(path)));
}

function OutputEditor({ fields, config, set, before }: any) {
  const rows = dataTreeRows(fields);
  const tree = useTreeCollapse();
  return (
    <div className="activity-tab output-editor">
      <div className="contract-heading">
        <SettingsTitle
          title="Activity output schema"

        />
      </div>
      {before}
      <div className="output-options">
        <label>
          Output name
          <input
            value={config.outputName || ""}
            placeholder="ActivityOutput"
            onChange={(e) => set("outputName", e.target.value)}
          />
        </label>
        {!before && <label className="switch-row">
          <input
            type="checkbox"
            checked={config.validateOutput !== false}
            onChange={(e) => set("validateOutput", e.target.checked)}
          />{" "}
          Validate output schema
        </label>}
      </div>
      <div className="schema-table">
        <header>
          <b>Field</b>
          <b>Data type</b>
          <b>Cardinality</b>
        </header>
        {rows.map((field) => { if (!tree.visible(field.path)) return null; const group = field.group || hasTreeChildren(rows, field); return field.explicit ? (
          <div className={field.group ? "tree-parent-target" : ""} key={field.path} style={{ "--output-depth": field.depth } as React.CSSProperties}>
            <code>{group ? <TreeToggle path={field.path} label={field.label} collapsed={tree.collapsed.has(field.path)} toggle={tree.toggle}/> : <i className="tree-elbow"/>}{field.label}</code>
            <span>{field.type}</span>
            <span>{field.required ? "1" : "0..1"}</span>
          </div>
        ) : <div className="schema-tree-group" key={field.path} style={{ "--output-depth": field.depth } as React.CSSProperties}><code><TreeToggle path={field.path} label={field.label} collapsed={tree.collapsed.has(field.path)} toggle={tree.toggle}/><Braces/>{field.label}</code><span>object</span><span>group</span></div>; })}
      </div>
      {!fields.length && (
        <div className="contract-empty">No output schema is published.</div>
      )}
    </div>
  );
}
function AdvancedEditor({ node, value, properties, set }: any) {
  const [logPropertySearch, setLogPropertySearch] = useState("");
  const logPropertyPanel = useRef<HTMLDetailsElement>(null);
  const propertyRows = dataTreeRows(properties.filter((p: any) => p.key.startsWith("advanced.")).map((p: any) => d(p.key, p.key.split(".").pop() || p.key, p.data_type)));
  const propertyTree = useTreeCollapse();
  const operation = node.config?.operation || "";
  const outbound = supportsOutboundRetry(node.type, operation);
  const supportsCircuit = supportsActivityCircuit(node.type, operation);
  const defaults = {
      logPayload: "${properties.advanced.logPayload}",
      ...(outbound ? {
        retryEnabled: node.type === "basic" ? false : "${properties.advanced.retryEnabled}",
        retryCount: "${properties.advanced.retryCount}",
        retryIntervalSeconds: "${properties.advanced.retryIntervalSeconds}",
        retryBackoff: "fixed",
        retryMaxIntervalSeconds: "",
        retryMaxElapsedSeconds: 0,
        retryJitter: false,
        retryFaultTypes: "",
        retryRespectRetryAfter: properties.find((property: any) => property.key === "advanced.retryRespectRetryAfter")?.value ?? true,
      } : {}),
      ...(supportsCircuit ? activityCircuitDefaults : {}),
    },
    advanced = { ...defaults, ...value },
    change = (key: string, next: any) => set({ ...value, [key]: next }),
    mappedLogPropertyKey = String(advanced.logPayload).match(/^\$\{properties\.([^}]+)\}$/)?.[1] || "",
    mappedLogProperty = properties.find((property: any) => property.key === mappedLogPropertyKey),
    visibleLogProperties = properties.filter((property: any) => {
      const query = logPropertySearch.trim().toLowerCase();
      return !query || property.key.toLowerCase().includes(query) || String(property.value ?? "").toLowerCase().includes(query);
    });
  const suggestions = [
    "true",
    "false",
    ...properties.map((p: any) => "${properties." + p.key + "}"),
  ];
  const circuitEnabled = ["true", "1", "yes", "on"].includes(String(advanced.circuitEnabled).toLowerCase());
  return (
    <div className="activity-tab advanced-editor">
      <div className="contract-heading">
        <SettingsTitle
          title="Advanced activity settings"

        />
      </div>
      <datalist id="advanced-property-values">
        {suggestions.map((item: string) => (
          <option value={item} key={item} />
        ))}
      </datalist>
      <section className="advanced-settings-tree">
        <div className="advanced-tree-root"><Braces/><span><b>Advanced</b></span></div>
        <article className="advanced-tree-branch">
          <header>
            <Braces />
            <span>
              <b>Automatic payload logging</b>

            </span>
          </header>
          <label className="advanced-tree-field">
            Log Payload{" "}
            <span className="configuration-property-field advanced-property-input">
              <input
                list="advanced-property-values"
                value={advanced.logPayload}
                onChange={(e) => change("logPayload", e.target.value)}
              />
              <details ref={logPropertyPanel} className="configuration-property-picker" onToggle={(event) => { const panel = event.currentTarget; if (panel.open) { setLogPropertySearch(""); window.setTimeout(() => panel.querySelector<HTMLInputElement>("input")?.focus(), 0); } }}>
                <summary aria-label="Browse environment properties for Log Payload" title="Browse environment properties for Log Payload"><DataNodeIcon/></summary>
                <div>
                  <header><DataNodeIcon/><span><b>ENVIRONMENT PROPERTY</b></span></header>
                  <input aria-label="Search properties for Log Payload" value={logPropertySearch} onChange={(event) => setLogPropertySearch(event.target.value)} placeholder="Search active environment…"/>
                  <section>{visibleLogProperties.map((property: any) => <button type="button" key={property.key} onClick={() => { change("logPayload", `\${properties.${property.key}}`); if (logPropertyPanel.current) logPropertyPanel.current.open = false; }}><PropertiesIcon aria-hidden="true" size={14}/><span><b>{property.key}</b><small>{property.data_type} · {String(property.value ?? "") || "empty"}</small></span></button>)}{!visibleLogProperties.length && <p>No matching environment properties.</p>}</section>
                </div>
              </details>
              {mappedLogProperty && <small className="configuration-property-resolution">{mappedLogProperty.key} = {String(mappedLogProperty.value ?? "") || "empty"}</small>}
            </span>

          </label>
        </article>
        {outbound && <article className="advanced-tree-branch">
          <header>
            <RefreshCw />
            <span>
              <b>Outbound retry policy</b>

            </span>
            <i>OUTBOUND</i>
          </header>
          <div className="advanced-grid">
            <label className="advanced-tree-field">
              Retry enabled{" "}
              <input
                list="advanced-property-values"
                value={advanced.retryEnabled}
                onChange={(e) => change("retryEnabled", e.target.value)}
              />

            </label>
            <label className="advanced-tree-field">
              Retry count{" "}
              <input
                value={advanced.retryCount}
                onChange={(e) => change("retryCount", e.target.value)}
              />

            </label>
            <label className="advanced-tree-field">
              Retry interval (seconds){" "}
              <input
                value={advanced.retryIntervalSeconds}
                onChange={(e) => change("retryIntervalSeconds", e.target.value)}
              />

            </label>
            <label className="advanced-tree-field">Retry backoff<select value={advanced.retryBackoff} onChange={e => change("retryBackoff", e.target.value)}><option value="fixed">Fixed interval</option><option value="exponential">Exponential backoff</option></select></label>
            <label className="advanced-tree-field">Maximum retry interval (seconds)<input value={advanced.retryMaxIntervalSeconds} placeholder="300 or the base interval, whichever is greater" onChange={e => change("retryMaxIntervalSeconds", e.target.value)}/></label>
            <label className="advanced-tree-field">Retry time budget (seconds, 0 unlimited)<input value={advanced.retryMaxElapsedSeconds} onChange={e => change("retryMaxElapsedSeconds", e.target.value)}/></label>
            <label className="advanced-tree-field">Randomize retry delay<input type="checkbox" checked={advanced.retryJitter === true || String(advanced.retryJitter).toLowerCase() === "true"} onChange={e => change("retryJitter", e.target.checked)}/></label>
            <label className="advanced-tree-field">Retry fault types or codes<input value={advanced.retryFaultTypes} placeholder="All faults, or e.g. 429, 503" onChange={e => change("retryFaultTypes", e.target.value)}/></label>
          </div>
          {["http", "rest", "soap"].includes(node.type) && <label className="advanced-tree-field">Honor Retry-After from the server<input type="checkbox" checked={["true", "1", "yes", "on"].includes(String(advanced.retryRespectRetryAfter).trim().toLowerCase())} onChange={e => change("retryRespectRetryAfter", e.target.checked)}/></label>}
          <p>Up to 100 additional attempts. The retry budget prevents starting another attempt after its limit; it does not interrupt an in-flight request. Enable retries for writes only when the destination can safely handle duplicates.</p>
        </article>}
        {supportsCircuit && <article className="advanced-tree-branch">
          <header><ShieldAlert /><span><b>Activity circuit breaker</b></span></header>
          <div className="advanced-grid">
            <label className="advanced-tree-field">Enable circuit breaker
              <input type="checkbox" checked={circuitEnabled} onChange={e => change("circuitEnabled", e.target.checked)}/>
            </label>
            <label className="advanced-tree-field">Failures before opening
              <input type="number" min={1} max={1000} step={1} disabled={!circuitEnabled} value={advanced.circuitFailureThreshold} onChange={e => change("circuitFailureThreshold", e.target.value)}/>
            </label>
            <label className="advanced-tree-field">Recovery delay (seconds)
              <input type="number" min={1} max={86400} step="any" disabled={!circuitEnabled} value={advanced.circuitCooldownSeconds} onChange={e => change("circuitCooldownSeconds", e.target.value)}/>
            </label>
            <label className="advanced-tree-field">Fault types or codes to count
              <input disabled={!circuitEnabled} value={advanced.circuitFaultTypes} placeholder="All faults, or comma-separated names" onChange={e => change("circuitFaultTypes", e.target.value)}/>
            </label>
          </div>
          <p>An open circuit raises CircuitOpen so the flow can take an error transition. After the recovery delay, one connector attempt checks whether the activity can resume.</p>
        </article>}
      </section>
      <aside>
        <b>PROJECT-GLOBAL PROPERTY MAPPINGS</b>

        <div>
          {propertyRows.map((row) => { if (!propertyTree.visible(row.path)) return null; return row.explicit ? (
            <button key={row.path} className="advanced-property-leaf" style={{ "--tree-depth": row.depth } as React.CSSProperties} onClick={() => navigator.clipboard?.writeText("${properties." + row.path + "}")}><i className="tree-elbow"/><PropertiesIcon aria-hidden="true"/><span>{row.label}<small>{row.type} · {String(properties.find((property: any) => property.key === row.path)?.value)}</small></span></button>
          ) : <div key={row.path} className="advanced-property-group" style={{ "--tree-depth": row.depth } as React.CSSProperties}><TreeToggle path={row.path} label={row.label} collapsed={propertyTree.collapsed.has(row.path)} toggle={propertyTree.toggle}/><Braces/><span><b>{row.label}</b></span></div>; })}
        </div>
      </aside>
    </div>
  );
}
function ErrorEditor({ errors, policy, set }: any) {
  const change = (k: string, v: any) => set({ ...policy, [k]: v });
  return (
    <div className="activity-tab error-editor">
      <div className="contract-heading">
        <SettingsTitle
          title="Errors and fault policy"

        />
      </div>
      <div className="error-layout">
        <section>
          <h4>DECLARED ERROR TYPES</h4>
          {errors.length ? (
            errors.map((error: any) => (
              <article key={error.type}>
                <ShieldAlert />
                <span>
                  <b>{error.type}</b>
                </span>
              </article>
            ))
          ) : (
            <div className="contract-empty">
              <CheckCircle2 />
              No activity-specific faults.
            </div>
          )}
        </section>
        <aside>
          <label>
            On error
            <select
              value={policy.action || "propagate"}
              onChange={(e) => change("action", e.target.value)}
            >
              <option value="propagate">Propagate to error transition</option>
              <option value="continue">Continue with error document</option>
              <option value="ignore">Ignore and continue</option>
            </select>
          </label>

          <label>
            Error output variable
            <input
              value={policy.outputVariable || ""}
              placeholder="activityError"
              onChange={(e) => change("outputVariable", e.target.value)}
            />
          </label>
          <label className="switch-row">
            <input
              type="checkbox"
              checked={policy.includeInput !== false}
              onChange={(e) => change("includeInput", e.target.checked)}
            />{" "}
            Include activity input in fault
          </label>
        </aside>
      </div>
    </div>
  );
}
function SettingsTitle({ title, iconAsset, icon }: { title: string; iconAsset?: string; icon?: React.ReactNode }) {
  return (
    <>
      <div>
        {icon ?? (iconAsset ? <ActivityIcon asset={iconAsset}/> : <Database />)}
        <span>
          <b>{title}</b>
        </span>
      </div>
    </>
  );
}
