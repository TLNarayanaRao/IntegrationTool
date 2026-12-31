// The field form of an inline XSD: add, change and remove elements without damaging the rest of the document.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { DOMParser as XmlParser, XMLSerializer } from "@xmldom/xmldom";
import { createServer } from "vite";

const XS = "http://www.w3.org/2001/XMLSchema";
// xmldom has no children, remove(), append() or browser-style namespace lookups.
const elementPrototype = Object.getPrototypeOf(new XmlParser().parseFromString("<a/>", "application/xml").documentElement);
const lookup = (node, prefix) => {
  for (let current = node; current?.nodeType === 1; current = current.parentNode) {
    const name = prefix ? `xmlns:${prefix}` : "xmlns";
    if (current.hasAttribute(name)) return current.getAttribute(name) || null;
  }
  return null;
};
Object.defineProperties(elementPrototype, {
  children: { configurable: true, get() { return Array.from(this.childNodes).filter(node => node.nodeType === 1); } },
  remove: { configurable: true, value() { this.parentNode.removeChild(this); } },
  append: { configurable: true, value(node) { this.appendChild(node); } },
  lookupNamespaceURI: { configurable: true, value(prefix) { return lookup(this, prefix); } },
  lookupPrefix: { configurable: true, value(uri) {
    for (let node = this; node?.nodeType === 1; node = node.parentNode)
      for (const attribute of Array.from(node.attributes)) if (attribute.name.startsWith("xmlns:") && attribute.value === uri) return attribute.name.slice(6);
    return null;
  } },
});
Object.assign(globalThis, { XMLSerializer, DOMParser: class { parseFromString(text, type) { return new XmlParser({ errorHandler: () => {} }).parseFromString(text, type); } } });

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent", optimizeDeps: { noDiscovery: true } });
test.after(() => vite.close());
const { editMapperXsd } = await vite.ssrLoadModule("/src/mapperXsd.ts");

const wrap = (body, attributes = "") => `<xs:schema xmlns:xs="${XS}"${attributes}>${body}</xs:schema>`;
const order = wrap('<xs:element name="order"><xs:complexType><xs:sequence><xs:element name="id" type="xs:string"/></xs:sequence></xs:complexType></xs:element>');
const edit = (text, path, { type = "string", required = false, repeating = false, remove = false, nillable } = {}) =>
  editMapperXsd(text, path.split("."), type, required, repeating, remove, nillable);
/** The attributes of the named element, without the name. */
const attributes = (text, name) => {
  const found = Array.from(new XmlParser().parseFromString(text, "application/xml").getElementsByTagNameNS(XS, "element")).filter(node => node.getAttribute("name") === name);
  assert.equal(found.length, 1, `${name}: ${found.length}`);
  return Object.fromEntries(Array.from(found[0].attributes).filter(item => item.name !== "name" && !item.name.startsWith("xmlns")).map(item => [item.name, item.value]));
};

test("a field is added inside its parent with its type and occurrence", () => {
  const types = { string: "xs:string", integer: "xs:integer", number: "xs:decimal", boolean: "xs:boolean" };
  for (const [type, xsd] of Object.entries(types))
    assert.deepEqual(attributes(edit(order, "order.extra", { type }), "extra"), { minOccurs: "0", maxOccurs: "1", type: xsd });
  assert.deepEqual(attributes(edit(order, "order.extra", { required: true, repeating: true }), "extra"), { minOccurs: "1", maxOccurs: "unbounded", type: "xs:string" });
  assert.deepEqual(attributes(edit(order, "order.extra"), "id"), { type: "xs:string" });
});

test("a root element has no occurrence, and cannot repeat", () => {
  assert.deepEqual(attributes(edit(order, "invoice", { required: true }), "invoice"), { type: "xs:string" });
  assert.throws(() => edit(order, "invoice", { repeating: true }), /does not permit repeating/);
  assert.throws(() => edit(wrap('<xs:element name="o"><xs:complexType><xs:all/></xs:complexType></xs:element>'), "o.x", { repeating: true }), /does not permit repeating/);
});

