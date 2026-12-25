/** Read and edit an XSD in place. Comments, annotations and parts the designer does not know stay as they are. */
import { cleanFacets, freeName, NAME, numberFacets, SchemaEditError, textFacets, xmlName, type Command, type Edit, type Facets, type GlobalEntry,
  type NewField, type NodeInfo, type NodeKind, type NodePatch, type Problem, type SchemaModel, type TypeOption } from "./model";

export const XS = "http://www.w3.org/2001/XMLSchema";
const XMLNS = "http://www.w3.org/2000/xmlns/";
const SELECTION = "urn:mina:schema-selection";
const COMPOSITORS = ["sequence", "choice", "all"];
const ATTRIBUTES = ["attribute", "attributeGroup", "anyAttribute"];
const REFERENCES = ["type", "base", "ref", "itemType", "memberTypes", "substitutionGroup", "refer"];
const COMMON = ["string", "integer", "decimal", "boolean", "date", "dateTime", "time"];
const OTHER = ["int", "long", "short", "byte", "double", "float", "positiveInteger", "nonNegativeInteger", "negativeInteger", "nonPositiveInteger",
  "unsignedInt", "unsignedLong", "unsignedShort", "unsignedByte", "normalizedString", "token", "anyURI", "duration", "gYear", "gYearMonth", "gMonth",
  "gMonthDay", "gDay", "base64Binary", "hexBinary", "language", "Name", "NCName", "NMTOKEN", "ID", "IDREF", "QName", "anySimpleType"];
const BUILT_IN = new Set([...COMMON, ...OTHER, "anyType", "NOTATION", "IDREFS", "ENTITY", "ENTITIES", "NMTOKENS"]);
const DIGITS = /^(?:decimal|integer|int|long|short|byte|(?:positive|nonNegative|negative|nonPositive)Integer|unsigned\w+)$/;
const ORDERED = /^(?:double|float|date|dateTime|time|duration|g[A-Z]\w+)$/;
const FACETS = ["enumeration", "pattern", "length", "minLength", "maxLength", "minInclusive", "maxInclusive", "minExclusive", "maxExclusive", "totalDigits", "fractionDigits"];
const GROUPS: Record<string, [NodeKind, string]> = {
  element: ["element", "Elements"], complexType: ["type", "Types"], simpleType: ["simple", "Value types"],
  group: ["group", "Groups"], attributeGroup: ["group", "Attribute groups"], attribute: ["attribute", "Attributes"],
};

const ONCE = "In an “all” group each field can occur at most once. Use a sequence for lists.";
const TAG = /^<(?:"[^"]*"|'[^']*'|[^<>"'])*>/;
type Known = Element & { readonly xs: true };
const kids = (node: Node) => Array.from(node.childNodes).filter((child): child is Element => child.nodeType === 1);
const is = (node: Element | null | undefined, ...names: string[]): node is Known => !!node && node.namespaceURI === XS && names.includes(node.localName);
const child = (node: Element, ...names: string[]): Element | undefined => kids(node).find(item => is(item, ...names));
const attr = (node: Element, name: string) => node.hasAttribute(name) ? node.getAttribute(name) : null;
const drop = (node: Node) => node.parentNode?.removeChild(node);

export function parseXsd(text: string): Document {
  if (/<!\s*(?:DOCTYPE|ENTITY)\b/i.test(text)) throw new SchemaEditError("Remove the DOCTYPE: document type definitions are not allowed in a schema.");
  const doc = new DOMParser().parseFromString(text, "application/xml");
  const error = doc.getElementsByTagName("parsererror")[0];
  if (error || !doc.documentElement) {
    const detail = error?.textContent || "", line = detail.match(/line (\d+)/)?.[1];
    const reason = detail.match(/column \d+: ([^\n]+)/)?.[1]?.replace(/Below is a rendering.*$/, "").trim();
    throw Object.assign(new SchemaEditError(`This is not well-formed XML${reason ? `: ${reason}` : "."}`), line ? { line: Number(line) } : {});
  }
  if (!is(doc.documentElement, "schema")) throw new SchemaEditError("The document must start with xs:schema in the XML Schema namespace.");
  return doc;
}

export class XsdModel implements SchemaModel {
  format = "xsd" as const;
  private doc: Document;
  private prolog: string;
  /** The first tag as written, and what it says. */
  private tag: string;
  private says: string;

  constructor(text: string) {
    this.doc = parseXsd(text);
    this.prolog = text.match(/^(?:\s+|<\?[\s\S]*?\?>|<!--[\s\S]*?-->)*/)![0];
    this.tag = text.slice(this.prolog.length).match(TAG)?.[0] || "";
    this.says = this.rootSays();
  }
  private rootSays() { return Array.from(this.root.attributes).map(item => `${item.name}=${item.value}`).sort().join("\n"); }
  private get root() { return this.doc.documentElement; }
  get namespace() { return attr(this.root, "targetNamespace") || ""; }

