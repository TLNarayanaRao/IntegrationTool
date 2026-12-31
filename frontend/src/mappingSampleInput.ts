/** Test input for Map & Test: from the source JSON Schema, or from the fields the mapping rules read. */
import { mappingReferences } from "./mappingSourceTrace";
import { activityReferenceName } from "./studioObjectName";

type Source = { activity: { name: string; type?: string }; reference?: string; fields?: { key: string; type?: string }[]; inputFields?: { key: string; type?: string }[] };
type Node = { children: Map<string, Node>; items: number; type: string };

const NUMBER = /^(?:number|integer|int|long|short|byte|decimal|double|float|nonnegativeinteger|positiveinteger)$/i;
const LOOPS = ["for-each", "for-each-group"];
const has = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value, key);
const isObject = (value: any): value is Record<string, any> => !!value && typeof value === "object" && !Array.isArray(value);

function scalar(type: string, name: string, position: number): unknown {
  const kind = type.replace(/^xsd?:/i, "").toLowerCase();
  if (NUMBER.test(kind)) return position;
  if (kind === "boolean" || kind === "bool") return position === 1;
  const day = String(position).padStart(2, "0");
  if (kind === "date") return `2026-01-${day}`;
  if (kind === "datetime" || kind === "date-time") return `2026-01-${day}T10:00:00Z`;
  if (kind === "time") return "10:00:00";
  if (kind === "null") return null;
  return `${name || "text"}-${position}`;
}

const activeRules = (rules: any[]) => rules.filter(rule => isObject(rule) && rule.target && rule.enabled !== false && !rule.pending);

/** How the rules use a field: as a date, a number or plain text. */
function usageOf(active: any[]) {
  const texts: string[] = [];
  const collect = (value: any): void => {
    if (typeof value === "string") texts.push(value);
    else if (value && typeof value === "object") Object.values(value).forEach(collect);
  };
  for (const { target: _target, targetType: _type, functions, ...rest } of active) {
    collect(rest);
    // Steps saved beside the source read it too.
    for (const step of Array.isArray(functions) ? functions : [])
      texts.push(`${typeof step === "string" ? step : step?.name}(${String(rest.select || rest.source || "")})`);
  }
  const used = texts.join("\n").replace(/\b(?:current|current-element|current-group|parent-item)\(\)/g, ".");
  return (name: string) => {
    const field = `[./]${name.replace(/[^\w]/g, "\\$&")}(?![\\w-])\\}?`;
    if (new RegExp(`\\b\\w*date\\w*\\([^()]*${field}`, "i").test(used)) return "date";
    if (new RegExp(`\\b(?:add|subtract|multiply|divide|sum|average|avg|round\\w*|abs|floor|ceiling|mod|formatNumber|number|min|max|clamp)\\([^)]*${field}`, "i").test(used)
      || new RegExp(`${field}\\s*(?:[<>]=?|!?=)\\s*-?\\d`).test(used)) return "number";
    return "string";
  };
}

/** A part of a reference, which may hold a percent sign that is no escape. */
const decoded = (text: string) => { try { return decodeURIComponent(text); } catch { return text; } };