test("an object can be filled at once, and kept when it is saved again", () => {
  let text = edit(order, "order.customer", { type: "object" });
  text = edit(text, "order.customer.name");
  text = edit(text, "order.customer", { type: "object", required: true });
  assert.equal(attributes(text, "customer").minOccurs, "1");
  assert.equal(attributes(text, "name").type, "xs:string");
});

test("changing a field keeps one element, and nillable follows the choice", () => {
  let text = edit(order, "order.id", { type: "integer", nillable: true });
  assert.deepEqual(attributes(text, "id"), { type: "xs:integer", minOccurs: "0", maxOccurs: "1", nillable: "true" });
  text = edit(text, "order.id", { type: "integer" });
  assert.equal(attributes(text, "id").nillable, "true", "keep leaves it");
  text = edit(text, "order.id", { type: "integer", nillable: false });
  assert.equal(attributes(text, "id").nillable, undefined);
  assert.equal(attributes(edit(order, "order.none", { type: "null" }), "none").nillable, "true");
});

test("removing takes only that field, and a field that is not there is reported", () => {
  const text = edit(edit(order, "order.extra"), "order.id", { remove: true });
  assert.doesNotMatch(text, /name="id"/);
  assert.match(text, /name="extra"/);
  assert.throws(() => edit(order, "order.missing", { remove: true }), /There is no field order\.missing/);
  assert.throws(() => edit(order, "nothing.id", { remove: true }), /Create the parent field nothing first/);
});

test("a named type of the same schema is followed, a foreign or simple one is not replaced", () => {
  const named = wrap('<xs:element name="order" type="tns:Order"/><xs:complexType name="Order"><xs:sequence/></xs:complexType><xs:element name="s"><xs:simpleType/></xs:element>',
    ' xmlns:tns="urn:orders" targetNamespace="urn:orders"');
  const text = edit(named, "order.total", { type: "number" });
  assert.equal(attributes(text, "total").type, "xs:decimal");
  assert.equal(attributes(text, "order").type, "tns:Order");
  assert.equal(attributes(edit(named, "order", { type: "object" }), "order").type, "tns:Order");
  assert.throws(() => edit(order, "order.id", { type: "object" }), /scalar or external type/);
  assert.throws(() => edit(named, "s"), /inline type/);
  assert.throws(() => edit(order, "order"), /inline type/);
  assert.throws(() => edit(order, "order.id.deep"), /must contain a local complex type/);
});

test("a schema in the default namespace gets a usable type prefix", () => {
  const text = edit(`<schema xmlns="${XS}"/>`, "id");
  assert.match(text, new RegExp(`xmlns:xs="${XS.replace(/[.]/g, "\\.")}"`));
  assert.equal(attributes(text, "id").type, "xs:string");
  const taken = edit(`<schema xmlns="${XS}" xmlns:xs="urn:other"/>`, "id");
  assert.equal(attributes(taken, "id").type, "xs_:string");
});

test("text that is no schema, or is damaged, is refused and never rewritten", () => {
  assert.throws(() => edit("<a/>", "id"), /valid XML Schema/);
  // What Chrome returns for an unclosed element: the schema root with the error inside.
  const browser = globalThis.DOMParser;
  globalThis.DOMParser = class { parseFromString() {
    return new XmlParser().parseFromString(wrap('<parsererror xmlns="http://www.w3.org/1999/xhtml">error on line 1</parsererror>'), "application/xml");
  } };
  try { assert.throws(() => edit("unclosed", "id"), /not well-formed/); }
  finally { globalThis.DOMParser = browser; }
});

test("the JSON form reports a field that is not there as well", async () => {
  const editor = await readFile(new URL("../src/ActivityEditor.tsx", import.meta.url), "utf8");
  assert.match(editor, /if \(remove && !Object\.prototype\.hasOwnProperty\.call\(parent\.properties, name\)\) throw new Error\(`There is no field/);
});
