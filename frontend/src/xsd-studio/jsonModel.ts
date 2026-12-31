/** Read and edit a JSON Schema with the same commands as an XSD. Keywords the designer does not know stay as they are. */
import { cleanFacets, freeName, SchemaEditError, type Command, type Edit, type Facets, type GlobalEntry, type NewField, type NodeInfo, type NodeKind,
  type NodePatch, type Problem, type SchemaModel, type TypeOption } from "./model";

type Json = Record<string, any>;
type Keys = (string | number)[];
const isObject = (value: unknown): value is Json => !!value && typeof value === "object" && !Array.isArray(value) && !("rawJSON" in value);
const own = (value: object, key: string | number) => Object.prototype.hasOwnProperty.call(value, key);
export const DRAFT = "https://json-schema.org/draft/2020-12/schema";
const FORMATS: Record<string, string> = { date: "date", dateTime: "date-time", time: "time", email: "email", uuid: "uuid", anyURI: "uri" };
const TYPES = ["string", "integer", "number", "boolean", "date", "dateTime", "time", "email", "uuid", "anyURI"];
const CHOICES: Record<string, NodeKind> = { oneOf: "choice", anyOf: "anyOf", allOf: "all" };
const FACET_KEYS: Partial<Record<keyof Facets, string>> = { enum: "enum", pattern: "pattern", minLength: "minLength", maxLength: "maxLength",
  minInclusive: "minimum", maxInclusive: "maximum", minExclusive: "exclusiveMinimum", maxExclusive: "exclusiveMaximum", multipleOf: "multipleOf" };
const TEXT: (keyof Facets)[] = ["enum", "pattern", "minLength", "maxLength"];
const NUMBER: (keyof Facets)[] = ["enum", "minInclusive", "maxInclusive", "minExclusive", "maxExclusive", "multipleOf"];
const LIST: (keyof Facets)[] = ["minItems", "maxItems"];

const raw = JSON as typeof JSON & { rawJSON?: (text: string) => unknown };
/** Numbers too long for JavaScript keep their digits. */
export function parseJson(text: string): any {
  return (JSON.parse as any)(text, (_key: string, value: unknown, context?: { source?: string }) =>
    typeof value === "number" && context?.source && context.source.length > 15 && String(value) !== context.source && raw.rawJSON ? raw.rawJSON(context.source) : value);
}
const numberText = (value: any): string => value === undefined ? "" : value && typeof value === "object" && "rawJSON" in value ? value.rawJSON : String(value);
const numberValue = (text: string, label: string) => {
  let value;
  try { value = parseJson(text.trim()); } catch { /* Reported below. */ }
  if (typeof value !== "number" && !(value && typeof value === "object" && "rawJSON" in value)) throw new SchemaEditError(`${label}: enter a number.`);
  return value;
};

export function jsonErrorLine(text: string, error: unknown): number | undefined {
  const message = String(error instanceof Error ? error.message : error), line = message.match(/line (\d+)/)?.[1], position = message.match(/position (\d+)/)?.[1];
  return line ? Number(line) : position ? text.slice(0, Number(position)).split("\n").length : undefined;
}

export class JsonModel implements SchemaModel {
  format = "json" as const;
  private root: Json;

  constructor(text: string) {
    let value;
    try { value = parseJson(text); } catch (error) {
      throw Object.assign(new SchemaEditError(`This is not valid JSON: ${error instanceof Error ? error.message : error}`), { line: jsonErrorLine(text, error) });
    }
    if (!isObject(value)) throw new SchemaEditError("A JSON Schema must be an object.");
    this.root = value;
  }
  get namespace() { return typeof this.root.$id === "string" ? this.root.$id : ""; }

