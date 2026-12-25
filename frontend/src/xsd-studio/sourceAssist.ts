/** Colors and suggestions for the source editor. */
import type { SchemaFormat, SchemaModel } from "./model";
import { DRAFT } from "./jsonModel";

export type Token = { text: string; kind?: "tag" | "name" | "string" | "comment" | "number" };
const XML = /(<!--[\s\S]*?-->)|(<[/?]?[\w:.-]+|\??\/?>)|("[^"<]*"|'[^'<]*')|([\w:.-]+(?=\s*=))/g;
const JSON_TOKENS = /("(?:\\.|[^"\\\n])*"(?=\s*:))|("(?:\\.|[^"\\\n])*")|(-?\d[\d.eE+-]*|\btrue\b|\bfalse\b|\bnull\b)/g;
export function tokens(text: string, format: SchemaFormat): Token[] {
  const found: Token[] = [], kinds: Token["kind"][] = format === "xsd" ? ["comment", "tag", "string", "name"] : ["tag", "string", "number"];
  let last = 0;
  for (const match of text.matchAll(format === "xsd" ? XML : JSON_TOKENS)) {
    if (match.index > last) found.push({ text: text.slice(last, match.index) });
    found.push({ text: match[0], kind: kinds[match.slice(1).findIndex(item => item !== undefined)] });
    last = match.index + match[0].length;
  }
  found.push({ text: text.slice(last) });
  return found;
}

export type Suggestion = { label: string; hint: string; from: number; to: number; insert: string; caret: number };
const at = (label: string, hint: string, from: number, to: number, snippet: string): Suggestion => {
  const caret = snippet.indexOf("|");
  return { label, hint, from, to, insert: snippet.replace("|", ""), caret: from + (caret < 0 ? snippet.length : caret) };
};
const match = (label: string, typed: string) => label.toLowerCase().includes(typed.toLowerCase());
const ELEMENTS: [string, string, string][] = [
  ["element", "A field with a type", 'element name="|" type="$string"/>'], ["complexType", "A structure with fields", "complexType>\n  <$sequence>\n    |\n  </$sequence>\n</$complexType>"],
  ["sequence", "Fields in this order", "sequence>|</$sequence>"], ["choice", "One of these fields", "choice>|</$choice>"], ["all", "Fields in any order", "all>|</$all>"],
  ["attribute", "An attribute", 'attribute name="|" type="$string"/>'], ["simpleType", "A value with restrictions", 'simpleType>\n  <$restriction base="$string">\n    |\n  </$restriction>\n</$simpleType>'],
  ["enumeration", "An allowed value", 'enumeration value="|"/>'], ["pattern", "A regular expression", 'pattern value="|"/>'], ["minLength", "Shortest length", 'minLength value="|"/>'],
  ["maxLength", "Longest length", 'maxLength value="|"/>'], ["minInclusive", "Smallest value", 'minInclusive value="|"/>'], ["maxInclusive", "Largest value", 'maxInclusive value="|"/>'],
  ["annotation", "A description", "annotation>\n  <$documentation>|</$documentation>\n</$annotation>"], ["any", "Any element", 'any minOccurs="0" processContents="lax"/>|'],
  ["import", "Use another namespace", 'import namespace="|" schemaLocation=""/>'], ["include", "Use another file", 'include schemaLocation="|"/>'],
];
const ATTRIBUTES: Record<string, string[]> = {
  element: ["name", "type", "minOccurs", "maxOccurs", "ref", "default", "fixed", "nillable"], attribute: ["name", "type", "use", "ref", "default", "fixed"], schema: ["targetNamespace", "elementFormDefault", "attributeFormDefault"],
  complexType: ["name", "mixed", "abstract"], simpleType: ["name"], restriction: ["base"], extension: ["base"], sequence: ["minOccurs", "maxOccurs"], choice: ["minOccurs", "maxOccurs"], all: ["minOccurs"], any: ["namespace", "processContents", "minOccurs", "maxOccurs"],
};
const VALUES: Record<string, string[]> = { minOccurs: ["0", "1"], maxOccurs: ["unbounded", "1"], use: ["required", "optional", "prohibited"], elementFormDefault: ["qualified", "unqualified"], attributeFormDefault: ["unqualified", "qualified"],
  nillable: ["true", "false"], mixed: ["true", "false"], abstract: ["true", "false"], processContents: ["lax", "strict", "skip"] };

function xmlSuggestions(text: string, caret: number, model: SchemaModel | undefined, asked: boolean): Suggestion[] {
  const before = text.slice(0, caret), open = before.lastIndexOf("<"), prefix = text.match(/<([\w.-]+:)?schema\b/)?.[1] || "";
  const indent = before.slice(before.lastIndexOf("\n") + 1).match(/^\s*/)![0];
  const snippet = (value: string) => value.replace(/\$/g, prefix).replace(/\n/g, "\n" + indent);
  if (open <= before.lastIndexOf(">") || before.startsWith("<!--", open)) {
    return asked ? ELEMENTS.map(([label, hint, value]) => at(prefix + label, hint, caret, caret, "<" + prefix + snippet(value))) : [];
  }
  const tag = before.slice(open), closing = tag.match(/^<\/([\w:.-]*)$/), name = tag.match(/^<([\w:.-]*)$/);
  if (closing) {
    const stack: string[] = [];
    for (const [, close, item, self] of before.slice(0, open).replace(/<!--[\s\S]*?-->/g, "").matchAll(/<(\/?)([\w:.-]+)(?:"[^"]*"|'[^']*'|[^<>"'])*?(\/?)>/g)) { if (close) stack.pop(); else if (!self) stack.push(item); }
    const last = stack.pop();
    return last && last !== closing[1] ? [at(`/${last}`, "Close this tag", open + 2, caret, last + ">")] : [];
  }
  if (name) return ELEMENTS.filter(([label]) => match(prefix + label, name[1])).map(([label, hint, value]) => at(prefix + label, hint, open + 1, caret, prefix + snippet(value)));
  const value = tag.match(/([\w:.-]+)\s*=\s*"([^"]*)$/);
  if (value) {
    const start = caret - value[2].length, own = model?.namespace && text.match(new RegExp(`xmlns:([\\w.-]+)="${model.namespace.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}"`))?.[1];
    const options = ["type", "base", "itemType"].includes(value[1])
      ? (model?.types() || []).filter(item => !["object", "any"].includes(item.value)).map(item => item.value.startsWith("#") ? (own ? own + ":" : "") + item.label : prefix + item.value) : VALUES[value[1]] || [];
    const rest = text.slice(caret).match(/^[^"\s<>]*/)![0].length;
    return options.filter(item => match(item, value[2]) && item !== value[2]).map(item => at(item, value[1], start, caret + rest, item));
  }
  const attribute = tag.match(/\s([\w:.-]*)$/), local = tag.match(/^<(?:[\w.-]+:)?([\w.-]+)/)?.[1] || "";
  if (!attribute || (tag.match(/"/g) || []).length % 2) return [];
  return (ATTRIBUTES[local] || []).filter(item => match(item, attribute[1]) && !new RegExp(`\\s${item}\\s*=`).test(tag)).map(item => at(item, local, caret - attribute[1].length, caret, `${item}="|"`));
}

const KEYS: [string, string, string][] = [
  ["type", "Kind of value", '"|"'], ["properties", "Fields of an object", "{|}"], ["required", "Fields that must be there", '["|"]'], ["items", "What a list holds", "{|}"], ["description", "What it means", '"|"'],
  ["enum", "Allowed values", '["|"]'], ["format", "date, email …", '"|"'], ["pattern", "Regular expression", '"|"'], ["minLength", "Shortest length", "|1"], ["maxLength", "Longest length", "|100"], ["minimum", "Smallest value", "|0"], ["maximum", "Largest value", "|100"],
  ["minItems", "Fewest items", "|1"], ["maxItems", "Most items", "|10"], ["additionalProperties", "Allow other fields", "false|"], ["$ref", "Use a shared type", '"|"'], ["$defs", "Shared types", "{|}"], ["oneOf", "Exactly one of these", "[|]"], ["anyOf", "One or more of these", "[|]"], ["allOf", "All of these", "[|]"],
  ["title", "A short name", '"|"'], ["default", "Value when absent", '"|"'], ["const", "Always this value", '"|"'], ["$schema", "JSON Schema version", `"${DRAFT}"|`],
];
const JSON_VALUES: Record<string, string[]> = { type: ["string", "integer", "number", "boolean", "object", "array", "null"], format: ["date", "date-time", "time", "email", "uuid", "uri", "hostname", "ipv4"], $schema: [DRAFT] };
function jsonSuggestions(text: string, caret: number, model: SchemaModel | undefined): Suggestion[] {
  const line = text.slice(text.lastIndexOf("\n", caret - 1) + 1, caret), typed = line.match(/"([^"\\]*)$/);
  if (!typed || (line.match(/"/g) || []).length % 2 === 0) return [];
  const start = caret - typed[1].length, closed = text[caret] === '"' ? 1 : 0, before = text.slice(0, start - 1).trimEnd();
  const inList = before.endsWith("[") || /\[[^\]{}]*,$/.test(before);
  const key = before.endsWith(":") ? before.match(/"([^"]+)"\s*:$/)?.[1] : inList ? before.match(/"([^"]+)"\s*:\s*\[[^\]{}]*$/)?.[1] : undefined;
  if (key || inList || before.endsWith(":")) {
    const options = key === "$ref" ? (model?.globals() || []).filter(item => item.kind === "type").map(item => `#/${(JSON.parse(item.path) as string[])[0]}/${item.name.replace(/~/g, "~0").replace(/\//g, "~1")}`) : JSON_VALUES[key || ""] || [];
    return options.filter(item => match(item, typed[1]) && item !== typed[1]).map(item => at(item, key!, start, caret + closed, item + '"|'));
  }
  // The names under "properties" and "$defs" are the person's own.
  let depth = 0, holder = "";
  for (let index = before.length - 1; index >= 0; index -= 1) {
    if (before[index] === "}" || before[index] === "]") depth += 1;
    else if (before[index] === "{" || before[index] === "[") { if (!depth) { holder = before.slice(Math.max(0, index - 200), index).match(/"([^"]+)"\s*:\s*$/)?.[1] || ""; break; } depth -= 1; }
  }
  if (["properties", "$defs", "definitions", "patternProperties"].includes(holder)) return [];
  const colon = /^"?\s*:/.test(text.slice(caret));
  return KEYS.filter(([label]) => match(label, typed[1]) && !(colon && label === typed[1])).map(([label, hint, value]) => at(label, hint, start, caret + (colon ? 0 : closed), colon ? label : `${label}": ${value}`));
}
export const suggestions = (format: SchemaFormat, text: string, caret: number, model?: SchemaModel, asked = false) =>
  (format === "xsd" ? xmlSuggestions(text, caret, model, asked) : jsonSuggestions(text, caret, model)).slice(0, 40);
