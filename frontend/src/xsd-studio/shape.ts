/** Create schemas with little typing: from an outline, from samples, or from a schema of the other format.
 * Everything becomes one simple description first, and that writes either format. */
import { DRAFT, JsonModel, parseJson } from "./jsonModel";
import { cleanFacets, freeName, SchemaEditError, xmlName, type Facets, type SchemaFormat, type SchemaModel } from "./model";
import { XS, XsdModel } from "./xsdModel";

export type Shape = {
  name: string; type: string; min: number; max: number | null; attribute?: boolean; doc?: string; facets?: Facets; nillable?: boolean;
  /** Fields of an object, or the options of a choice. */
  kids?: Shape[]; choice?: boolean;
  /** Text next to attributes: the type of that text. */
  text?: string;
  /** Inside a repeated group: the group repeats, not the field alone. */
  grouped?: boolean;
};
export type Created = { shapes: Shape[]; notes: string[]; namespace?: string };

const escape = (text: string) => text.replace(/[&<>"]/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[char]!);
const shape = (name: string, type: string, more: Partial<Shape> = {}): Shape => ({ name, type, min: 1, max: 1, ...more });

// Outline ----------------------------------------------------------------------
const ALIASES: Record<string, string> = { str: "string", text: "string", varchar: "string", char: "string", bool: "boolean", number: "decimal", numeric: "decimal", money: "decimal",
  float: "double", datetime: "dateTime", timestamp: "dateTime", uri: "anyURI", url: "anyURI", binary: "base64Binary", bigint: "long" };
const KNOWN = new Set(["string", "integer", "int", "long", "short", "decimal", "double", "boolean", "date", "dateTime", "time", "anyURI", "base64Binary", "email", "uuid",
  "positiveInteger", "nonNegativeInteger", "token", "duration", "object", "any"]);
export const typeName = (text: string) => ALIASES[text.toLowerCase()] || [...KNOWN].find(item => item.toLowerCase() === text.toLowerCase()) || "";

/** One field as people type it: `name: type`, with ? * + for the count, "A" | "B" for allowed values and // for a description. */
export function parseField(line: string): Shape {
  let text = line.trim(), doc = "";
  const comment = text.match(/(?:^|\s)\/\/\s*(.*)$/);
  if (comment) { doc = comment[1].trim(); text = text.slice(0, comment.index).trim(); }
  const attribute = text.startsWith("@");
  if (attribute) text = text.slice(1);
  const found = text.match(/^([\p{L}_#$][\p{L}\p{N}._$-]*|"[^"]+")\s*(\?|\*|\+|\{\s*\d+\s*(?:,\s*\d*\s*)?\}|\[\])?\s*(?::\s*|\s+|$)(.*)$/u);
  if (!found) throw new SchemaEditError(`"${line.trim()}" is not a field. Write a name, then a type, for example: quantity: integer`);
  const field = shape(found[1].replace(/^"|"$/g, ""), "string", { ...(doc ? { doc } : {}), ...(attribute ? { attribute } : {}) });
  let type = found[3].trim(), count = found[2] || "";
  const tail = type.match(/^(.*?[^\s|])\s*(\?|\*|\+|\[\]|\{\s*\d+\s*(?:,\s*\d*\s*)?\})$/);
  if (!count && tail && !type.endsWith('"')) { type = tail[1]; count = tail[2]; }
  if (count === "?") field.min = 0;
  else if (count === "*" || count === "[]") { field.min = 0; field.max = null; }
  else if (count === "+") field.max = null;
  else if (count) {
    const [, low, comma, high] = count.match(/(\d+)\s*(,)?\s*(\d*)/)!;
    field.min = Number(low); field.max = comma ? high ? Number(high) : null : Number(low);
    if (field.max !== null && field.max < field.min) throw new SchemaEditError(`${field.name}: the smallest count is larger than the largest.`);
  }
  if (attribute) field.max = 1;
  if (/^["']/.test(type) || type.includes("|")) {
    field.facets = { enum: (type.match(/"[^"]*"|'[^']*'|[^|]+/g) || []).map(item => item.trim().replace(/^["']|["']$/g, "")).filter(Boolean) };
  } else if (type === "choice") { field.choice = true; field.type = "object"; field.kids = []; }
  else if (type) {
    const parsed = type.match(/^([A-Za-z]+)\s*(?:\(\s*([^)]*)\s*\))?$/), name = parsed && typeName(parsed[1]);
    if (!name) throw new SchemaEditError(`${field.name}: "${type}" is not a known type. Use string, integer, decimal, boolean, date, dateTime or time.`);
    field.type = name;
    const limits = parsed![2]?.split(/\.\.|,/).map(item => item.trim());
    if (limits) {
      if (limits.some(item => item && !/^-?\d+(?:\.\d+)?$/.test(item))) throw new SchemaEditError(`${field.name}: use numbers in the brackets, for example string(1..50).`);
      const number = !["string", "token", "anyURI", "email", "uuid"].includes(name), [low, high] = limits.length > 1 ? limits : ["", limits[0]];
      field.facets = cleanFacets(number ? { minInclusive: low, maxInclusive: high } : { minLength: low, maxLength: high });
    }
  }
  return field;
}
export function outlineShapes(text: string): Created {
  const roots: Shape[] = [], stack: { indent: number; field: Shape }[] = [];
  text.split(/\r?\n/).forEach((line, index) => {
    if (!line.trim() || /^\s*(?:#(?![\p{L}])|\/\/)/u.test(line)) return;
    const indent = line.match(/^[ \t]*/)![0].replace(/\t/g, "    ").length;
    let field: Shape;
    try { field = parseField(line.replace(/^(\s*)[-•]\s+/, "$1")); } catch (error) { throw Object.assign(error as Error, { line: index + 1 }); }
    while (stack.length && stack[stack.length - 1].indent >= indent) stack.pop();
    const parent = stack[stack.length - 1]?.field;
    if (parent) {
      if (parent.attribute) throw Object.assign(new SchemaEditError(`${parent.name}: an attribute cannot hold fields.`), { line: index + 1 });
      if (!parent.kids) {
        if (parent.type !== "string" && parent.type !== "object" || parent.facets) {
          // A typed value may carry attributes, but no fields.
          if (!field.attribute || parent.facets) throw Object.assign(new SchemaEditError(`${parent.name}: a ${parent.type} cannot hold fields. Remove its type.`), { line: index + 1 });
          parent.text = parent.type;
        }
        parent.type = "object"; parent.kids = [];
      } else if (parent.text && !field.attribute) throw Object.assign(new SchemaEditError(`${parent.name}: a value with attributes cannot hold fields.`), { line: index + 1 });
      if (parent.kids.some(item => item.name === field.name && !!item.attribute === !!field.attribute)) throw Object.assign(new SchemaEditError(`${parent.name} already has a field named ${field.name}.`), { line: index + 1 });
      parent.kids.push(field);
    } else roots.push(field);
    stack.push({ indent, field });
  });
  if (!roots.length) throw new SchemaEditError("Type at least one name.");
  return { shapes: roots, notes: [] };
}
/** The outline that describes a schema, to continue editing by typing. */
export function toOutline(shapes: Shape[], depth = 0): string {
  return shapes.map(item => {
    const count = item.min === 1 && item.max === 1 ? "" : item.min === 0 && item.max === 1 ? "?" : item.max === null && item.min < 2 ? item.min ? "+" : "*" : `{${item.min},${item.max ?? ""}}`;
    const limits = item.facets?.maxLength || item.facets?.minLength ? `(${item.facets.minLength || ""}..${item.facets.maxLength || ""})` : item.facets?.maxInclusive || item.facets?.minInclusive ? `(${item.facets.minInclusive || ""}..${item.facets.maxInclusive || ""})` : "";
    const type = item.choice ? ": choice" : item.kids ? item.text ? `: ${item.text}` : "" : item.facets?.enum ? `: ${item.facets.enum.map(value => `"${value}"`).join(" | ")}` : `: ${item.type}${limits}`;
    const name = /^[\p{L}_$][\p{L}\p{N}._$-]*$/u.test(item.name) ? item.name : `"${item.name}"`;
    return `${"  ".repeat(depth)}${item.attribute ? "@" : ""}${name}${count}${type}${item.doc ? `  // ${item.doc.replace(/\s+/g, " ")}` : ""}${item.kids?.length ? "\n" + toOutline(item.kids, depth + 1) : ""}`;
  }).join("\n");
}

// Samples ----------------------------------------------------------------------
const isDate = (text: string) => /^\d{4}-\d{2}-\d{2}$/.test(text) && !Number.isNaN(Date.parse(text + "T00:00:00Z")) && new Date(text + "T00:00:00Z").toISOString().startsWith(text);
function textType(text: string, typed: boolean): string {
  if (isDate(text)) return "date";
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/.test(text) && isDate(text.slice(0, 10))) return "dateTime";
  if (/^[a-z][a-z0-9+.-]*:\/\/\S+$/i.test(text)) return "anyURI";
  if (typed) return "string"; // JSON already says whether a value is text or a number.
  if (/^(?:true|false)$/.test(text)) return "boolean";
  if (/^[+-]?(?:0|[1-9]\d*)$/.test(text)) return "integer"; // 007 is a code, not a number.
  if (/^[+-]?(?:0|[1-9]\d*)?\.\d+$/.test(text)) return "decimal";
  if (/^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$/.test(text)) return "double";
  if (/^\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/.test(text)) return "time";
  return "string";
}
function commonType(types: string[]): string {
  const found = [...new Set(types)];
  if (!found.length) return "string";
  if (found.length === 1) return found[0];
  if (found.every(type => ["integer", "decimal", "double"].includes(type))) return found.includes("double") ? "double" : "decimal";
  return "string";
}
const isMap = (value: unknown): value is Record<string, any> => !!value && typeof value === "object" && !Array.isArray(value) && !("rawJSON" in value);

function jsonShape(name: string, values: unknown[], notes: Set<string>): Shape {
  const nillable = values.includes(null), present = values.filter(value => value !== null);
  if (present.some(Array.isArray)) {
    const lists = present.filter(Array.isArray) as unknown[][];
    if (lists.length < present.length) notes.add(`${name}: sometimes a list and sometimes a single value. It is described as a list.`);
    const items = [...lists.flat(1), ...present.filter(value => !Array.isArray(value))];
    if (items.some(Array.isArray)) {
      notes.add(`${name}: a list inside a list. The inner list is named "item".`);
      return shape(name, "object", { min: 0, max: null, kids: [{ ...jsonShape("item", items, notes), min: 0, max: null }] });
    }
    return { ...jsonShape(name, items, notes), min: 0, max: null };
  }
  const maps = present.filter(isMap);
  if (maps.length) {
    if (maps.length < present.length) notes.add(`${name}: sometimes an object and sometimes a simple value. It is described as an object.`);
    const keys = [...new Set(maps.flatMap(value => Object.keys(value)))];
    return shape(name, "object", { nillable, kids: keys.map(key => {
      const having = maps.filter(value => Object.prototype.hasOwnProperty.call(value, key)), field = jsonShape(key, having.map(value => value[key]), notes);
      return { ...field, min: having.length === maps.length ? field.max === null ? 0 : 1 : 0 };
    }) });
  }
  if (!present.length) { if (nillable) notes.add(`${name}: only null in the sample, so its type is set to string.`); return shape(name, "string", { nillable }); }
  const types = present.map(value => typeof value === "boolean" ? "boolean" : typeof value === "string" ? textType(value, true)
    : /[eE]/.test(String((value as any)?.rawJSON ?? value)) ? "double" : /\./.test(String((value as any)?.rawJSON ?? value)) ? "decimal" : "integer");
  const kinds = new Set(present.map(value => typeof value === "object" ? "number" : typeof value));
  if (kinds.size > 1) notes.add(`${name}: values of different types. It is described as string.`);
  return shape(name, kinds.size > 1 ? "string" : commonType(types), { nillable });
}
export function jsonShapes(text: string, name = "root"): Created {
  let value: unknown;
  try { value = parseJson(text); } catch (error) { throw new SchemaEditError(`The sample is not valid JSON: ${error instanceof Error ? error.message : error}`); }
  const notes = new Set<string>();
  return { shapes: [jsonShape(name, [value], notes)], notes: [...notes] };
}

const elements = (node: Element) => Array.from(node.childNodes).filter((item): item is Element => item.nodeType === 1);
const localName = (node: Element) => node.localName || node.tagName;
function xmlShape(nodes: Element[], notes: Set<string>): Shape {
  const name = localName(nodes[0]), attributes = new Map<string, string[]>();
  let nillable = false;
  for (const node of nodes) for (const item of Array.from(node.attributes)) {
    if (item.name === "xmlns" || item.name.startsWith("xmlns:")) continue;
    if (item.namespaceURI === "http://www.w3.org/2001/XMLSchema-instance") { if (item.localName === "nil") nillable = true; continue; }
    if (item.name.includes(":")) { notes.add(`The attribute ${item.name} belongs to another namespace. It is described without its prefix.`); }
    const key = item.localName || item.name;
    attributes.set(key, [...attributes.get(key) || [], item.value]);
  }
  const fields = [...attributes].map(([key, values]) => shape(key, commonType(values.map(value => textType(value, false))), { attribute: true, min: values.length === nodes.length ? 1 : 0 }));
  const rows = nodes.map(elements), all = rows.flat();
  const own = (node: Element) => Array.from(node.childNodes).filter(item => item.nodeType === 3 || item.nodeType === 4).map(item => item.nodeValue || "").join("").trim();
  if (!all.length) {
    const values = nodes.map(own).filter(Boolean), type = values.length < nodes.length && commonType(values.map(value => textType(value, false))) !== "string" && !nillable
      ? "string" : commonType(values.map(value => textType(value, false)));
    return fields.length ? shape(name, "object", { kids: fields, text: type, nillable }) : shape(name, type, { nillable });
  }
  if (nodes.some(own)) notes.add(`${name}: text between its fields is not described. Add mixed="true" in Source if you need it.`);
  const names = [...new Set(all.map(localName))];
  if (new Set(all.map(node => node.namespaceURI || "")).size > 1) notes.add("The sample uses several namespaces. All fields are described in one; import a schema per namespace if you need them apart.");
  const order = new Map(names.map((key, index) => [key, index]));
  const mixedOrder = rows.some(row => row.some((node, index) => index > 0 && order.get(localName(node))! < order.get(localName(row[index - 1]))!));
  const kids = names.map(key => {
    const counts = rows.map(row => row.filter(node => localName(node) === key).length);
    return { ...xmlShape(all.filter(node => localName(node) === key), notes), min: Math.min(...counts) ? 1 : 0, max: Math.max(...counts) > 1 ? null : 1 };
  });
  if (mixedOrder) notes.add(`${name}: its fields come in a varying order, so any order is allowed.`);
  return shape(name, "object", { nillable, kids: mixedOrder ? [shape("choice", "object", { choice: true, min: 0, max: null, kids: kids.map(item => ({ ...item, min: 1, max: 1 })) }), ...fields] : [...kids, ...fields] });
}
export function xmlShapes(text: string): Created {
  if (/<!\s*(?:DOCTYPE|ENTITY)\b/i.test(text)) throw new SchemaEditError("Remove the DOCTYPE from the sample.");
  const doc = new DOMParser().parseFromString(text.trim(), "application/xml");
  if (doc.getElementsByTagName("parsererror").length || !doc.documentElement) throw new SchemaEditError("The sample is not well-formed XML. Check that every tag is closed.");
  const notes = new Set<string>();
  return { shapes: [xmlShape([doc.documentElement], notes)], notes: [...notes], namespace: doc.documentElement.namespaceURI || "" };
}
export function csvShapes(text: string, name = "rows"): Created {
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/).filter(line => line.trim());
  if (!lines.length) throw new SchemaEditError("Paste a header line and at least one row.");
  const separator = [",", ";", "\t", "|"].sort((a, b) => lines[0].split(b).length - lines[0].split(a).length)[0];
  const cells = (line: string) => {
    const found: string[] = [];
    let cell = "", quoted = false;
    for (let index = 0; index < line.length; index += 1) {
      const char = line[index];
      if (quoted && char === '"' && line[index + 1] === '"') { cell += '"'; index += 1; }
      else if (char === '"' && (quoted || !cell.trim())) quoted = !quoted;
      else if (char === separator && !quoted) { found.push(cell.trim()); cell = ""; } else cell += char;
    }
    return [...found, cell.trim()];
  };
  const header = cells(lines[0]), rows = lines.slice(1, 1001).map(cells), names: string[] = [];
  for (const title of header) names.push(freeName(title || "column", names));
  return { notes: lines.length > 1 ? [] : ["There is only a header line, so every column is text."], shapes: [shape(name, "object", { kids: [shape("row", "object", { min: 0, max: null, kids: names.map((key, index) => {
    const values = rows.map(row => row[index] ?? "").filter(Boolean);
    return shape(key, commonType(values.map(value => textType(value, false))), { min: values.length === rows.length && rows.length ? 1 : 0 });
  }) })] })] };
}

// Writing ----------------------------------------------------------------------
const XSD_TYPES: Record<string, string> = { number: "decimal", email: "string", uuid: "string", any: "anyType", null: "string" };
/** The restrictions XML Schema allows for the type of a field. */
function xsdFacets(item: Shape, notes: string[]) {
  const text = ["string", "token", "anyURI", "email", "uuid", "normalizedString", "base64Binary", "NMTOKEN", "NCName", "Name", "language", "hexBinary"].includes(item.type) || !item.type;
  const facets = Object.entries(cleanFacets(item.facets || {})).filter(([key]) => !["minItems", "maxItems", "multipleOf"].includes(key));
  const allowed = facets.filter(([key, value]) => {
    if (key === "pattern") return item.type !== "any" && item.type !== "object";
    if (key === "enum") return text || INTEGER.test(item.type) && (value as string[]).every(entry => /^-?\d+$/.test(entry)) || ["decimal", "double", "float", "number"].includes(item.type) || (value as string[]).every(entry => textType(entry, false) === item.type) && item.type !== "boolean";
    return text ? /ength$/.test(key) : /clusive$|Digits$/.test(key) && !["boolean", "any", "object", "null"].includes(item.type);
  });
  if (allowed.length < facets.length) notes.push(`${item.name}: some of its restrictions are not possible for the type ${item.type} and were left out.`);
  return allowed;
}
export function writeXsd(created: Created, options: { root?: string; namespace?: string } = {}): { text: string; notes: string[] } {
  const notes = [...created.notes], lines: string[] = [], namespace = options.namespace ?? created.namespace ?? "";
  let shapes = created.shapes;
  // {"order": {…}}: the one key is the document element.
  if (shapes.length === 1 && shapes[0].name === "root" && shapes[0].kids?.length === 1 && !options.root && shapes[0].kids[0].max === 1 && !shapes[0].kids[0].choice) shapes = shapes[0].kids;
  const nameOf = (name: string, taken: string[]) => {
    const valid = xmlName(name.replace(/^[@#]/, "")) || "field", free = freeName(valid, taken);
    if (free !== name && !/^[@#]/.test(name)) notes.push(`"${name}" is not possible as an XML name here, so it became "${free}".`);
    taken.push(free);
    return free;
  };
  const doc = (item: Shape, pad: string) => item.doc && lines.push(`${pad}<xs:annotation>`, `${pad}  <xs:documentation>${escape(item.doc)}</xs:documentation>`, `${pad}</xs:annotation>`);
  const write = (item: Shape, depth: number, taken: string[], global = false, choice = false) => {
    const pad = "  ".repeat(depth), min = choice ? 1 : item.min, occurs = global ? "" : `${min !== 1 ? ` minOccurs="${min}"` : ""}${item.max !== 1 ? ` maxOccurs="${item.max ?? "unbounded"}"` : ""}`;
    if (item.choice) {
      lines.push(`${pad}<xs:choice${occurs}>`);
      const names: string[] = taken;
      for (const kid of item.kids || []) write(kid, depth + 1, names, false, true);
      lines.push(`${pad}</xs:choice>`);
      return;
    }
    const tag = item.attribute ? "attribute" : "element", name = nameOf(item.name, taken), type = (value: string) => `xs:${XSD_TYPES[value] || value}`;
    const open = `${pad}<xs:${tag} name="${escape(name)}"`, more = item.attribute ? item.min ? ' use="required"' : "" : `${occurs}${item.nillable ? ' nillable="true"' : ""}`;
    const facets = xsdFacets(item, notes);
    if (item.kids) {
      lines.push(`${open}${more}>`); doc(item, pad + "  ");
      const fields = item.kids.filter(kid => !kid.attribute), attributes = item.kids.filter(kid => kid.attribute);
      lines.push(`${pad}  <xs:complexType>`);
      if (item.text) {
        lines.push(`${pad}    <xs:simpleContent>`, `${pad}      <xs:extension base="${type(item.text)}">`);
        attributes.forEach(kid => write(kid, depth + 4, []));
        lines.push(`${pad}      </xs:extension>`, `${pad}    </xs:simpleContent>`);
      } else {
        const names: string[] = [], titles: string[] = [];
        lines.push(`${pad}    <xs:sequence>`);
        fields.forEach(kid => write(kid, depth + 3, names));
        lines.push(`${pad}    </xs:sequence>`);
        attributes.forEach(kid => write(kid, depth + 2, titles));
      }
      lines.push(`${pad}  </xs:complexType>`, `${pad}</xs:${tag}>`);
    } else if (facets.length) {
      lines.push(`${open}${more}>`); doc(item, pad + "  ");
      lines.push(`${pad}  <xs:simpleType>`, `${pad}    <xs:restriction base="${type(item.type)}">`);
      for (const [key, value] of facets) for (const text of [value].flat()) lines.push(`${pad}      <xs:${key === "enum" ? "enumeration" : key} value="${escape(String(text))}"/>`);
      lines.push(`${pad}    </xs:restriction>`, `${pad}  </xs:simpleType>`, `${pad}</xs:${tag}>`);
    } else if (item.doc) { lines.push(`${open} type="${type(item.type)}"${more}>`); doc(item, pad + "  "); lines.push(`${pad}</xs:${tag}>`); }
    else lines.push(`${open} type="${type(item.type)}"${more}/>`);
  };
  const globals: string[] = [];
  for (const item of shapes) {
    const root = { ...item, name: shapes.length === 1 && options.root || item.name };
    // A document has one root. A top-level list gets one around it.
    if (root.max !== 1 && shapes.length === 1) write(shape(root.name, "object", { kids: [{ ...root, name: root.name === "item" ? "entry" : "item" }] }), 1, globals, true);
    else write(root, 1, globals, true);
  }
  const space = namespace ? ` xmlns:tns="${escape(namespace)}" targetNamespace="${escape(namespace)}" elementFormDefault="qualified"` : "";
  return { text: `<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="${XS}"${space}>\n${lines.join("\n")}\n</xs:schema>`, notes: [...new Set(notes)] };
}

const JSON_TYPES: Record<string, Record<string, string>> = { decimal: { type: "number" }, double: { type: "number" }, float: { type: "number" }, number: { type: "number" }, boolean: { type: "boolean" }, null: { type: "null" },
  date: { type: "string", format: "date" }, dateTime: { type: "string", format: "date-time" }, time: { type: "string", format: "time" }, anyURI: { type: "string", format: "uri" },
  email: { type: "string", format: "email" }, uuid: { type: "string", format: "uuid" }, any: {}, object: { type: "object" }, base64Binary: { type: "string" } };
const INTEGER = /^(?:integer|int|long|short|byte|(?:positive|nonNegative|negative|nonPositive)Integer|unsigned(?:Int|Long|Short|Byte))$/;
export function writeJsonSchema(created: Created, options: { root?: string } = {}): { text: string; notes: string[] } {
  const notes = [...created.notes];
  const number = (value: string) => { try { return parseJson(value); } catch { return Number(value); } };
  const write = (item: Shape): any => {
    let result: any;
    if (item.kids) {
      const choices = item.kids.filter(kid => kid.choice), fields = item.kids.filter(kid => !kid.choice), required: string[] = [];
      const properties: Record<string, any> = {};
      const put = (kid: Shape, min = kid.min) => { const key = kid.attribute && !kid.name.startsWith("@") ? `@${kid.name}` : kid.name, again = Object.prototype.hasOwnProperty.call(properties, key);
        // XML can repeat a name further down; JSON needs one list for it.
        if (again) { notes.push(`${item.name}: "${key}" is there more than once, so it became a list.`); properties[key] = write({ ...kid, min: 0, max: null }); } else properties[key] = write(kid);
        if (min > 0 && !required.includes(key)) required.push(key); };
      if (item.text) { properties["#text"] = write(shape("", item.text)); }
      fields.forEach(kid => put(kid));
      const single = choices.length === 1 && choices[0].max === 1 ? choices[0] : undefined;
      result = { type: "object", properties };
      for (const choice of choices) if (choice !== single) for (const kid of choice.kids || []) if (kid.kids && kid.choice) notes.push(`${item.name}: a choice inside a choice was left out.`); else put({ ...kid, max: choice.max === 1 ? kid.max : null }, 0);
      if (required.length) result.required = required;
      if (single) result[single.min ? "oneOf" : "anyOf"] = [...(single.kids || []).map(kid => ({ title: kid.name, type: "object", properties: { [kid.name]: write(kid) }, required: [kid.name] })), ...single.min ? [] : [{ title: "none", type: "object" }]];
    } else result = INTEGER.test(item.type) ? { type: "integer" } : { ...(JSON_TYPES[item.type] || { type: "string" }) };
    if (/^(?:nonNegativeInteger|unsigned)/.test(item.type)) result.minimum = 0;
    if (item.type === "positiveInteger") result.minimum = 1;
    const facets = item.facets || {}, numeric = ["integer", "number"].includes(result.type);
    if (facets.enum?.length) result.enum = numeric ? facets.enum.map(number) : facets.enum;
    if (facets.pattern) result.pattern = `^(?:${facets.pattern})$`;
    for (const [facet, key] of [["length", "minLength"], ["length", "maxLength"], ["minLength", "minLength"], ["maxLength", "maxLength"], ...(numeric ? [["minInclusive", "minimum"], ["maxInclusive", "maximum"], ["minExclusive", "exclusiveMinimum"], ["maxExclusive", "exclusiveMaximum"]] : [])] as [keyof Facets, string][])
      if (facets[facet]) result[key] = number(facets[facet] as string);
    if (item.nillable && result.type) { result.type = [result.type, "null"]; if (result.enum) result.enum = [...result.enum, null]; }
    if (item.max !== 1) result = { type: "array", ...(item.doc ? { description: item.doc } : {}), items: result, ...(item.min > 0 ? { minItems: item.min } : {}), ...(item.max ? { maxItems: item.max } : {}) };
    else if (item.doc) result = { ...result, description: item.doc };
    return result;
  };
  const only = created.shapes.length === 1 ? created.shapes[0] : undefined;
  const document = only ? write(only) : write(shape("document", "object", { kids: created.shapes }));
  const title = options.root || (only && only.name !== "root" ? only.name : "");
  return { text: JSON.stringify({ $schema: DRAFT, ...(title ? { title } : {}), ...document }, null, 2), notes: [...new Set(notes)] };
}
export const writeSchema = (format: SchemaFormat, created: Created, options: { root?: string; namespace?: string } = {}) => format === "xsd" ? writeXsd(created, options) : writeJsonSchema(created, options);

// Existing schemas -------------------------------------------------------------
/** What a new schema starts with in Design: one root structure without fields. */
export const emptySchema = (format: SchemaFormat) => writeSchema(format, { shapes: [{ name: "root", type: "object", min: 1, max: 1, kids: [] }], notes: [] }).text;

export const openModel = (format: SchemaFormat, text: string): (XsdModel | JsonModel) => format === "xsd" ? new XsdModel(text) : new JsonModel(text);

/** Describe an open schema. Shared types are written out where they are used; endless ones stop with "any". */
export function modelShapes(model: SchemaModel, start?: string): Created {
  const notes = new Set<string>();
  let left = 20000;
  const visit = (path: string, active: string[]): Shape => {
    const info = model.info(path)!;
    if (left-- <= 0) throw new SchemaEditError("This schema is too large to convert.");
    let type = info.type || "string", facets = info.facets;
    // JSON looks for a pattern anywhere in the text, XML matches the whole text.
    if (model.format === "json" && facets.pattern) facets = { ...facets, pattern: facets.pattern.match(/^\^\(\?:(.*)\)\$$/)?.[1] ?? `${facets.pattern.startsWith("^") ? "" : ".*"}${facets.pattern.replace(/^\^/, "").replace(/(^|[^\\])\$$/, "$1")}${/(^|[^\\])\$$/.test(facets.pattern) ? "" : ".*"}` };
    if (type.startsWith("#")) {
      const target = model.globals().find(item => item.name === type.slice(1) && ["type", "simple"].includes(item.kind));
      const inner = target && model.info(target.path);
      if (inner && !model.children(path).length && inner.kind !== "type" || inner && !inner.container) { const base = visit(target!.path, active); type = base.type; facets = { ...base.facets, ...facets }; }
      else type = "object";
    } else if (!info.type) notes.add(`${info.name}: ${info.typeText || "its type"} is described as string.`);
    const base: Shape = { name: info.name, type, min: info.min, max: info.max, ...(info.kind === "attribute" ? { attribute: true } : {}), ...(info.doc ? { doc: info.doc } : {}),
      ...(info.nillable ? { nillable: true } : {}), ...(Object.keys(facets).length ? { facets } : {}) };
    if (info.shared && active.includes(info.shared)) { notes.add(`${info.name} contains itself. The repeated part is described as any content.`); return { ...base, type: "any" }; }
    if (model.format === "json" && info.shared && info.max === 1) {
      // The shared type can be a list itself.
      const target = model.globals().find(item => item.kind === "type" && `#${item.name}` === info.type), list = target && model.info(target.path);
      if (list?.max === null) return { ...visit(target!.path, [...active, info.shared]), name: info.name, min: info.min, ...(info.doc ? { doc: info.doc } : {}) };
    }
    const next = info.shared ? [...active, info.shared] : info.kind === "type" ? [...active, info.name] : active;
    const children = model.children(path);
    const kids = children.flatMap(item => expand(item, next));
    if (kids.length) {
      const attributesOnly = kids.every(item => item.attribute);
      return { ...base, type: "object", facets: undefined, kids, ...(attributesOnly && info.type !== "object" && !info.type.startsWith("#") && info.type !== "any" ? { text: info.type } : {}) };
    }
    return type === "object" ? { ...base, kids: [] } : base;
  };
  const expand = (path: string, active: string[]): Shape[] => {
    const info = model.info(path);
    if (!info) return [];
    if (info.kind === "any") { notes.add("Wildcards (any element) are left out."); return []; }
    if (["sequence", "all", "group"].includes(info.kind)) {
      if (info.kind === "group" && active.includes("group " + info.name)) return [];
      const inside = model.children(path).flatMap(item => expand(item, info.kind === "group" ? [...active, "group " + info.name] : active));
      // An option of allOf in JSON Schema is a set of fields, not a field.
      const flat = model.format === "json" && info.kind === "all" ? inside.flatMap(item => item.kids || []) : inside;
      return info.min === 1 && info.max === 1 ? flat : flat.map(item => ({ ...item, min: Math.min(item.min, info.min), max: info.max === 1 ? item.max : null, ...(info.max === 1 ? {} : { grouped: true }) }));
    }
    if (info.kind === "choice" || info.kind === "anyOf") {
      const options = model.children(path).flatMap(item => expand(item, active));
      const inside = model.format === "json" ? options.flatMap(item => item.kids?.length ? item.kids : []) : options;
      if (!options.length && info.min > 0) notes.add("A choice has no options yet, so no document can match. Add a field to it.");
      return inside.length ? [shape("choice", "object", { choice: true, min: info.min, max: info.max, kids: inside.filter((item, index) => inside.findIndex(other => other.name === item.name) === index) })] : [];
    }
    return [visit(path, active)];
  };
  const globals = model.globals();
  const roots = start !== undefined ? [start] : model.format === "json" ? ["[]"] : globals.filter(item => item.kind === "element").map(item => item.path);
  const chosen = roots.length ? roots : globals.filter(item => item.kind === "type").map(item => item.path);
  if (!chosen.length) throw new SchemaEditError("There is no element or type to convert.");
  return { shapes: chosen.map(path => { const item = visit(path, []); return model.format === "json" && item.name === "Document" ? { ...item, name: "root" } : item; }), notes: [...notes], namespace: model.namespace && model.format === "xsd" ? model.namespace : "" };
}
export function convert(model: SchemaModel, format: SchemaFormat) { return writeSchema(format, modelShapes(model)); }

// Example documents ------------------------------------------------------------
function sampleValue(item: Shape, type = item.type, position = 1): string {
  const facets = item.facets || {};
  if (facets.enum?.length) return facets.enum[(position - 1) % facets.enum.length];
  const known: Record<string, string> = { boolean: "true", date: `2026-01-0${Math.min(position, 9)}`, dateTime: `2026-01-0${Math.min(position, 9)}T10:00:00Z`, time: "10:00:00", anyURI: "https://example.com", email: "user@example.com",
    uuid: "00000000-0000-4000-8000-000000000001", duration: "P1D", gYear: "2026", gYearMonth: "2026-01", gMonth: "--01", gMonthDay: "--01-01", gDay: "---01", base64Binary: "TUlOQQ==", hexBinary: "4D494E41", language: "en", null: "" };
  if (known[type] !== undefined) return known[type];
  if (INTEGER.test(type) || ["decimal", "double", "float", "number"].includes(type)) {
    if (/^(?:negative|nonPositive)Integer$/.test(type)) return String(facets.maxInclusive || -position);
    const step = Number(facets.multipleOf) || 1, low = facets.minInclusive !== undefined ? Number(facets.minInclusive) : facets.minExclusive !== undefined ? Number(facets.minExclusive) + (INTEGER.test(type) ? 1 : 0.5) : undefined;
    const high = facets.maxInclusive !== undefined ? Number(facets.maxInclusive) : facets.maxExclusive !== undefined ? Number(facets.maxExclusive) - (INTEGER.test(type) ? 1 : 0.5) : undefined;
    let value = position * step;
    if (low !== undefined && value < low) value = Math.ceil(low / step) * step;
    if (high !== undefined && value > high) value = Math.floor(high / step) * step;
    return String(value);
  }
  const wanted = facets.length ? Number(facets.length) : undefined;
  const text = (item.name.replace(/[^\p{L}\p{N}_-]/gu, "") || "text").padEnd(Math.min(wanted ?? (Number(facets.minLength) || 0), 1000), "x");
  return text.slice(0, wanted ?? (facets.maxLength ? Number(facets.maxLength) : undefined));
}
const times = (item: Shape) => item.grouped ? 1 : Math.max(item.min, item.max === 1 ? 1 : Math.min(item.max ?? 2, 2));
/** An example document with every field, for trying out the schema. */
export function exampleDocument(model: SchemaModel, start?: string): { text: string; notes: string[] } {
  const created = modelShapes(model, start), first = created.shapes[0], notes = created.notes;
  if (model.format === "xsd" && !model.globals().some(item => item.kind === "element")) notes.push("This schema has only types, so a document has no root element to match. Add an element that uses the type.");
  let left = 5000;
  if (model.format === "json") {
    const value = (item: Shape, position = 1): any => {
      if (left-- <= 0) return null;
      if (item.kids) {
        const result: Record<string, any> = {};
        if (item.text) result["#text"] = scalar(item, item.text, position);
        for (const kid of item.kids) {
          if (kid.choice) { const option = kid.kids?.[0]; if (option) result[option.name] = many(option); } else result[kid.attribute && !kid.name.startsWith("@") ? `@${kid.name}` : kid.name] = many(kid);
        }
        return result;
      }
      return item.type === "any" ? {} : scalar(item, item.type, position);
    };
    const scalar = (item: Shape, type: string, position: number) => { const text = sampleValue(item, type, position); return type === "null" ? null : INTEGER.test(type) || ["decimal", "double", "number", "boolean"].includes(type) ? parseJson(text) : text; };
    const many = (item: Shape) => item.max === 1 ? value(item) : Array.from({ length: Math.max(times(item), Number(item.facets?.minItems) || 0) }, (_, index) => value(item, index + 1));
    return { text: JSON.stringify(many(first), null, 2), notes };
  }
  const lines: string[] = [], qualified = !!model.namespace;
  const write = (item: Shape, depth: number, position: number, root = false) => {
    if (left-- <= 0) return;
    const pad = "  ".repeat(depth), kids = item.kids || [], attributes = kids.filter(kid => kid.attribute).map(kid => ` ${kid.name}="${escape(sampleValue(kid, kid.type, position))}"`).join("");
    const open = `${item.name}${root && qualified ? ` xmlns="${escape(model.namespace)}"` : ""}${attributes}`, fields = kids.filter(kid => !kid.attribute);
    if (!item.kids || item.text || !fields.length) { const text = item.kids && !item.text || item.type === "any" ? "" : sampleValue(item, item.text || item.type, position); lines.push(text ? `${pad}<${open}>${escape(text)}</${item.name}>` : `${pad}<${open}/>`); return; }
    lines.push(`${pad}<${open}>`);
    for (const kid of fields) {
      const option = kid.choice ? kid.kids?.[0] : kid;
      if (option) for (let index = 0; index < times(option); index += 1) write(option, depth + 1, index + 1);
    }
    lines.push(`${pad}</${item.name}>`);
  };
  write(first, 0, 1, true);
  return { text: `<?xml version="1.0" encoding="UTF-8"?>\n${lines.join("\n")}`, notes };
}

export const templates: { name: string; about: string; outline: string }[] = [
  { name: "Order", about: "Header, customer and lines", outline: `order
  @version: string
  orderId: string(1..30)
  orderDate: date
  status: "NEW" | "PAID" | "SHIPPED"
  customer
    customerId: string
    name: string
    email?: string
  lines+
    sku: string
    quantity: integer(1..9999)
    price: decimal
  note?: string(..500)  // Free text from the customer` },
  { name: "Customer", about: "Contact details and addresses", outline: `customer
  customerId: string
  name: string
  active: boolean
  email?: string
  phone*: string
  address*
    type: "BILLING" | "SHIPPING"
    street: string
    city: string
    postalCode: string
    country: string(2..2)` },
  { name: "Invoice", about: "Totals, tax and payment", outline: `invoice
  invoiceNumber: string
  issueDate: date
  dueDate?: date
  currency: string(3..3)
  lines+
    description: string
    quantity: decimal
    unitPrice: decimal
    taxRate?: decimal(0..100)
  total: decimal` },
  { name: "Response", about: "Status with result or error", outline: `response
  success: boolean
  timestamp: dateTime
  result?
    id: string
  error?
    code: string
    message: string
    details*: string` },
];