  // Addresses are JSON arrays of keys, such as ["properties","id"]. The document itself is [].
  private keys(path: string): Keys { return JSON.parse(path) as Keys; }
  private at(keys: Keys): any {
    let value: any = this.root;
    for (const key of keys) { if (!value || typeof value !== "object" || !own(value, key)) return undefined; value = value[key]; }
    return value;
  }
  private need(path: string): Json {
    const value = this.at(this.keys(path));
    if (!isObject(value) && !Array.isArray(value)) throw new SchemaEditError("This part of the schema can only be changed in Source.");
    return value;
  }
  private get definitions() { return own(this.root, "definitions") && !own(this.root, "$defs") ? "definitions" : "$defs"; }
  private refKeys(ref: unknown): Keys | undefined {
    if (typeof ref !== "string" || !ref.startsWith("#")) return undefined;
    let text = ref.slice(1);
    try { text = decodeURIComponent(text); } catch { /* Use it as written. */ }
    const keys = text.split("/").slice(1).map(key => key.replace(/~1/g, "/").replace(/~0/g, "~"));
    return isObject(this.at(keys)) ? keys : undefined;
  }
  /** The schema of the value itself: inside a list, and behind a reference. */
  private content(keys: Keys, seen: string[] = []): { keys: Keys; list: boolean; shared: string } {
    const schema = this.at(keys);
    let list = false, at = keys, shared = "";
    if (this.isList(schema) && isObject(schema.items)) { list = true; at = [...keys, "items"]; }
    let target = this.refKeys(this.at(at)?.$ref);
    while (target && !seen.includes(JSON.stringify(target))) {
      seen.push(JSON.stringify(target));
      shared ||= String(target[target.length - 1] ?? "this schema");
      at = target;
      target = this.refKeys(this.at(at)?.$ref);
    }
    return { keys: at, list, shared };
  }
  private isList(schema: any): schema is Json { return isObject(schema) && (schema.type === "array" || Array.isArray(schema.type) && schema.type.includes("array") && !own(schema, "properties")); }