/** An example of a JSON Schema: constants, defaults and enums first, then a value of the right type. */
export function schemaSample(schema: any, usage: (name: string) => string = () => "string"): unknown {
  let budget = 2000;
  const visit = (node: any, name: string, position: number, active: string[]): unknown => {
    if (!isObject(node) || budget-- <= 0) return scalar("string", name, position);
    if (typeof node.$ref === "string") {
      if (!node.$ref.startsWith("#") || active.includes(node.$ref)) return {};
      const target = node.$ref.slice(1).split("/").filter(Boolean)
        .reduce((value: any, key: string) => value?.[decoded(key).replace(/~1/g, "/").replace(/~0/g, "~")], schema);
      return visit(target, name, position, [...active, node.$ref]);
    }
    if ("const" in node) return node.const;
    if (Array.isArray(node.enum) && node.enum.length) return node.enum[(position - 1) % node.enum.length];
    if ("default" in node) return node.default;
    if (Array.isArray(node.examples) && node.examples.length) return node.examples[0];
    if (Array.isArray(node.allOf) && node.allOf.length) {
      const parts = [{ ...node, allOf: undefined }, ...node.allOf].map(part => visit(part, name, position, active)).filter(isObject);
      return parts.length ? Object.assign({}, ...parts) : visit(node.allOf[0], name, position, active);
    }
    const choice = [node.oneOf, node.anyOf].find(value => Array.isArray(value) && value.length);
    if (choice && !node.properties) return visit(choice.find((item: any) => item?.type !== "null") ?? choice[0], name, position, active);
    const type = Array.isArray(node.type) ? node.type.find((item: any) => item !== "null") ?? "null"
      : node.type || (node.properties ? "object" : node.items ? "array" : "string");
    if (type === "object") {
      const properties = Object.entries(isObject(node.properties) ? node.properties : {});
      return Object.fromEntries(properties.map(([key, child]) => [key, visit(child, key, position, active)]));
    }
    if (type === "array") {
      const count = Math.min(10, Math.max(1, node.minItems ?? 0, Math.min(node.maxItems ?? 2, 2)));
      return Array.from({ length: count }, (_, index) => visit(Array.isArray(node.items) ? node.items[index] ?? node.items[0] : node.items, name, index + 1, active));
    }
    if (type === "number" || type === "integer") {
      const step = node.multipleOf > 0 ? node.multipleOf : 1;
      const low = typeof node.exclusiveMinimum === "number" ? node.exclusiveMinimum + step : node.minimum;
      const value = Math.max(typeof low === "number" ? Math.ceil(low / step) * step : step * position, step * position);
      if (typeof node.maximum === "number" && value > node.maximum) return node.maximum;
      const below = node.exclusiveMaximum;
      if (typeof below !== "number" || value < below) return value;
      // Below an exclusive maximum: one step less, or halfway when a whole step does not fit.
      const open = node.exclusiveMinimum, floor = typeof open === "number" ? open : node.minimum;
      return type === "integer" || node.multipleOf || typeof floor !== "number" || below - step > floor || below - step === node.minimum ? below - step : (floor + below) / 2;
    }
    if (type !== "string") return scalar(type, name, position);
    if (!node.format && !node.pattern && node.maxLength === undefined && name && usage(name) === "date") return scalar("date", name, position);
    const formats: Record<string, string> = { email: `user${position}@example.com`, uri: "https://example.com", uuid: `00000000-0000-4000-8000-${String(position).padStart(12, "0")}` };
    const text = formats[node.format] ?? String(scalar(["date", "date-time", "time"].includes(node.format) ? node.format : "string", name, position));
    return text.padEnd(Math.min(node.minLength || 0, 1000), "x").slice(0, node.maxLength ?? undefined);
  };
  return visit(schema, "", 1, []);
}

const parts = (path: string) => path.replace(/\[(\d+)\]/g, ".$1").split(".").filter(Boolean);