  // Addresses are positions among child elements, such as 0.1.2.
  private at(path: string): Element | undefined {
    let node: Element | undefined = this.root;
    if (path) for (const index of path.split(".")) node = node && kids(node)[Number(index)];
    return node;
  }
  private need(path: string) {
    const node = this.at(path);
    if (!node) throw new SchemaEditError("This part of the schema no longer exists.");
    return node;
  }
  private pathOf(node: Element): string {
    const steps: number[] = [];
    let current = node;
    while (current !== this.root && current.parentNode) {
      steps.unshift(kids(current.parentNode).indexOf(current));
      current = current.parentNode as Element;
    }
    return steps.join(".");
  }
  private prefixFor(uri: string) {
    return Array.from(this.root.attributes).find(item => item.value === uri && item.name.startsWith("xmlns:"))?.name.slice(6);
  }
  private resolve(node: Element, name: string): { uri: string; local: string } {
    const [prefix, local] = name.includes(":") ? name.split(":", 2) : ["", name];
    let at: Node | null = node;
    while (at && at.nodeType === 1) {
      const value = attr(at as Element, prefix ? `xmlns:${prefix}` : "xmlns");
      if (value !== null && (value || (at as Element).hasAttribute(prefix ? `xmlns:${prefix}` : "xmlns"))) return { uri: value, local };
      at = at.parentNode;
    }
    return { uri: "", local };
  }
  private global(kind: string, node: Element, name: string | null) {
    if (!name) return undefined;
    const { uri, local } = this.resolve(node, name);
    if (uri !== this.namespace) return undefined;
    return kids(this.root).find(item => is(item, kind) && attr(item, "name") === local);
  }
  private typeNamed(node: Element, name: string | null) { return this.global("complexType", node, name) || this.global("simpleType", node, name); }
  private reference(local: string, uri = this.namespace): string {
    if (!uri) {
      if ((attr(this.root, "xmlns") || "") !== "") throw new SchemaEditError("Give this schema a target namespace first, so its own types can be told apart from XML Schema types.");
      return local;
    }
    let prefix = this.prefixFor(uri);
    if (prefix === undefined) {
      if (attr(this.root, "xmlns") === uri) return local;
      prefix = freeName(uri === XS ? "xs" : "tns", Array.from(this.root.attributes).filter(item => item.name.startsWith("xmlns:")).map(item => item.name.slice(6)));
      this.root.setAttributeNS(XMLNS, `xmlns:${prefix}`, uri);
    }
    return `${prefix}:${local}`;
  }
  private make(local: string, attributes: Record<string, string> = {}) {
    const prefix = this.root.nodeName.includes(":") ? this.root.nodeName.split(":")[0] + ":" : "";
    const node = this.doc.createElementNS(XS, prefix + local);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    return node;
  }

  // Structure -----------------------------------------------------------------
  globals(): GlobalEntry[] {
    return kids(this.root).flatMap((node, index) => {
      const known = node.namespaceURI === XS && GROUPS[node.localName];
      return known && attr(node, "name") && !node.hasAttributeNS(SELECTION, "generated")
        ? [{ path: String(index), name: attr(node, "name")!, kind: known[0], group: known[1] }] : [];
    });
  }
  /** The complex type that holds the fields of an element, inline or shared. */
  private complexOf(node: Element): { type?: Element; shared: string } {
    if (is(node, "complexType")) return { type: node, shared: "" };
    if (is(node, "element") && attr(node, "ref")) {
      const target = this.global("element", node, attr(node, "ref"));
      return target ? { ...this.complexOf(target), shared: attr(target, "name")! } : { shared: "" };
    }
    const inline = child(node, "complexType");
    if (inline) return { type: inline, shared: "" };
    const named = this.global("complexType", node, attr(node, "type"));
    return { type: named, shared: named?.getAttribute("name") || "" };
  }
  /** Where fields of a complex type live: the type itself, or its extension. */
  private body(type: Element) {
    const content = child(type, "complexContent", "simpleContent");
    return (content && child(content, "extension", "restriction")) || type;
  }
  private content(type: Element, seen: Element[] = []): Element[] {
    if (seen.includes(type)) return [];
    const body = this.body(type), inherited = body !== type && is(body, "extension") ? this.global("complexType", body, attr(body, "base")) : undefined;
    return [...inherited ? this.content(inherited, [...seen, type]) : [],
      ...kids(body).filter(item => is(item, ...COMPOSITORS, ...ATTRIBUTES, "group"))];
  }
  children(path: string): string[] {
    const node = this.at(path);
    if (!node) return [];
    let found: Element[] = [];
    if (!path) found = kids(node).filter(item => is(item, ...Object.keys(GROUPS)) && !item.hasAttributeNS(SELECTION, "generated"));
    else if (is(node, "element", "complexType")) {
      const { type } = this.complexOf(node);
      found = type ? this.content(type) : [];
    } else if (is(node, ...COMPOSITORS)) found = kids(node).filter(item => is(item, "element", "group", "any", ...COMPOSITORS));
    else if (is(node, "group", "attributeGroup")) {
      const target = attr(node, "ref") ? this.global(node.localName, node, attr(node, "ref")) : node;
      found = target ? kids(target).filter(item => is(item, ...COMPOSITORS, ...ATTRIBUTES)) : [];
    }
    return found.map(item => this.pathOf(item));
  }