  globals(): GlobalEntry[] {
    const shared = ["$defs", "definitions"].flatMap(group => isObject(this.root[group]) ? Object.keys(this.root[group]).filter(name => isObject(this.root[group][name]))
      .map(name => ({ path: JSON.stringify([group, name]), name, kind: "type" as const, group: "Types" })) : []);
    return [{ path: "[]", name: typeof this.root.title === "string" && this.root.title || "Document", kind: "root", group: "Document" }, ...shared];
  }
  children(path: string): string[] {
    const keys = this.keys(path), node = this.at(keys);
    if (Array.isArray(node)) return node.flatMap((item, index) => isObject(item) ? [JSON.stringify([...keys, index])] : []);
    const at = this.content(keys).keys, schema = this.at(at);
    if (!isObject(schema)) return [];
    const found = isObject(schema.properties) ? Object.keys(schema.properties).filter(name => isObject(schema.properties[name])).map(name => [...at, "properties", name]) : [];
    // A list of lists shows its inner list as one field.
    if (this.isList(schema) && isObject(schema.items)) found.push([...at, "items"]);
    for (const choice of Object.keys(CHOICES)) if (Array.isArray(schema[choice])) found.push([...at, choice]);
    return found.map(item => JSON.stringify(item));
  }
  private typeOf(schema: Json): string {
    if (typeof schema.$ref === "string") {
      const keys = this.refKeys(schema.$ref);
      return keys?.length === 2 ? `#${keys[1]}` : "";
    }
    const types = (Array.isArray(schema.type) ? schema.type : [schema.type]).filter((item: unknown) => item && item !== "null");
    if (types.length > 1) return "";
    if (types[0] === "string") return Object.keys(FORMATS).find(name => FORMATS[name] === schema.format) || "string";
    if (types[0]) return types[0];
    return own(schema, "properties") ? "object" : own(schema, "items") ? "array" : Array.isArray(schema.type) && schema.type.includes("null") || schema.type === "null" ? "null" : "any";
  }
  info(path: string): NodeInfo | undefined {
    const keys = this.keys(path), schema = this.at(keys), last = keys[keys.length - 1], before = keys[keys.length - 2];
    const blank: NodeInfo = { path, kind: "element", name: String(last ?? ""), type: "", typeText: "", min: 1, max: 1, doc: "", nillable: false, value: "", fixed: false,
      facets: {}, facetNames: [], container: false, shared: "", global: false, locked: "" };
    if (Array.isArray(schema)) return { ...blank, kind: CHOICES[last as string] || "choice", name: { oneOf: "one of", anyOf: "any of", allOf: "all of" }[last as string] || String(last), container: true };
    if (!isObject(schema)) return undefined;
    const outer = schema, list = this.isList(schema) && isObject(schema.items), inner = list ? schema.items : schema, content = this.content(keys);
    const value = this.at(content.keys), type = this.typeOf(inner), basic = this.typeOf(isObject(value) ? value : inner);
    const property = before === "properties", owner = property ? this.at(keys.slice(0, -2)) : undefined;
    const required = Array.isArray(owner?.required) && owner.required.includes(last);
    const option = typeof last === "number";
    const facets: Facets = {};
    for (const [facet, key] of Object.entries(FACET_KEYS)) if (own(inner, key!) && (facet !== "enum" || Array.isArray(inner.enum))) (facets as Json)[facet] = facet === "enum" ? inner.enum.map((item: unknown) => typeof item === "string" ? item : JSON.stringify(item)) : numberText(inner[key!]);
    if (list) for (const key of LIST) if (own(outer, key)) (facets as Json)[key] = numberText(outer[key]);
    const plain = !type.startsWith("#");
    const names = !plain || !type || ["object", "any", "array", "null"].includes(type) ? [] : ["integer", "number"].includes(type) ? NUMBER : type === "boolean" ? [] : TEXT;
    const document = !keys.length, shared = keys.length === 2 && ["$defs", "definitions"].includes(String(before));
    return { ...blank, kind: document ? "root" : shared ? "type" : "element",
      name: document ? (typeof schema.title === "string" && schema.title || "Document") : option ? schema.title || `Option ${Number(last) + 1}` : last === "items" ? "each item" : String(last),
      type, typeText: type.startsWith("#") ? type.slice(1) : type === "any" ? "any content" : type || (inner.$ref ? `refers to ${inner.$ref}` : [inner.type].flat().join(" or ")),
      min: property ? required ? 1 : 0 : 1, max: list ? null : 1, doc: typeof outer.description === "string" ? outer.description : list && typeof inner.description === "string" ? inner.description : "",
      nillable: Array.isArray(outer.type) && outer.type.includes("null"), value: own(outer, "const") ? this.show(outer.const) : own(outer, "default") ? this.show(outer.default) : "", fixed: own(outer, "const"),
      facets, facetNames: [...names, ...list ? LIST : []], container: basic === "object" || basic === "any" || !["string", "integer", "number", "boolean", "null", "array", ...Object.keys(FORMATS)].includes(basic),
      shared: content.shared, global: document || shared };
  }
  private show(value: unknown) { return typeof value === "string" ? value : JSON.stringify(value); }
  types(): TypeOption[] {
    return [{ value: "object", label: "object (with fields)", group: "Common" }, ...TYPES.map(value => ({ value, label: value, group: "Common" })),
      ...this.globals().filter(item => item.kind === "type").map(item => ({ value: `#${item.name}`, label: item.name, group: "Types in this schema" })),
      { value: "any", label: "any content", group: "More types" }, { value: "null", label: "null", group: "More types" }];
  }
  /** Visit the schemas of this document, not the data inside defaults and examples. */
  private walk(visit: (schema: Json, keys: Keys) => void) {
    const go = (schema: unknown, keys: Keys) => {
      if (!isObject(schema)) return;
      visit(schema, keys);
      for (const key of ["properties", "patternProperties", "$defs", "definitions", "dependentSchemas"]) if (isObject(schema[key])) for (const name of Object.keys(schema[key])) go(schema[key][name], [...keys, key, name]);
      for (const key of ["allOf", "anyOf", "oneOf", "prefixItems"]) if (Array.isArray(schema[key])) schema[key].forEach((item, index) => go(item, [...keys, key, index]));
      for (const key of ["items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames", "unevaluatedProperties", "unevaluatedItems"]) go(schema[key], [...keys, key]);
    };
    go(this.root, []);
  }
  private users(keys: Keys) {
    const found: Json[] = [], wanted = JSON.stringify(keys);
    this.walk(schema => { const target = this.refKeys(schema.$ref); if (target && JSON.stringify(target) === wanted) found.push(schema); });
    return found;
  }
  usages(path: string) { const keys = this.keys(path); return keys.length ? this.users(keys).length : 0; }
  problems(): Problem[] {
    const found: Problem[] = [];
    this.walk((schema, keys) => {
      if (found.length >= 100) return;
      const path = JSON.stringify(keys), name = this.info(path)?.name || "Schema";
      if (typeof schema.$ref === "string" && schema.$ref.startsWith("#/") && !this.refKeys(schema.$ref)) found.push({ path, message: `${name}: it refers to "${schema.$ref}", which does not exist.` });
      if (Array.isArray(schema.required) && isObject(schema.properties)) for (const field of schema.required) if (!own(schema.properties, field) && schema.additionalProperties === false)
        found.push({ path, message: `${name}: "${field}" is required, but it is not one of the fields.` });
      for (const [low, high] of [["minimum", "maximum"], ["minLength", "maxLength"], ["minItems", "maxItems"]])
        if (own(schema, low) && own(schema, high) && Number(numberText(schema[low])) > Number(numberText(schema[high]))) found.push({ path, message: `${name}: ${low} is larger than ${high}.` });
    });
    return found;
  }