/** The smallest document with every field the rules read. Repeating fields get two records. */
export function rulesSample(rules: any[], sources: Source[] = []): unknown {
  const root: Node = { children: new Map(), items: 0, type: "" };
  const types = new Map<string, string>();
  const names = new Set<string>();
  for (const source of sources) {
    names.add(source.reference || activityReferenceName(source.activity.name));
    for (const field of [...source.fields || [], ...source.inputFields || []]) if (field.type && !types.has(field.key)) types.set(field.key, field.type);
  }
  const active = activeRules(rules), guess = usageOf(active);
  const loops = active.filter(rule => LOOPS.includes(rule.operator || rule.$rule));
  const parentLoop = (rule: any) => loops.filter(loop => loop !== rule && String(rule.target).startsWith(loop.target + ".") &&
    [rule.occurrenceId, rule.parentOccurrenceId].includes(loop.occurrenceId)).sort((a, b) => b.target.length - a.target.length)[0];

  /** Read a source path from the test input; undefined when it is not part of it. */
  const inputPath = (reference: string) => {
    const [first, ...rest] = parts(reference.slice(2, -1));
    if (first === "input" || first === "last" || names.has(first)) return rest;
    if (first === "activities") return rest[1] === "output" ? rest.slice(2) : [];
    if (first === "vars") return /^(?:current|currentGroup|groupKey)$/.test(rest[0] || "") ? [] : [first, ...rest];
    if (["properties", "context", "tasks"].includes(first)) return [first, ...rest];
    return first === "coerced" ? [] : rest;
  };
  const add = (reference: string, repeating: boolean, type = "") => {
    let node = root;
    const known: string[] = [];
    for (const part of inputPath(reference)) {
      if (/^\d+$/.test(part)) { node.items = Math.max(node.items, Math.min(Number(part) || 1, 10)); continue; }
      known.push(part);
      if (!node.children.has(part)) node.children.set(part, { children: new Map(), items: 0, type: types.get(known.join(".")) || "" });
      node = node.children.get(part)!;
      if (/\[\]$|^array$/.test(node.type)) node.items = Math.max(node.items, 2);
    }
    if (!known.length) return;
    if (repeating) node.items = Math.max(node.items, 2);
    node.type ||= type;
    // A copied structure needs its own fields too.
    const prefix = known.join(".") + ".";
    if (/^(?:object|array)/.test(node.type) && prefix.split(".").length < 9)
      for (const key of types.keys()) if (key.startsWith(prefix) && !key.slice(prefix.length).includes(".") && !node.children.has(key.slice(prefix.length)))
        add(`\${input.${key}}`, false);
  };
  const loopSources = new Map<any, string | undefined>();
  const scopeOf = (loop: any): string | undefined => {
    if (!loop) return undefined;
    if (!loopSources.has(loop)) {
      loopSources.set(loop, undefined);
      loopSources.set(loop, mappingReferences({ value: loop.select || loop.source }, scopeOf(parentLoop(loop)))[0]);
    }
    return loopSources.get(loop);
  };
  const read = (value: unknown, loop: any) => {
    const found = mappingReferences({ value }, scopeOf(loop));
    // ../id and parent-item()/id belong to the record around the current one.
    for (const text of [value].flat().filter((item): item is string => typeof item === "string")) {
      for (const match of text.replace(/"[^"]*"|'[^']*'/g, '""').matchAll(/((?:\.\.\/)+|parent-item\(\)\/)([\p{L}\p{M}\p{So}\u200d_@#][\p{L}\p{M}\p{So}\u200d\p{N}_-]*(?:\/[\p{L}\p{M}\p{So}\u200d_@#][\p{L}\p{M}\p{So}\u200d\p{N}_-]*)*)/gu)) {
        let outer = loop;
        for (let level = match[1].startsWith("..") ? match[1].length / 3 : 1; level > 0 && outer; level--) outer = parentLoop(outer);
        const base = scopeOf(outer);
        if (base) found.push(`\${${base.slice(2, -1)}.${match[2].replace(/\//g, ".")}}`);
      }
    }
    return found;
  };

  for (const loop of loops) {
    const source = scopeOf(loop);
    if (source) add(source, true);
  }
  for (const rule of active) {
    const looping = loops.includes(rule), loop = looping ? rule : parentLoop(rule);
    const key = (value: unknown) => typeof value === "string" && /^[\w@#-]+$/.test(value) ? `./${value}` : value;
    const reads = looping ? [key(rule.groupBy), key(rule.sortBy), rule.itemExpression, ...Object.values(isObject(rule.variables) ? rule.variables : {})]
      : [rule.condition, rule.otherwise, ...(Array.isArray(rule.whens) ? rule.whens : []).flatMap((item: any) => [item?.condition, item?.source])];
    for (const reference of reads.filter(Boolean).flatMap(value => read(value, loop))) add(reference, false);
    if (looping || "constant" in rule) continue;
    const source = rule.select || rule.source, direct =typeof source === "string" && /^(?:\$\{[^{}]+\}|\.\/[\w/-]+)$/.test(source.trim());
    if (rule.operator === "choose" && rule.whens?.length) continue;
    for (const reference of read(source, loop)) add(reference, rule.operator === "copy-of", direct && !rule.functions?.length ? String(rule.targetType || "").replace(/\[\]$/, "") : "");
  }

  const build = (node: Node, name: string, position: number): unknown => {
    const type = node.type.split("|").find(item => item && item !== "null")?.replace(/\[\]$/, "") || "";
    const one = (index: number): unknown => node.children.size ? Object.fromEntries([...node.children].map(([key, child]) => [key, build(child, key, index)]))
      : /^(?:object|complex)$/.test(type) ? {} : scalar(/^(?:|any|array|json)$/.test(type) ? guess(name) : type, name, index);
    return node.items ? Array.from({ length: node.items }, (_, index) => one(index + 1)) : one(position);
  };
  return root.items ? build(root, "", 1) : Object.fromEntries([...root.children].map(([key, child]) => [key, build(child, key, 1)]));
}

/** undefined when a JSON sample cannot describe the source (XSD and stylesheet mappings). */
export function mappingSampleInput(config: any, rules: any[], sourceSchemaText?: string, sources: Source[] = []): unknown {
  let schema = sourceSchemaText || config.sourceSchema;
  if (config.xmlStylesheet || config.generatedXmlBinding || config.xmlSource || config.sampleSource?.format === "xml") return undefined;
  if (typeof schema === "string") {
    if (schema.trimStart().startsWith("<")) return undefined;
    try { schema = JSON.parse(schema); } catch { schema = undefined; }
  }
  if (isObject(schema) && ["properties", "items", "$ref", "allOf", "oneOf", "anyOf"].some(key => has(schema, key))) return schemaSample(schema, usageOf(activeRules(rules)));
  const sample = rulesSample(rules, sources);
  return isObject(sample) && !Object.keys(sample).length ? undefined : sample;
}