  // Values --------------------------------------------------------------------
  /** Follow restrictions down to the built-in type. */
  private builtIn(node: Element, name: string | null, depth = 0): string {
    if (!name || depth > 20) return "string";
    const { uri, local } = this.resolve(node, name);
    if (uri === XS) return local;
    const type = this.global("simpleType", node, name), restriction = type && child(type, "restriction");
    return restriction ? this.builtIn(restriction, attr(restriction, "base"), depth + 1) : "string";
  }
  private typeValue(node: Element, name: string | null): [string, string] {
    if (!name) return ["any", "any content"];
    const { uri, local } = this.resolve(node, name);
    if (uri === XS) return [local === "anyType" ? "any" : local, local === "anyType" ? "any content" : local];
    return this.typeNamed(node, name) ? [`#${local}`, local] : ["", `${local}${uri === this.namespace ? " (missing)" : " (from another schema)"}`];
  }
  private restrictionOf(node: Element) {
    const simple = is(node, "simpleType") ? node : child(node, "simpleType");
    return simple && child(simple, "restriction");
  }
  private readFacets(restriction?: Element): Facets {
    const facets: Facets = {};
    if (restriction) for (const item of kids(restriction)) {
      const value = attr(item, "value") ?? "";
      if (is(item, "enumeration")) (facets.enum ||= []).push(value);
      else if (is(item, ...FACETS)) (facets as Record<string, string>)[item.localName] = value;
    }
    return facets;
  }
  private docOf(node: Element) {
    const annotation = child(node, "annotation");
    return annotation ? kids(annotation).filter(item => is(item, "documentation")).map(item => item.textContent?.trim() || "").filter(Boolean).join("\n") : "";
  }
  info(path: string): NodeInfo | undefined {
    const node = path ? this.at(path) : undefined;
    if (!node || node.namespaceURI !== XS) return undefined;
    const local = node.localName, global = node.parentNode === this.root;
    const number = (name: string) => Number(attr(node, name) ?? 1);
    const base: NodeInfo = { path, kind: "any", name: attr(node, "name") || "", type: "", typeText: "", min: number("minOccurs"),
      max: attr(node, "maxOccurs") === "unbounded" ? null : number("maxOccurs"), doc: this.docOf(node), nillable: attr(node, "nillable") === "true",
      value: attr(node, "fixed") ?? attr(node, "default") ?? "", fixed: node.hasAttribute("fixed"),
      facets: {}, facetNames: [], container: false, shared: "", global, locked: "" };
    if (COMPOSITORS.includes(local)) return { ...base, kind: local as NodeKind, name: local, container: true };
    if (local === "any" || local === "anyAttribute") return { ...base, name: local === "any" ? "any element" : "any attribute", typeText: attr(node, "namespace") || "any namespace", locked: "Edit wildcards in Source." };
    if (local === "group" || local === "attributeGroup") {
      const ref = attr(node, "ref");
      return { ...base, kind: "group", name: base.name || this.resolve(node, ref || "").local, shared: ref ? this.resolve(node, ref).local : "", container: true, typeText: local === "group" ? "group" : "attribute group" };
    }
    if (local === "complexType") {
      const body = this.body(node), extended = body !== node ? this.typeValue(body, attr(body, "base"))[1] : "";
      return { ...base, kind: "type", type: "object", typeText: extended ? `extends ${extended}` : "structure", container: true };
    }
    if (!["element", "attribute", "simpleType"].includes(local)) return undefined;
    base.kind = local === "simpleType" ? "simple" : local as NodeKind;
    if (local === "attribute") { base.min = attr(node, "use") === "required" ? 1 : 0; base.max = 1; }
    const ref = attr(node, "ref");
    if (ref) {
      const { local: name } = this.resolve(node, ref), target = this.global(local, node, ref);
      const inner = target && this.info(this.pathOf(target));
      return { ...base, name, type: "", typeText: inner ? `refers to ${name}` : `refers to ${name} (from another schema)`, shared: name, container: !!inner?.container,
        locked: "This refers to a shared element. Open that element to change its name or type." };
    }
    const { type: complex, shared } = local === "element" ? this.complexOf(node) : { type: undefined, shared: "" };
    if (complex) {
      const simple = child(complex, "simpleContent"), body = this.body(complex);
      if (shared) return { ...base, type: `#${shared}`, typeText: shared, shared, container: true };
      if (simple) {
        const [type, typeText] = this.typeValue(body, attr(body, "base"));
        return { ...base, type, typeText, container: true };
      }
      return { ...base, type: "object", typeText: body !== complex ? `extends ${this.typeValue(body, attr(body, "base"))[1]}` : "object", container: true };
    }
    const restriction = this.restrictionOf(node), simple = local === "simpleType" ? node : child(node, "simpleType");
    if (simple && !restriction) return { ...base, typeText: child(simple, "list") ? "list of values" : "union of types", locked: "Edit list and union types in Source." };
    const owner = restriction || node, name = restriction ? attr(restriction, "base") : attr(node, "type");
    const [type, typeText] = this.typeValue(owner, name);
    const root = this.builtIn(owner, name);
    const facetNames = type === "any" || !type ? [] : DIGITS.test(root) ? [...numberFacets, "totalDigits" as const, ...(root === "decimal" ? ["fractionDigits" as const] : [])]
      : ORDERED.test(root) ? numberFacets : root === "boolean" ? ["pattern" as const] : textFacets;
    return { ...base, type, typeText, facets: this.readFacets(restriction), facetNames, container: local === "element" };
  }
  types(): TypeOption[] {
    return [{ value: "object", label: "object (with fields)", group: "Common" }, ...COMMON.map(value => ({ value, label: value, group: "Common" })),
      ...this.globals().filter(item => item.kind === "type" || item.kind === "simple").map(item => ({ value: `#${item.name}`, label: item.name, group: "Types in this schema" })),
      ...OTHER.map(value => ({ value, label: value, group: "More types" })), { value: "any", label: "any content", group: "More types" }];
  }

