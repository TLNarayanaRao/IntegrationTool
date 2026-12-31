// What the mapping assistant needs to calculate a value: the source fields it reads,
// the properties it uses, and the process data made from the values typed to try it.
import { eachText, propertyReferences } from "./propertyNames";

export type PreviewProperty = { key: string; value?: unknown; data_type?: string };
export type TryValue = { path: string; type?: string; text: string };

/** The source fields a value reads, in the order written. Properties are known already, so they are left out. */
export function sourceReferences(value: unknown): string[] {
  const found = new Set<string>();
  let previousXml = false;
  eachText(value, text => {
    for (const match of text.matchAll(/\$\{([^{}]+)\}/g)) {
      const path = match[1].trim();
      if (!/^(?:properties|connections|context|tasks)\./.test(path)) found.add(path);
    }
    // An XPath location reads the previous activity's XML.
    if (/xpath[12]?\(\s*(?:"(?:[^"\\]|\\.)*\/|'(?:[^'\\]|\\.)*\/)/i.test(text) && !/\$\{/.test(text)) previousXml = true;
  });
  if (previousXml) found.add("last");
  return [...found];
}

/** The properties a value needs, and the ones those refer to. A password never leaves the project for a preview. */
export function previewProperties(value: unknown, properties: PreviewProperty[]): { used: PreviewProperty[]; secret: string[]; missing: string[] } {
  const byKey = new Map(properties.map(item => [item.key, item])), keys = new Set(byKey.keys());
  const seen = new Set<string>(), used: PreviewProperty[] = [], secret: string[] = [], missing: string[] = [];
  const queue = propertyReferences(value, keys);
  for (let index = 0; index < queue.length; index++) {
    const key = queue[index];
    if (seen.has(key)) continue;
    seen.add(key);
    const property = byKey.get(key);
    if (!property) missing.push(key);
    else if (property.data_type === "password") secret.push(key);
    else { used.push(property); queue.push(...propertyReferences(property.value, keys)); }
  }
  return { used, secret, missing };
}

/** The typed text as data of the field's type. Text that does not fit the type stays text. */
export function tryValue(text: string, type = "any"): unknown {
  const trimmed = text.trim(), kind = type.toLowerCase().replace(/^xs[d]?:/, "");
  if (/^(?:number|integer|int|long|short|byte|decimal|double|float|nonnegativeinteger|positiveinteger)$/.test(kind)) {
    const number = Number(trimmed);
    return trimmed && Number.isFinite(number) && (!/^-?\d+$/.test(trimmed) || Number.isSafeInteger(number)) ? number : text;
  }
  if (kind === "boolean" && /^(?:true|false)$/i.test(trimmed)) return trimmed.toLowerCase() === "true";
  if (/^[[{]/.test(trimmed)) try { return JSON.parse(trimmed); } catch { /* Ordinary text can start with a bracket. */ }
  return text;
}

const roots = new Set(["input", "last", "activities", "vars"]);
const steps = (path: string): Array<string | number> => [...path.matchAll(/([^.[\]]+)|\[(-?\d+)\]/g)].map(match => match[2] === undefined ? match[1] : Number(match[2]));

/** The process data a mapping sees when each field holds its typed value. The first item of a list is [1]. */
export function tryDocument(values: TryValue[]): Record<string, unknown> {
  const document: any = Object.create(null);
  // A whole record before its own fields, so a field typed separately wins.
  for (const { path, type, text } of [...values].sort((left, right) => left.path.length - right.path.length)) {
    let parts = steps(path);
    if (!parts.length) continue;
    if (!roots.has(String(parts[0]))) parts = ["activities", parts[0], "output", ...parts.slice(1)];
    let target = document;
    parts.forEach((part, index) => {
      const key = typeof part === "number" ? (part < 1 ? 0 : Math.min(part, 1000) - 1) : part;
      if (index === parts.length - 1) target[key] = tryValue(text, type);
      else {
        if (target[key] === null || typeof target[key] !== "object") target[key] = typeof parts[index + 1] === "number" ? [] : Object.create(null);
        target = target[key];
      }
    });
  }
  return document;
}

/** The text a field had in the last Studio run, when it is a field of the task's input. */
export function lastRunText(path: string, input: unknown, inputRoots: string[]): string {
  const root = inputRoots.find(name => name && path.startsWith(name + "."));
  if (!root) return "";
  let value: any = input;
  for (const part of steps(path.slice(root.length + 1))) {
    if (value === null || typeof value !== "object") return "";
    value = typeof part === "number" ? value[part < 0 ? value.length + part : part - 1] : Object.prototype.hasOwnProperty.call(value, part) ? value[part] : undefined;
  }
  return value === undefined || value === null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** The first argument still to be filled in after picking a function, such as $value. */
export function openPlaceholder(expression: string): string {
  return expression.replace(/"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'/g, " ").match(/\$[A-Za-z_]\w*/)?.[0] || "";
}

/** A calculated value for the Result line: the text itself, and what kind of data it is. */
export function previewText(value: unknown): { text: string; kind: string } {
  if (value === null || value === undefined) return { text: "null", kind: "no value" };
  if (typeof value === "string") return value ? { text: value, kind: "text" } : { text: "(empty)", kind: "empty text" };
  if (typeof value === "object") return { text: JSON.stringify(value, null, 2), kind: Array.isArray(value) ? `list of ${value.length}` : "object" };
  return { text: String(value), kind: typeof value === "boolean" ? "true/false" : "number" };
}