  // Edits ---------------------------------------------------------------------
  apply(command: Command): Edit {
    const select = this.run(command);
    return { text: JSON.stringify(this.root, null, 2), select: select && JSON.stringify(select) };
  }
  pretty() { return JSON.stringify(this.root, null, 2); }
  private run(command: Command): Keys | undefined {
    if (command.do === "namespace") { if (command.value.trim()) this.root.$id = command.value.trim(); else delete this.root.$id; return undefined; }
    if (command.do === "addGlobal") {
      const group = this.definitions, defs = this.root[group] ||= {};
      const name = freeName(command.name.trim() || "NewType", Object.keys(defs));
      defs[name] = command.kind === "simple" ? { type: "string" } : { type: "object", properties: {} };
      return [group, name];
    }
    const keys = this.keys(command.path), last = keys[keys.length - 1], group = keys[keys.length - 2], parent = this.at(keys.slice(0, -1));
    const isField = ["properties", "$defs", "definitions"].includes(String(group)) && typeof last === "string";
    if (command.do !== "set" && command.do !== "makeType" && command.do !== "add") {
      if (!keys.length) throw new SchemaEditError("The document itself cannot be moved or removed.");
      if (!isField && typeof last !== "number" && !(command.do === "remove" && Array.isArray(this.at(keys)))) throw new SchemaEditError("The items of a list cannot be moved or removed. Change the type instead.");
    }
    switch (command.do) {
      case "add": return this.add(keys, command.field, command.where);
      case "set": return this.set(keys, command.patch);
      case "remove": {
        if (Array.isArray(parent)) {
          parent.splice(Number(last), 1);
          if (!parent.length) { delete this.at(keys.slice(0, -2))[group]; return keys.slice(0, -2); }
          return keys.slice(0, -1);
        }
        if (isField && group !== "properties" && this.users(keys).length) throw new SchemaEditError(`"${last}" is still used ${this.users(keys).length} times. Change those fields first.`);
        const order = Object.keys(parent), before = order[order.indexOf(String(last)) - 1];
        delete parent[last];
        if (group === "properties") this.require(this.at(keys.slice(0, -2)), String(last), false);
        else if (isField && !Object.keys(parent).length) delete this.root[group];
        return group === "properties" ? before !== undefined ? [...keys.slice(0, -1), before] : keys.slice(0, -2) : isField ? undefined : keys.slice(0, -1);
      }
      case "duplicate": {
        const copy = parseJson(JSON.stringify(parent[last]));
        if (Array.isArray(parent)) { parent.splice(Number(last) + 1, 0, copy); return [...keys.slice(0, -1), Number(last) + 1]; }
        const name = freeName(String(last), Object.keys(parent)), owner = this.at(keys.slice(0, -2));
        this.insert(parent, name, copy, String(last), true);
        if (group === "properties" && owner.required?.includes(last)) this.require(owner, name, true);
        return [...keys.slice(0, -1), name];
      }
      case "move": {
        if (Array.isArray(parent)) {
          const to = Number(last) + command.by;
          if (to < 0 || to >= parent.length) return keys;
          parent.splice(to, 0, ...parent.splice(Number(last), 1));
          return [...keys.slice(0, -1), to];
        }
        const names = Object.keys(parent), other = names[names.indexOf(String(last)) + command.by], value = parent[last];
        if (other === undefined) return keys;
        delete parent[last];
        this.insert(parent, String(last), value, other, command.by > 0);
        return keys;
      }
      case "moveTo": {
        if (group !== "properties") throw new SchemaEditError("Only fields can be moved by dragging.");
        const to = this.keys(command.to), owner = this.at(keys.slice(0, -2)), required = !!owner.required?.includes(last), value = parent[last];
        const inside = JSON.stringify(this.content(to).keys);
        if (inside.startsWith(command.path.slice(0, -1)) || command.to.startsWith(command.path.slice(0, -1) + ",") || command.to === command.path) throw new SchemaEditError("A field cannot be moved into itself.");
        const [target, before, after] = this.place(to, command.where);
        const fields = this.at([...target, "properties"]);
        if (fields !== parent && own(fields, last)) throw new SchemaEditError(`There is already a field named "${last}" there.`);
        delete parent[last]; this.require(owner, String(last), false);
        this.insert(fields, String(last), value, before, after);
        this.require(this.at(target), String(last), required);
        return [...target, "properties", last];
      }
      case "makeType": {
        const list = this.isList(this.at(keys)) && isObject(this.at(keys).items), holder = list ? this.at(keys) : parent, key = list ? "items" : last;
        if (!keys.length || !isObject(holder?.[key]) || holder[key].$ref) throw new SchemaEditError("Choose a field with its own structure or restrictions.");
        const wanted = String(typeof last === "string" && last !== "items" ? last : "Item");
        const type = freeName(wanted[0].toUpperCase() + wanted.slice(1), Object.keys(this.root[this.definitions] || {})), at = this.definitions;
        (this.root[at] ||= {})[type] = holder[key];
        holder[key] = { $ref: `#/${at}/${this.escape(type)}` };
        return keys;
      }
    }
  }
  private escape(name: string) { return encodeURIComponent(name.replace(/~/g, "~0").replace(/\//g, "~1")).replace(/%24/g, "$").replace(/%40/g, "@"); }
  /** Insert a key at a position; objects keep their order otherwise. */
  private insert(target: Json, name: string, value: unknown, beside?: string, after = false) {
    const entries = Object.entries(target);
    for (const [key] of entries) delete target[key];
    let placed = false;
    const put = () => { target[name] = value; placed = true; };
    for (const [key, item] of entries) {
      if (key === beside && !after) put();
      target[key] = item;
      if (key === beside && after) put();
    }
    if (!placed) put();
  }
  private require(owner: Json, name: string, required: boolean) {
    const names = (Array.isArray(owner.required) ? owner.required : []).filter((item: unknown) => item !== name);
    if (required) names.push(name);
    if (names.length) owner.required = names; else delete owner.required;
  }
  /** The object that receives a field, and the field it goes next to. */
  private place(keys: Keys, where: "inside" | "before" | "after"): [Keys, string | undefined, boolean] {
    if (where !== "inside" && keys[keys.length - 2] === "properties") return [keys.slice(0, -2), String(keys[keys.length - 1]), where === "after"];
    if (Array.isArray(this.at(keys))) throw new SchemaEditError("Add an option to this group first, then add fields to the option.");
    const target = this.content(keys).keys, schema = this.at(target);
    if (!isObject(schema)) throw new SchemaEditError("This part of the schema can only be changed in Source.");
    if (typeof schema.$ref === "string") throw new SchemaEditError("This type is defined in another schema.");
    if (this.typeOf(schema) !== "object") this.setType(target, "object");
    if (!isObject(schema.properties)) schema.properties = {};
    return [target, undefined, true];
  }
  private add(keys: Keys, field: NewField, where: "inside" | "before" | "after"): Keys {
    const target = this.at(keys), group = Object.keys(CHOICES).find(name => CHOICES[name] === field.kind);
    if (Array.isArray(target) && where === "inside" || typeof keys[keys.length - 1] === "number" && where !== "inside") {
      // Another option of a choice.
      const list = Array.isArray(target) ? target : this.at(keys.slice(0, -1)), at = Array.isArray(target) ? keys : keys.slice(0, -1);
      const option: Json = { ...(field.name ? { title: field.name } : {}), type: "object", properties: {} };
      const index = Array.isArray(target) ? list.length : Number(keys[keys.length - 1]) + (where === "after" ? 1 : 0);
      // The empty option that came with the group makes room for the first real one.
      const blank = list.length === 1 && JSON.stringify(list[0]) === '{"type":"object","properties":{}}';
      list.splice(blank ? 0 : index, blank ? 1 : 0, option);
      const place = [...at, blank ? 0 : index];
      if (field.type && field.type !== "object" && !this.ofObject(at)) this.setType(place, field.type);
      return place;
    }
    if (group) {
      const at = this.content(where === "inside" || keys[keys.length - 2] !== "properties" ? keys : keys.slice(0, -2)).keys, schema = this.at(at);
      if (schema[group]) throw new SchemaEditError("This structure already has such a group. Add an option to it.");
      if (this.typeOf(schema) !== "object") this.setType(at, "object");
      schema[group] = [{ type: "object", properties: {} }];
      return [...at, group];
    }
    const [owner, beside, after] = this.place(keys, where), fields = this.at([...owner, "properties"]);
    const wanted = field.kind === "attribute" && !field.name.startsWith("@") ? "@" + field.name : field.name, name = freeName(wanted.trim() || "field", Object.keys(fields));
    this.insert(fields, name, { type: "string" }, beside, after);
    return this.set([...owner, "properties", name], { type: field.type, min: field.min ?? 1, max: field.max, doc: field.doc, facets: field.facets });
  }
  /** The options of this group describe an object, so each option holds fields. */
  private ofObject(group: Keys) { return this.typeOf(this.at(group.slice(0, -1))) === "object"; }
  private setType(keys: Keys, type: string) {
    const schema = this.at(keys), list = this.isList(schema) && isObject(schema.items), inner: Json = list ? schema.items : schema;
    if (this.typeOf(inner) === type && !(type === "object" && !inner.properties)) return;
    const nullable = !list && Array.isArray(inner.type) && inner.type.includes("null");
    const document = !keys.length;
    for (const key of ["type", "format", "$ref", "properties", "required", "additionalProperties", "patternProperties", "items", "prefixItems", ...LIST, "oneOf", "anyOf", "allOf", "default", "const", "examples"])
      if (!(list && LIST.includes(key as keyof Facets))) delete inner[key];
    const names = ["integer", "number"].includes(type) ? NUMBER : ["object", "any", "null", "boolean"].includes(type) || type.startsWith("#") ? [] : TEXT;
    for (const [facet, key] of Object.entries(FACET_KEYS)) if (!names.includes(facet as keyof Facets) || facet === "enum") delete inner[key!];
    const next: Json = {};
    if (type.startsWith("#")) next.$ref = `#/${own(this.root.definitions || {}, type.slice(1)) ? "definitions" : "$defs"}/${this.escape(type.slice(1))}`;
    else if (type in FORMATS) { next.type = "string"; next.format = FORMATS[type]; }
    else if (type !== "any") next.type = type;
    if (nullable && next.type && next.type !== "null") next.type = [next.type, "null"];
    if (type === "object") next.properties = {};
    // The type leads, as people write it. In the document it follows $schema and the title.
    const rest = { ...inner };
    for (const key of Object.keys(inner)) delete inner[key];
    if (document) for (const key of ["$schema", "$id", "title", "description"]) if (own(rest, key)) { inner[key] = rest[key]; delete rest[key]; }
    Object.assign(inner, next, rest);
  }
  private scalar(text: string, schema: Json) {
    const type = this.typeOf(schema);
    if (["integer", "number"].includes(type)) return numberValue(text, "Value");
    if (type === "boolean") { if (!/^(?:true|false)$/.test(text)) throw new SchemaEditError("Value: enter true or false."); return text === "true"; }
    if (["object", "array", "any", ""].includes(type) || this.isList(schema)) { try { return parseJson(text); } catch { return text; } }
    return text;
  }
  private set(keys: Keys, patch: NodePatch): Keys {
    let schema = this.at(keys);
    const last = keys[keys.length - 1], group = String(keys[keys.length - 2] ?? "");
    if (Array.isArray(schema)) {
      const wanted = patch.kind && Object.keys(CHOICES).find(name => CHOICES[name] === patch.kind);
      if (!wanted || wanted === last) return keys;
      const owner = this.at(keys.slice(0, -1));
      if (owner[wanted]) throw new SchemaEditError("This structure already has such a group.");
      delete owner[last!]; owner[wanted] = schema;
      return [...keys.slice(0, -1), wanted];
    }
    if (!isObject(schema)) throw new SchemaEditError("This part of the schema can only be changed in Source.");
    if (typeof last === "number" && patch.name && patch.type && patch.type !== "object" && !patch.type.startsWith("#") && this.ofObject(keys.slice(0, -1))) {
      // "card: string" in a choice is an option with the field card.
      const name = patch.name.trim();
      Object.assign(schema, { title: name, type: "object", properties: { [name]: { type: "string" } }, required: [name] });
      this.set([...keys, "properties", name], { ...patch, name: undefined, min: 1 });
      return keys;
    }
    const list = this.isList(schema) && isObject(schema.items);
    if (patch.max !== undefined && group !== "" || patch.max !== undefined && !keys.length) {
      const many = patch.max === null || patch.max > 1;
      if (many && !list) {
        const { description, ...item } = schema, meta: Json = {};
        if (!keys.length) for (const key of ["$schema", "$id", "title", "$defs", "definitions"]) if (own(item, key)) { meta[key] = item[key]; delete item[key]; }
        for (const key of Object.keys(schema)) delete schema[key];
        Object.assign(schema, meta, { type: "array" }, description === undefined ? {} : { description }, { items: item });
      } else if (!many && list) {
        const { items, ...outer } = schema;
        for (const key of ["type", ...LIST, "uniqueItems", "default", "const"]) delete outer[key];
        for (const key of Object.keys(schema)) delete schema[key];
        Object.assign(schema, items, outer);
      }
      if (many) { if (patch.max === null) { if (patch.facets === undefined) delete schema.maxItems; } else schema.maxItems = patch.max; }
    }
    if (patch.type !== undefined) this.setType(keys, patch.type);
    schema = this.at(keys);
    if (patch.min !== undefined && group === "properties") {
      this.require(this.at(keys.slice(0, -2)), String(last), patch.min > 0);
      if (patch.min > 1 && this.isList(schema)) schema.minItems = patch.min;
    }
    if (patch.nillable !== undefined && !schema.$ref) {
      const types = [schema.type].flat().filter((item: unknown) => item && item !== "null");
      if (types.length) schema.type = patch.nillable ? [...types, "null"] : types.length === 1 ? types[0] : types;
    }
    if (patch.doc !== undefined) { if (patch.doc.trim()) schema.description = patch.doc.trim(); else delete schema.description; }
    if (patch.value !== undefined || patch.fixed !== undefined) {
      const text = patch.value ?? (own(schema, "const") ? this.show(schema.const) : own(schema, "default") ? this.show(schema.default) : ""), fixed = patch.fixed ?? own(schema, "const");
      const value = text === "" ? undefined : this.scalar(text, schema);
      delete schema.const; delete schema.default;
      if (value !== undefined) schema[fixed ? "const" : "default"] = value;
    }
    if (patch.facets) {
      const facets = cleanFacets(patch.facets) as Json, inner = this.isList(schema) && isObject(schema.items) ? schema.items : schema;
      for (const [facet, key] of Object.entries(FACET_KEYS)) {
        const value = facets[facet];
        if (value === undefined) delete inner[key!];
        else inner[key!] = facet === "enum" ? value.map((item: string) => this.scalar(item, inner)) : facet === "pattern" ? value : numberValue(value, key!);
      }
      if (this.isList(schema)) for (const key of LIST) { if (facets[key] === undefined) delete schema[key]; else schema[key] = numberValue(facets[key], key); }
    }
    if (patch.name !== undefined && patch.name.trim() !== String(last ?? "")) return this.rename(keys, patch.name.trim());
    return keys;
  }
  private rename(keys: Keys, name: string): Keys {
    const last = keys[keys.length - 1], group = String(keys[keys.length - 2] ?? ""), schema = this.at(keys);
    if (!keys.length || typeof last === "number") {
      if (name) schema.title = name; else delete schema.title;
      return keys;
    }
    if (!name) throw new SchemaEditError("Enter a name.");
    const parent = this.at(keys.slice(0, -1));
    if (last === "items" && group !== "properties") return keys;
    if (own(parent, name)) throw new SchemaEditError(`There is already a field or type named "${name}" here.`);
    const users = this.users(keys), owner = this.at(keys.slice(0, -2));
    this.insert(parent, name, schema, String(last), true);
    delete parent[last];
    if (group === "properties" && Array.isArray(owner.required)) owner.required = owner.required.map((item: unknown) => item === last ? name : item);
    const next = [...keys.slice(0, -1), name], pointer = "#/" + next.map(key => this.escape(String(key))).join("/");
    // References to this type, and to anything inside it.
    for (const user of users) user.$ref = pointer;
    const old = "#/" + keys.map(key => this.escape(String(key))).join("/") + "/";
    this.walk(item => { if (typeof item.$ref === "string" && item.$ref.startsWith(old)) item.$ref = pointer + "/" + item.$ref.slice(old.length); });
    return next;
  }
}