  private references(target: Element) {
    const name = attr(target, "name"), wanted = ["complexType", "simpleType"].includes(target.localName) ? ["type", "base", "itemType", "memberTypes"]
      : target.localName === "element" ? ["ref", "substitutionGroup"] : ["ref"];
    const found: { node: Element; attribute: string }[] = [];
    for (const node of Array.from(this.root.getElementsByTagNameNS(XS, "*"))) for (const attribute of wanted) {
      if (attribute === "ref" && node.localName !== target.localName) continue;
      if ((attr(node, attribute) || "").split(/\s+/).some(value => {
        if (!value) return false;
        const { uri, local } = this.resolve(node, value);
        return local === name && uri === this.namespace;
      })) found.push({ node, attribute });
    }
    return found.filter(item => !item.node.hasAttributeNS(SELECTION, "generated"));
  }
  usages(path: string) {
    const node = this.at(path);
    return node && node.parentNode === this.root ? this.references(node).length : 0;
  }
  problems(): Problem[] {
    const found: Problem[] = [], entries = this.globals();
    const seen = new Set<string>();
    for (const entry of entries) {
      const space = ["type", "simple"].includes(entry.kind) ? "Type" : entry.group;
      if (seen.has(space + entry.name)) found.push({ path: entry.path, message: `"${entry.name}" is declared more than once.` });
      seen.add(space + entry.name);
    }
    if (!entries.length && !child(this.root, "include", "import")) found.push({ message: "Add at least one element or type." });
    const linked = !!child(this.root, "include", "import", "redefine", "override");
    for (const node of Array.from(this.root.getElementsByTagNameNS(XS, "*"))) {
      if (found.length >= 100) break;
      const where = () => this.pathOf(node), title = attr(node, "name") || attr(node, "ref") || node.localName;
      const name = attr(node, "name");
      if (name !== null && !NAME.test(name)) found.push({ path: where(), message: `"${name}" is not a valid XML name.` });
      if (is(node, "element", "attribute") && !name && !attr(node, "ref")) found.push({ path: where(), message: `An ${node.localName} has no name.` });
      const min = Number(attr(node, "minOccurs") ?? 1), max = attr(node, "maxOccurs");
      if (max !== "unbounded" && min > Number(max ?? 1)) found.push({ path: where(), message: `${title}: the smallest count is larger than the largest.` });
      for (const attribute of REFERENCES) for (const value of (attr(node, attribute) || "").split(/\s+/).filter(Boolean)) {
        const { uri, local } = this.resolve(node, value);
        if (value.includes(":") && !uri) found.push({ path: where(), message: `${title}: the prefix in "${value}" is not declared.` });
        else if (uri === XS ? ["type", "base", "itemType", "memberTypes"].includes(attribute) && !BUILT_IN.has(local)
          : uri === this.namespace && !linked && ["type", "base", "itemType", "memberTypes"].includes(attribute) && !this.typeNamed(node, value))
          found.push({ path: where(), message: `${title}: the type "${value}" does not exist.` });
        else if (attribute === "ref" && uri === this.namespace && !linked && !this.global(node.localName, node, value))
          found.push({ path: where(), message: `${title}: it refers to "${value}", which does not exist.` });
      }
    }
    return found;
  }

  // Edits ---------------------------------------------------------------------
  apply(command: Command): Edit {
    let selected = this.run(command);
    // Select the nearest part the designer shows.
    while (selected && selected !== this.root && selected.parentNode && !this.info(this.pathOf(selected))) selected = selected.parentNode as Element;
    if (selected === this.root) selected = undefined;
    const write = new XMLSerializer(), nodes = Array.from(this.doc.childNodes), rest = nodes.slice(nodes.indexOf(this.root) + 1).filter(item => item.nodeType !== 3);
    let text = write.serializeToString(this.root);
    // Browsers write namespaces in another order. Keep the first tag as it is unless it changed.
    const same = this.tag && !this.tag.endsWith("/>") && this.rootSays() === this.says && text.match(TAG)?.[0];
    if (same && !same.endsWith("/>")) text = this.tag + text.slice(same.length);
    text = this.prolog + [text, ...rest.map(item => write.serializeToString(item))].join("\n");
    return { text, select: selected && selected.parentNode ? this.pathOf(selected) : undefined };
  }
  private run(command: Command): Element | undefined {
    if (command.do === "namespace") { this.setNamespace(command.value.trim()); return undefined; }
    if (command.do === "addGlobal") {
      const kind = { element: "element", type: "complexType", simple: "simpleType" }[command.kind];
      const sameSpace = kids(this.root).filter(item => kind === "element" ? is(item, "element") : is(item, "complexType", "simpleType")).map(item => attr(item, "name") || "");
      const node = this.make(kind, { name: freeName(xmlName(command.name) || "root", sameSpace) });
      if (command.kind === "simple") node.appendChild(this.make("restriction", { base: this.reference("string", XS) }));
      else (command.kind === "type" ? node : node.appendChild(this.make("complexType"))).appendChild(this.make("sequence"));
      this.root.appendChild(node);
      return this.tidy(this.root, node);
    }
    const node = this.need(command.path);
    switch (command.do) {
      case "add": return this.add(node, command.field, command.where);
      case "set": return this.set(node, command.patch);
      case "remove": {
        const parent = node.parentNode as Element;
        if (parent === this.root) this.clearSelection(node);
        const before = kids(parent)[kids(parent).indexOf(node) - 1];
        drop(node); this.layout(parent);
        return before && is(before, "element", "attribute", ...COMPOSITORS, "complexType", "simpleType") ? before : parent === this.root ? undefined : parent;
      }
      case "duplicate": {
        const copy = node.cloneNode(true) as Element, parent = node.parentNode as Element;
        if (is(node, ...COMPOSITORS, "group") && parent !== this.root && !is(parent, ...COMPOSITORS)) throw new SchemaEditError("A structure has one main group. Add another group inside it.");
        if (attr(node, "ref")) throw new SchemaEditError("This refers to a shared part, which can be listed once.");
        if (attr(copy, "name")) copy.setAttribute("name", freeName(attr(copy, "name")!, kids(parent).map(item => attr(item, "name") || "")));
        parent.insertBefore(copy, node.nextSibling);
        return this.tidy(parent, copy);
      }
      case "move": {
        const attribute = is(node, ...ATTRIBUTES), parent = node.parentNode as Element;
        const row = kids(parent).filter(item => parent === this.root ? is(item, ...Object.keys(GROUPS)) : is(item, ...ATTRIBUTES) === attribute && !is(item, "annotation"));
        const other = row[row.indexOf(node) + command.by];
        if (!other) return node;
        parent.insertBefore(node, command.by < 0 ? other : other.nextSibling);
        this.layout(parent);
        return node;
      }
      case "moveTo": {
        const target = this.need(command.to), apart = (from: Node) => {
          for (let at: Node | null = from; at; at = at.parentNode) if (at === node) throw new SchemaEditError("A field cannot be moved into itself.");
        };
        apart(target);
        if (node.parentNode === this.root) throw new SchemaEditError("Global parts stay at the top level. Duplicate or create a field instead.");
        const old = node.parentNode as Element;
        const [parent, before] = this.place(target, command.where, is(node, ...ATTRIBUTES));
        // The place can be the moved group itself, when it is the main group of its own structure.
        apart(parent);
        this.fits(parent, node);
        if (parent !== old && attr(node, "name") && kids(parent).some(item => item !== node && item.localName === node.localName && attr(item, "name") === attr(node, "name")))
          throw new SchemaEditError(`There is already a field named "${attr(node, "name")}" there.`);
        parent.insertBefore(node, before === node ? node.nextSibling : before);
        this.layout(old);
        return this.tidy(parent, node);
      }
      case "makeType": {
        const inline = child(node, "complexType", "simpleType");
        if (!inline) throw new SchemaEditError("Only a field with its own structure or restrictions can become a shared type.");
        const name = attr(node, "name") || "New", taken = kids(this.root).filter(item => is(item, "complexType", "simpleType")).map(item => attr(item, "name") || "");
        const type = freeName(name[0].toUpperCase() + name.slice(1) + "Type", taken);
        const reference = this.reference(type);
        inline.setAttribute("name", type);
        this.root.appendChild(inline);
        node.setAttribute("type", reference);
        this.layout(node); this.tidy(this.root, inline);
        return node;
      }
    }
  }

  /** The parent and following node for a field placed at a target. Creates the structure it needs. */
  private place(target: Element, where: "inside" | "before" | "after", attribute: boolean): [Element, Element | null] {
    if (where !== "inside" && target.parentNode !== this.root) {
      const parent = target.parentNode as Element, isAttribute = is(target, ...ATTRIBUTES);
      if (attribute === isAttribute && (attribute || is(parent, ...COMPOSITORS))) return [parent, where === "before" ? target : kids(parent)[kids(parent).indexOf(target) + 1] || null];
      if (attribute || is(target, ...ATTRIBUTES) || !is(parent, ...COMPOSITORS)) {
        // An attribute next to an element, or a field next to an attribute, belongs to the same structure.
        let owner: Element = parent;
        while (is(owner, ...COMPOSITORS)) owner = owner.parentNode as Element;
        return this.inside(owner, attribute);
      }
    }
    return this.inside(target, attribute);
  }
  private inside(target: Element, attribute: boolean): [Element, Element | null] {
    if (is(target, "simpleType")) throw new SchemaEditError("A value type cannot hold fields.");
    if (is(target, ...COMPOSITORS)) {
      if (!attribute) return [target, null];
      let owner = target.parentNode as Element;
      while (is(owner, ...COMPOSITORS)) owner = owner.parentNode as Element;
      return this.inside(owner, true);
    }
    if (is(target, "group", "attributeGroup") && attr(target, "ref")) {
      const shared = this.global(target.localName, target, attr(target, "ref"));
      if (!shared) throw new SchemaEditError("This group is defined in another schema.");
      return this.inside(shared, attribute);
    }
    if (is(target, "attribute")) return this.inside(target.parentNode as Element, attribute);
    let body: Element = target;
    if (is(target, "element")) {
      let { type } = this.complexOf(target);
      if (!type) {
        if (attr(target, "ref")) throw new SchemaEditError("This element is defined in another schema.");
        type = this.make("complexType");
        const simple = attr(target, "type"), inline = child(target, "simpleType");
        if (attribute && (inline || simple && this.typeValue(target, simple)[0] !== "any")) {
          // Text with attributes: keep the value type as the content.
          let base = simple;
          if (inline) { this.run({ do: "makeType", path: this.pathOf(target) }); base = attr(target, "type"); }
          type.appendChild(this.make("simpleContent")).appendChild(this.make("extension", { base: base! }));
        } else {
          if (inline) drop(inline);
          if (!attribute) type.appendChild(this.make("sequence"));
        }
        target.removeAttribute("type"); target.removeAttribute("default"); target.removeAttribute("fixed");
        const annotation = child(target, "annotation");
        target.insertBefore(type, annotation ? annotation.nextSibling : target.firstChild);
        this.layout(target); this.layout(type, true);
      }
      body = this.body(type);
    } else if (is(target, "complexType")) body = this.body(target);
    if (attribute) return [body, child(body, "anyAttribute") || null];
    if (body.parentNode && is(body.parentNode as Element, "simpleContent")) throw new SchemaEditError("This element holds text with attributes. Set its type to object before adding fields.");
    let group = child(body, ...COMPOSITORS);
    if (!group) {
      group = this.make("sequence");
      body.insertBefore(group, kids(body).find(item => is(item, ...ATTRIBUTES)) || null);
      this.layout(body);
    }
    return [group, null];
  }
  private add(target: Element, field: NewField, where: "inside" | "before" | "after"): Element {
    const kind = field.kind || "element", group = COMPOSITORS.includes(kind);
    const [parent, before] = this.place(target, where, kind === "attribute");
    const names = kids(parent).map(item => attr(item, "name") || "");
    const node = group ? this.make(kind) : this.make(kind === "attribute" ? "attribute" : "element", { name: freeName(xmlName(field.name) || "field", names) });
    this.fits(parent, node);
    if (is(parent, "all") && (field.max === null || (field.max ?? 1) > 1)) throw new SchemaEditError(ONCE);
    parent.insertBefore(node, before);
    if (!group) this.setType(node, field.type || "string");
    this.set(node, { min: field.min, max: field.max, doc: field.doc, facets: field.facets });
    return this.tidy(parent, node);
  }
  /** The rules of an "all" group: elements only, each at most once, and never inside another group. */
  private fits(parent: Element, node: Element) {
    if (is(node, "all") && is(parent, ...COMPOSITORS)) throw new SchemaEditError("An “all” group can only be the main group of a structure.");
    if (!is(parent, "all")) return;
    if (!is(node, "element")) throw new SchemaEditError("An “all” group can only hold elements.");
    if (!["0", "1", null].includes(attr(node, "maxOccurs"))) throw new SchemaEditError(ONCE);
  }
  private occurs(node: Element, min?: number, max?: number | null) {
    if (is(node, "all") || is(node.parentNode as Element, "all")) { if (max === null || (max ?? 1) > 1 || (min ?? 0) > 1) throw new SchemaEditError(ONCE); }
    if (is(node, "attribute")) {
      if (min !== undefined) { if (min > 0) node.setAttribute("use", "required"); else node.removeAttribute("use"); }
      return;
    }
    if (node.parentNode === this.root || !is(node, "element", ...COMPOSITORS, "group", "any")) return;
    const put = (name: string, value: string | undefined) => {
      if (value === undefined) return;
      if (value === "1") node.removeAttribute(name); else node.setAttribute(name, value);
    };
    put("minOccurs", min === undefined ? undefined : String(min));
    put("maxOccurs", max === undefined ? undefined : max === null ? "unbounded" : String(max));
  }
  private set(node: Element, patch: NodePatch): Element {
    if (patch.name !== undefined && patch.name !== attr(node, "name")) this.rename(node, patch.name);
    const value = is(node, "element", "attribute") && !attr(node, "ref");
    if (patch.type !== undefined && !(patch.type === "object" && is(node, "complexType"))) {
      if (!value && !is(node, "simpleType")) throw new SchemaEditError("Only fields and value types have a type.");
      this.setType(node, patch.type);
    }
    if ((patch.nillable && !is(node, "element")) || (patch.value || patch.fixed) && !value) throw new SchemaEditError("Only a field can have this setting.");
    if (patch.kind && COMPOSITORS.includes(patch.kind) && is(node, ...COMPOSITORS)) node = this.recast(node, patch.kind);
    this.occurs(node, patch.min, patch.max);
    if (patch.nillable !== undefined) { if (patch.nillable) node.setAttribute("nillable", "true"); else node.removeAttribute("nillable"); }
    if (patch.value !== undefined || patch.fixed !== undefined) {
      const value = patch.value ?? attr(node, "fixed") ?? attr(node, "default") ?? "", fixed = patch.fixed ?? node.hasAttribute("fixed");
      node.removeAttribute("fixed"); node.removeAttribute("default");
      if (value) node.setAttribute(fixed ? "fixed" : "default", value);
    }
    if (patch.doc !== undefined) this.setDoc(node, patch.doc);
    if (patch.facets) this.setFacets(node, cleanFacets(patch.facets));
    return node;
  }
  private recast(node: Element, kind: string) {
    if (kind === "all" && is(node.parentNode as Element, ...COMPOSITORS)) throw new SchemaEditError("An “all” group can only be the main group of a structure.");
    if (kind === "all" && kids(node).some(item => !["0", "1", null].includes(attr(item, "maxOccurs")))) throw new SchemaEditError(ONCE);
    if (kind === "all" && kids(node).some(item => !is(item, "element", "annotation"))) throw new SchemaEditError("An “all” group can only hold elements.");
    const next = this.make(kind);
    for (const attribute of Array.from(node.attributes)) next.setAttribute(attribute.name, attribute.value);
    while (node.firstChild) next.appendChild(node.firstChild);
    if (kind === "all") next.removeAttribute("maxOccurs");
    node.parentNode!.replaceChild(next, node);
    return next;
  }
  private setType(node: Element, type: string) {
    const complex = is(node, "element") ? child(node, "complexType") : undefined;
    if (is(node, "simpleType")) {
      if (type === "object" || type === "any") throw new SchemaEditError("A value type is based on another value type.");
      const restriction = child(node, "restriction");
      if (!restriction) throw new SchemaEditError("Edit list and union types in Source.");
      const kept = this.readFacets(restriction);
      restriction.setAttribute("base", type.startsWith("#") ? this.reference(type.slice(1)) : this.reference(type, XS));
      if (Object.keys(kept).length) this.setFacets(node, this.fitting(node, type, kept));
      return;
    }
    if (is(node, "attribute") && (type === "object" || type.startsWith("#") && this.global("complexType", this.root, this.reference(type.slice(1))))) throw new SchemaEditError("An attribute can only hold a value.");
    const simpleContent = complex && child(complex, "simpleContent");
    if (type === "object") {
      if (complex && !simpleContent) return;
      for (const item of kids(node)) if (is(item, "simpleType", "complexType")) drop(item);
      for (const name of ["type", "default", "fixed"]) node.removeAttribute(name);
      const created = this.make("complexType"), annotation = child(node, "annotation");
      created.appendChild(this.make("sequence"));
      // Attributes stay when text content becomes a structure.
      if (simpleContent) for (const item of kids(this.body(complex!))) if (is(item, ...ATTRIBUTES)) created.appendChild(item);
      node.insertBefore(created, annotation ? annotation.nextSibling : node.firstChild);
      this.layout(node); this.layout(created, true);
      return;
    }
    const name = type === "any" ? undefined : type.startsWith("#") ? this.reference(type.slice(1)) : this.reference(type, XS);
    const kept = this.readFacets(this.restrictionOf(node));
    const toComplex = !!name && !!this.global("complexType", this.root, name);
    if (simpleContent && name && !toComplex) { this.body(complex!).setAttribute("base", name); return; }
    for (const item of kids(node)) if (is(item, "simpleType", "complexType")) drop(item);
    if (name) node.setAttribute("type", name); else node.removeAttribute("type");
    if (toComplex || !name) { node.removeAttribute("default"); node.removeAttribute("fixed"); }
    this.layout(node);
    // Limits that also make sense for the new type stay.
    if (name && !toComplex && !type.startsWith("#") && Object.keys(kept).length) {
      const facets = this.fitting(node, type, kept);
      if (Object.keys(facets).length) this.setFacets(node, facets);
    }
  }
  /** The limits that are still possible after a change to this type. */
  private fitting(node: Element, type: string, kept: Facets): Facets {
    if (type.startsWith("#")) return {};
    const whole = DIGITS.test(type) && type !== "decimal", wide = ["integer", "decimal", "long"].includes(type), allowed = this.info(this.pathOf(node))?.facetNames || [];
    const numbers = Object.values(kept).flat().every(value => /^-?\d+$/.test(value as string)) || !whole;
    if (!(allowed.includes("minLength") ? !("minInclusive" in kept) : wide && numbers)) return {};
    return Object.fromEntries(Object.entries(kept).filter(([key]) => allowed.includes(key as keyof Facets) && (key !== "enum" || allowed.includes("minLength"))));
  }
  private setFacets(node: Element, facets: Facets) {
    let restriction = this.restrictionOf(node);
    if (!restriction) {
      if (!Object.keys(facets).length) return;
      const type = attr(node, "type");
      if (!type || is(node, "element") && this.complexOf(node).type) throw new SchemaEditError("Restrictions need a value type such as string or integer.");
      const simple = this.make("simpleType"), annotation = child(node, "annotation");
      restriction = simple.appendChild(this.make("restriction", { base: type })) as Element;
      node.removeAttribute("type");
      node.insertBefore(simple, annotation ? annotation.nextSibling : node.firstChild);
    }
    for (const item of kids(restriction)) if (is(item, ...FACETS)) drop(item);
    for (const [name, value] of Object.entries(facets)) {
      for (const text of Array.isArray(value) ? value : [value]) restriction.appendChild(this.make(name === "enum" ? "enumeration" : name, { value: text as string }));
    }
    const simple = restriction.parentNode as Element;
    if (!is(node, "simpleType") && !kids(restriction).length && attr(restriction, "base") && !child(simple, "annotation")) {
      node.setAttribute("type", attr(restriction, "base")!);
      drop(simple); this.layout(node);
    } else { this.layout(node); this.layout(simple, true); }
  }
  private setDoc(node: Element, doc: string) {
    let annotation = child(node, "annotation");
    const old = annotation ? kids(annotation).filter(item => is(item, "documentation")) : [];
    if (!doc.trim()) {
      old.forEach(drop);
      if (annotation && !kids(annotation).length) { drop(annotation); this.layout(node); }
      return;
    }
    if (!annotation) { annotation = this.make("annotation"); node.insertBefore(annotation, node.firstChild); }
    const target = old[0] || annotation.appendChild(this.make("documentation"));
    old.slice(1).forEach(drop);
    target.textContent = doc.trim();
    this.layout(node); this.layout(annotation);
  }
  private rename(node: Element, wanted: string) {
    const name = xmlName(wanted);
    if (!name) throw new SchemaEditError("Enter a name.");
    const old = attr(node, "name");
    if (old === null) throw new SchemaEditError("Open the shared element to rename it.");
    const type = is(node, "complexType", "simpleType");
    if (kids(node.parentNode!).some(item => item !== node && attr(item, "name") === name && (type ? is(item, "complexType", "simpleType") : item.localName === node.localName)))
      throw new SchemaEditError(`There is already a field or type named "${name}" here.`);
    if (node.parentNode === this.root) {
      const uses = this.references(node);
      for (const item of kids(this.root)) if (item.hasAttributeNS(SELECTION, "generated") && type && this.resolve(item, attr(item, "type") || "").local === old) uses.push({ node: item, attribute: "type" });
      for (const { node: user, attribute } of uses) user.setAttribute(attribute, attr(user, attribute)!.split(/\s+/).map(value => {
        const { uri, local } = this.resolve(user, value);
        return local === old && uri === this.namespace ? value.replace(/[^:]+$/, name) : value;
      }).join(" "));
      for (const key of ["structure", "element"]) {
        const value = this.root.getAttributeNS(SELECTION, key), tag = is(node, "element") ? "element|" : "type|";
        if (value === `${key === "structure" ? tag : ""}{${this.namespace}}${old}` && (key === "structure" || is(node, "element")))
          this.root.setAttributeNS(SELECTION, this.attributeName(key), value.replace(/[^}]+$/, name));
      }
    }
    node.setAttribute("name", name);
  }
  private attributeName(key: string) {
    return Array.from(this.root.attributes).find(item => item.namespaceURI === SELECTION && item.localName === key)?.name || `minaSelection:${key}`;
  }
  /** Forget the default structure when its declaration goes away. */
  private clearSelection(node: Element) {
    const id = `${is(node, "element") ? "element" : "type"}|{${this.namespace}}${attr(node, "name")}`;
    if (this.root.getAttributeNS(SELECTION, "structure") !== id) return;
    for (const item of kids(this.root)) if (item.hasAttributeNS(SELECTION, "generated")) drop(item);
    this.root.removeAttributeNS(SELECTION, "structure"); this.root.removeAttributeNS(SELECTION, "element");
  }
  private setNamespace(uri: string) {
    const old = this.namespace;
    if (uri === old) return;
    if (/\s/.test(uri) || uri === XS) throw new SchemaEditError("Enter a namespace such as urn:company:orders, without spaces.");
    if (!uri && (attr(this.root, "xmlns") || "")) throw new SchemaEditError("This schema uses its default namespace. Change it in Source.");
    const names = kids(this.root).map(item => attr(item, "name")).filter(Boolean);
    const uses: { node: Element; attribute: string; values: [string, boolean][] }[] = [];
    for (const node of Array.from(this.root.getElementsByTagNameNS(XS, "*"))) for (const attribute of REFERENCES) {
      const value = attr(node, attribute);
      if (!value) continue;
      uses.push({ node, attribute, values: value.split(/\s+/).map(item => {
        const { uri: found, local } = this.resolve(node, item);
        return found === old && names.includes(local) ? [local, true] : [item, false];
      }) });
    }
    const prefix = old ? this.prefixFor(old) : undefined;
    if (!uri) this.root.removeAttribute("targetNamespace");
    else {
      if (prefix && !this.prefixFor(uri)) this.root.setAttributeNS(XMLNS, `xmlns:${prefix}`, uri);
      else if (old && attr(this.root, "xmlns") === old) this.root.setAttributeNS(XMLNS, "xmlns", uri);
      this.root.setAttribute("targetNamespace", uri);
      if (!old && !this.root.hasAttribute("elementFormDefault")) this.root.setAttribute("elementFormDefault", "qualified");
    }
    for (const { node, attribute, values } of uses) if (values.some(item => item[1])) node.setAttribute(attribute, values.map(([name, own]) => own ? this.reference(name) : name).join(" "));
    for (const key of ["structure", "element"]) {
      const value = this.root.getAttributeNS(SELECTION, key);
      if (value?.includes(`{${old}}`)) this.root.setAttributeNS(SELECTION, this.attributeName(key), value.replace(`{${old}}`, `{${uri}}`));
    }
  }

  // Layout --------------------------------------------------------------------
  /** Put each child of a changed parent on its own line, in the indentation the file already uses. */
  private layout(node: Element, deep = false) {
    if (is(node, "documentation", "appinfo")) return;
    const nodes = Array.from(node.childNodes);
    if (nodes.some(item => (item.nodeType === 3 || item.nodeType === 4) && item.nodeValue?.trim())) return;
    let depth = 0;
    for (let at: Node | null = node; at && at !== this.root; at = at.parentNode) depth += 1;
    const unit = this.unit();
    for (const item of nodes) if (item.nodeType === 3) drop(item);
    const rest = Array.from(node.childNodes);
    for (const item of rest) node.insertBefore(this.doc.createTextNode("\n" + unit.repeat(depth + 1)), item);
    if (rest.length) node.appendChild(this.doc.createTextNode("\n" + unit.repeat(depth)));
    if (deep) for (const item of kids(node)) this.layout(item, true);
  }
  private indent = "";
  private unit() {
    if (!this.indent) {
      for (const item of Array.from(this.root.childNodes)) {
        const found = item.nodeType === 3 && item.nodeValue?.match(/\n([ \t]+)$/)?.[1];
        if (found) { this.indent = found; break; }
      }
      this.indent ||= "  ";
    }
    return this.indent;
  }
  private tidy(parent: Element, node: Element) {
    this.unit(); this.layout(parent); this.layout(node, true);
    return node;
  }
  pretty(): string {
    this.unit(); this.layout(this.root, true);
    return this.apply({ do: "namespace", value: this.namespace }).text;
  }
}
