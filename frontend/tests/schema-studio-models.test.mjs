import assert from "node:assert/strict";
import test, { after } from "node:test";
import { DOMParser as XmlParser, XMLSerializer } from "@xmldom/xmldom";
import { createServer } from "vite";

Object.assign(globalThis, {
  DOMParser: class extends XmlParser { constructor() { super({ errorHandler: (_, message) => { throw new Error(message); } }); } },
  XMLSerializer,
});
const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent" });
after(() => server.close());
const { XsdModel } = await server.ssrLoadModule("/src/xsd-studio/xsdModel.ts");
const { opensInDesigner } = await server.ssrLoadModule("/src/schemaAssets.ts");
const { JsonModel } = await server.ssrLoadModule("/src/xsd-studio/jsonModel.ts");
const { suggestions } = await server.ssrLoadModule("/src/xsd-studio/sourceAssist.ts");
const { buildRows, typedPatch } = await server.ssrLoadModule("/src/xsd-studio/SchemaTree.tsx");
const shapes = await server.ssrLoadModule("/src/xsd-studio/shape.ts");

const order = `<?xml version="1.0" encoding="UTF-8"?>
<!-- Owned by the sales team -->
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:o="urn:orders" targetNamespace="urn:orders" elementFormDefault="qualified">
  <xs:element name="order">
    <xs:complexType>
      <xs:sequence>
        <xs:element name="id" type="xs:string"/>
        <!-- keep me -->
        <xs:element name="ship" type="o:Address" minOccurs="0"/>
      </xs:sequence>
    </xs:complexType>
  </xs:element>
  <xs:complexType name="Address">
    <xs:sequence>
      <xs:element name="city" type="xs:string"/>
      <xs:element name="next" type="o:Address" minOccurs="0"/>
    </xs:sequence>
  </xs:complexType>
</xs:schema>`;
const xsd = text => {
  const state = { model: new XsdModel(text), text };
  state.do = command => { const edit = state.model.apply(command); state.text = edit.text; state.model = new XsdModel(edit.text); state.select = edit.select; return state; };
  state.names = path => state.model.children(path).map(item => state.model.info(item).name);
  return state;
};
const json = value => {
  const state = { model: new JsonModel(typeof value === "string" ? value : JSON.stringify(value)) };
  state.do = command => { const edit = state.model.apply(command); state.model = new JsonModel(edit.text); state.value = JSON.parse(edit.text); state.select = edit.select; return state; };
  return state;
};
const fail = (action, pattern) => assert.throws(action, error => pattern.test(error.message));

test("an XSD edit changes only what was asked", () => {
  const next = xsd(order).do({ do: "set", path: "0.0.0.0", patch: { name: "orderId", max: null, doc: "The key" } });
  assert.equal(next.text, order.replace(`<xs:element name="id" type="xs:string"/>`, `<xs:element name="orderId" type="xs:string" maxOccurs="unbounded">
          <xs:annotation>
            <xs:documentation>The key</xs:documentation>
          </xs:annotation>
        </xs:element>`));
});

test("fields of a shared type are shown where they are used and edited in one place", () => {
  const state = xsd(order), ship = state.model.children("0.0.0")[1];
  assert.equal(state.model.info(ship).shared, "Address");
  const [group] = state.model.children(ship);
  assert.deepEqual(state.names(group), ["city", "next"]);
  assert.equal(state.model.usages("1"), 2);
  state.do({ do: "add", path: ship, field: { name: "zip code", type: "string", min: 0 }, where: "inside" });
  assert.match(state.text, /name="Address">\s*<xs:sequence>[\s\S]*name="zip_code" type="xs:string" minOccurs="0"/);
  state.do({ do: "set", path: "1", patch: { name: "Place" } });
  assert.equal((state.text.match(/type="o:Place"/g) || []).length, 2);
  assert.deepEqual(state.model.problems(), []);
});

test("attributes, restrictions, structures and shared types are written as valid XSD", () => {
  const state = xsd(order);
  state.do({ do: "add", path: "0.0.0.0", field: { name: "lang", kind: "attribute", type: "language", min: 1 }, where: "inside" });
  assert.match(state.text, /<xs:simpleContent>\s*<xs:extension base="xs:string">\s*<xs:attribute name="lang" type="xs:language" use="required"\/>/);
  state.do({ do: "add", path: "0", field: { name: "status", type: "string", facets: { enum: ["NEW", "PAID"] } }, where: "inside" });
  assert.deepEqual(state.model.info(state.select).facets, { enum: ["NEW", "PAID"] });
  const status = state.select;
  state.do({ do: "makeType", path: status });
  assert.equal(state.model.info(status).type, "#StatusType");
  state.do({ do: "set", path: status, patch: { type: "decimal" } });
  assert.equal(state.model.info(status).type, "decimal");
  state.do({ do: "set", path: status, patch: { facets: { minInclusive: "1" } } }).do({ do: "set", path: status, patch: { facets: {} } });
  assert.match(state.text, /name="status" type="xs:decimal"\/>/);
  state.do({ do: "add", path: "0.0.0", field: { name: "", kind: "choice" }, where: "inside" });
  state.do({ do: "add", path: state.select, field: { name: "card" }, where: "inside" });
  assert.match(state.text, /<xs:choice>\s*<xs:element name="card" type="xs:string"\/>\s*<\/xs:choice>/);
  fail(() => state.model.apply({ do: "moveTo", path: "0.0.0", to: "0.0.0.2", where: "inside" }), /into itself/);
  fail(() => state.model.apply({ do: "set", path: "0.0.0.1", patch: { name: "id" } }), /already/);
});

test("moving, duplicating and removing keep comments and the order of the rest", () => {
  const state = xsd(order);
  state.do({ do: "duplicate", path: "0.0.0.0" });
  assert.deepEqual(state.names("0.0.0"), ["id", "id2", "ship"]);
  state.do({ do: "move", path: "0.0.0.2", by: -1 }).do({ do: "remove", path: "0.0.0.0" });
  assert.deepEqual(state.names("0.0.0"), ["ship", "id2"]);
  assert.match(state.text, /<!-- keep me -->/);
  assert.match(state.text, /<!-- Owned by the sales team -->/);
});

test("a namespace can be added and changed without breaking references", () => {
  const plain = `<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="a" type="T"/><xs:complexType name="T"><xs:sequence/></xs:complexType></xs:schema>`;
  const state = xsd(plain).do({ do: "namespace", value: "urn:a" });
  assert.match(state.text, /targetNamespace="urn:a"/);
  assert.equal(state.model.info("0").type, "#T");
  state.do({ do: "namespace", value: "urn:b" });
  assert.equal(state.model.info("0").type, "#T");
  assert.equal(state.model.usages("1"), 1);
  state.do({ do: "namespace", value: "" });
  assert.equal(state.model.info("0").type, "#T");
  // XML Schema as the default namespace: built-in types have no prefix.
  const bare = xsd(`<schema xmlns="http://www.w3.org/2001/XMLSchema"><element name="a" type="string"/></schema>`);
  bare.do({ do: "add", path: "0", field: { name: "b", type: "integer" }, where: "inside" });
  assert.match(bare.text, /<element name="b" type="integer"\/>/);
});

test("the default structure follows a rename and is forgotten when removed", () => {
  const text = order.replace("<xs:schema ", '<xs:schema xmlns:minaSelection="urn:mina:schema-selection" minaSelection:structure="element|{urn:orders}order" minaSelection:element="{urn:orders}order" ');
  const state = xsd(text).do({ do: "set", path: "0", patch: { name: "sale" } });
  assert.match(state.text, /minaSelection:structure="element\|\{urn:orders\}sale"/);
  assert.match(state.text, /minaSelection:element="\{urn:orders\}sale"/);
  state.do({ do: "remove", path: "0" });
  assert.doesNotMatch(state.text, /minaSelection:structure=/);
});

test("problems name what is wrong", () => {
  const state = xsd(order.replace('type="xs:string"/>', 'type="xs:strin"/>').replace('type="o:Address" minOccurs="0"/>', 'type="o:Gone" minOccurs="3"/>'));
  const messages = state.model.problems().map(item => item.message).join("\n");
  assert.match(messages, /"xs:strin" does not exist/); assert.match(messages, /"o:Gone" does not exist/); assert.match(messages, /smallest count is larger/);
  fail(() => new XsdModel("<a/>"), /xs:schema/);
});

const person = { $schema: "https://json-schema.org/draft/2020-12/schema", type: "object", required: ["id"], "x-owner": "sales", properties: { id: { type: "string" }, home: { $ref: "#/$defs/Address" }, tags: { type: "array", items: { type: "string", maxLength: 5 } } },
  $defs: { Address: { type: "object", properties: { city: { type: "string" } } } } };
test("JSON Schema fields, lists and shared types are edited the same way", () => {
  const state = json(person), field = name => JSON.stringify(["properties", name]);
  assert.deepEqual([state.model.info(field("tags")).max, state.model.info(field("tags")).facets], [null, { maxLength: "5" }]);
  state.do({ do: "set", path: field("id"), patch: { name: "key", type: "integer", facets: { minInclusive: "1" } } });
  assert.deepEqual(Object.keys(state.value.properties), ["key", "home", "tags"]);
  assert.deepEqual([state.value.required, state.value.properties.key], [["key"], { type: "integer", minimum: 1 }]);
  state.do({ do: "set", path: field("key"), patch: { max: null, min: 0 } });
  assert.deepEqual(state.value.properties.key, { type: "array", items: { type: "integer", minimum: 1 } });
  assert.equal(state.value.required, undefined);
  state.do({ do: "set", path: field("key"), patch: { max: 1 } });
  assert.deepEqual(state.value.properties.key, { type: "integer", minimum: 1 });
  state.do({ do: "add", path: field("home"), field: { name: "zip", min: 0 }, where: "inside" });
  assert.deepEqual(Object.keys(state.value.$defs.Address.properties), ["city", "zip"]);
  state.do({ do: "set", path: JSON.stringify(["$defs", "Address"]), patch: { name: "Post/Box" } });
  assert.equal(state.value.properties.home.$ref, "#/$defs/Post~1Box");
  assert.equal(state.model.info(field("home")).shared, "Post/Box");
  fail(() => state.model.apply({ do: "remove", path: JSON.stringify(["$defs", "Post/Box"]) }), /still used/);
  assert.equal(state.value["x-owner"], "sales");
});

test("long numbers in a JSON Schema keep every digit", () => {
  const state = json('{"type":"object","properties":{"n":{"type":"integer","maximum":12345678901234567890},"m":{"type":"string"}}}');
  assert.match(state.model.apply({ do: "set", path: '["properties","m"]', patch: { name: "k" } }).text, /"maximum": 12345678901234567890/);
});

test("only schemas open in the designer, not samples or Avro", () => {
  assert.equal(opensInDesigner({ name: "a.schema.json", content: "{}" }), true);
  assert.equal(opensInDesigner({ name: "a.json", content: JSON.stringify(person) }), true);
  assert.equal(opensInDesigner({ name: "a.json", content: '{"id":1}' }), false);
  assert.equal(opensInDesigner({ name: "a.json", content: JSON.stringify(person), sample: true }), false);
  assert.equal(opensInDesigner({ name: "a.avsc", content: '{"type":"record","properties":{}}' }), false);
});

test("an outline becomes an XSD or a JSON Schema and back", () => {
  const text = `order\n  @version?: string\n  id: string(1..30)\n  status: "NEW" | "PAID"\n  lines+\n    sku: string\n    qty: integer(1..99)\n  note?: string  // Free text`;
  const created = shapes.outlineShapes(text), made = shapes.writeXsd(created).text;
  assert.match(made, /<xs:element name="lines" maxOccurs="unbounded">/);
  assert.match(made, /<xs:attribute name="version" type="xs:string"\/>/);
  const again = shapes.modelShapes(new XsdModel(made));
  assert.equal(shapes.toOutline(again.shapes), text.replace("  @version?: string\n", "") + "\n  @version?: string");
  const schema = JSON.parse(shapes.writeJsonSchema(created).text);
  assert.deepEqual(schema.required, ["id", "status", "lines"]);
  assert.deepEqual(schema.properties.lines.items.properties.qty, { type: "integer", minimum: 1, maximum: 99 });
  assert.throws(() => shapes.outlineShapes("a\n  b: strng"), error => error.line === 2 && /strng/.test(error.message));
  for (const template of shapes.templates) assert.deepEqual(new XsdModel(shapes.writeXsd(shapes.outlineShapes(template.outline)).text).problems(), []);
});

test("samples keep codes as text, merge every list item and keep the namespace", () => {
  const created = shapes.jsonShapes('{"order":{"code":"007","total":1.5,"big":1,"lines":[{"a":1},{"a":2.5,"b":true}],"empty":null}}');
  const text = shapes.writeXsd(created).text;
  assert.match(text, /<xs:element name="order">/);
  assert.match(text, /name="code" type="xs:string"/);
  assert.match(text, /name="a" type="xs:decimal"/);
  assert.match(text, /name="b" type="xs:boolean" minOccurs="0"/);
  assert.match(text, /name="empty" type="xs:string" nillable="true"/);
  const xml = shapes.xmlShapes('<o:order xmlns:o="urn:o" id="007"><o:line n="1">x</o:line><o:line n="2">y</o:line><o:date>2026-02-30</o:date></o:order>');
  const xsdText = shapes.writeXsd(xml).text;
  assert.match(xsdText, /targetNamespace="urn:o"/); assert.match(xsdText, /name="id" type="xs:string" use="required"/); assert.match(xsdText, /name="date" type="xs:string"/);
  assert.match(xsdText, /name="line" maxOccurs="unbounded"/);
  assert.match(shapes.writeXsd(shapes.csvShapes('id;name\n1;"a;b"\n2;')).text, /name="name" type="xs:string" minOccurs="0"/);
  assert.match(shapes.writeXsd(shapes.jsonShapes('{"first name":1}')).text, /name="first_name"/);
});

test("conversion and example documents cover shared, repeating and endless types", () => {
  const model = new XsdModel(order), schema = JSON.parse(shapes.convert(model, "json").text);
  assert.deepEqual(schema.properties.ship.properties.city, { type: "string" });
  const example = shapes.exampleDocument(model).text;
  assert.match(example, /<order xmlns="urn:orders">[\s\S]*<ship>\s*<city>city<\/city>/);
  assert.deepEqual(JSON.parse(shapes.exampleDocument(new JsonModel(JSON.stringify(person))).text), { id: "id", home: { city: "city" }, tags: ["tags", "tags"] });
});

test("options of a JSON choice hold fields, and the first one replaces the empty option", () => {
  const state = json({ type: "object", properties: {} }).do({ do: "add", path: "[]", field: { name: "", kind: "choice" }, where: "inside" });
  const group = state.select;
  state.do({ do: "add", path: group, field: { name: "field", type: "string" }, where: "inside" }).do({ do: "set", path: state.select, patch: { name: "card", type: "string", min: 1, max: 1 } });
  state.do({ do: "add", path: state.select, field: { name: "iban", type: "string" }, where: "after" });
  assert.deepEqual(state.value.oneOf, [{ title: "card", type: "object", properties: { card: { type: "string" } }, required: ["card"] }, { title: "iban", type: "object", properties: {} }]);
});

test("an all group keeps its own rules", () => {
  const state = xsd(order).do({ do: "set", path: "0.0.0", patch: { kind: "all" } });
  assert.match(state.text, /<xs:all>/);
  fail(() => state.model.apply({ do: "set", path: "0.0.0.0", patch: { max: null } }), /at most once/);
  fail(() => new XsdModel(state.text).apply({ do: "add", path: "0.0.0", field: { name: "", kind: "choice" }, where: "inside" }), /only hold elements/);
  fail(() => new XsdModel(order).apply({ do: "duplicate", path: "0.0.0" }), /one main group/);
  fail(() => new XsdModel(order).apply({ do: "set", path: "0.0.0", patch: { type: "string" } }), /have a type/);
});

test("limits that fit the new type stay, others go", () => {
  const text = shapes.writeXsd(shapes.outlineShapes("a\n  n: integer(1..9)\n  s: string(2..5)")).text, state = xsd(text);
  state.do({ do: "set", path: "0.0.0.0", patch: { type: "decimal" } });
  assert.deepEqual(state.model.info("0.0.0.0").facets, { minInclusive: "1", maxInclusive: "9" });
  state.do({ do: "set", path: "0.0.0.0", patch: { type: "string" } });
  assert.deepEqual(state.model.info("0.0.0.0").facets, {});
});

test("names accept the quick notation", () => {
  const types = [{ value: "#Address", label: "Address", group: "" }];
  assert.deepEqual(typedPatch("price", "xsd", types), { name: "price" });
  assert.deepEqual(typedPatch("price: decimal?", "json", types), { name: "price", type: "number", min: 0, max: 1 });
  assert.deepEqual(typedPatch("home: Address*", "xsd", types), { name: "home", type: "#Address", min: 0, max: null });
  assert.deepEqual(typedPatch('state: "A" | "B"', "xsd", types), { name: "state", type: "string", min: 1, max: 1, facets: { enum: ["A", "B"] } });
  assert.deepEqual(typedPatch("tags*", "xsd", types), { name: "tags", min: 0, max: null });
  assert.throws(() => typedPatch("a: strng", "xsd", types), /not a known type/);
});

test("a type that contains itself opens step by step", () => {
  const { rows, cut } = buildRows(new XsdModel(order), "0", new Map());
  assert.equal(cut, false);
  assert.ok(rows.length < 12);
  const next = rows.find(row => row.info.name === "next");
  assert.deepEqual([next.again, next.open, next.hasKids], [true, false, true]);
  assert.ok(buildRows(new XsdModel(order), "0", new Map([[next.key, true]])).rows.length > rows.length);
});

test("source suggestions go in at the cursor", () => {
  const accept = (format, text, model) => {
    const caret = text.indexOf("¦"), plain = text.replace("¦", ""), [first] = suggestions(format, plain, caret, model);
    return first && plain.slice(0, first.from) + first.insert + plain.slice(first.to);
  };
  const head = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:o="urn:orders" targetNamespace="urn:orders">';
  assert.equal(accept("xsd", `${head}<ele¦</xs:schema>`), `${head}<xs:element name="" type="xs:string"/></xs:schema>`);
  assert.equal(accept("xsd", `${head}<xs:element name="a" type="addr¦"/>`, new XsdModel(order)), `${head}<xs:element name="a" type="o:Address"/>`);
  assert.equal(accept("xsd", `${head}<xs:element name="a" minO¦/>`), `${head}<xs:element name="a" minOccurs=""/>`);
  assert.equal(accept("xsd", `${head}<xs:sequence></¦`), `${head}<xs:sequence></xs:sequence>`);
  assert.equal(accept("json", '{"type": "int¦"}'), '{"type": "integer"}');
  assert.equal(accept("json", '{"requ¦"}'), '{"required": [""]}');
  assert.equal(accept("json", '{"properties": {"ty¦"}}'), undefined);
  assert.equal(accept("json", '{"$ref": "#/¦"}', new JsonModel(JSON.stringify(person))), '{"$ref": "#/$defs/Address"}');
});

test("repeated groups and patterns keep their meaning in examples and conversion", () => {
  const text = shapes.writeXsd(shapes.outlineShapes("a\n  x: string\n  y: string")).text.replace("<xs:sequence>", '<xs:sequence maxOccurs="5">');
  assert.match(shapes.exampleDocument(new XsdModel(text)).text, /<a>\s*<x>x<\/x>\s*<y>y<\/y>\s*<\/a>/);
  const model = new JsonModel('{"type":"object","properties":{"p":{"type":"string","pattern":"^[A-Z]+$"},"q":{"type":"string","pattern":"x"}}}'), made = shapes.convert(model, "xsd").text;
  assert.match(made, /<xs:pattern value="\[A-Z\]\+"\/>/); assert.match(made, /<xs:pattern value="\.\*x\.\*"\/>/);
  assert.equal(JSON.parse(shapes.convert(new XsdModel(made), "json").text).properties.p.pattern, "^(?:[A-Z]+)$");
});

test("the main group of a structure cannot be dropped into itself", () => {
  const text = shapes.writeXsd(shapes.outlineShapes("order\n  id: string")).text;
  for (const where of ["before", "after", "inside"]) fail(() => new XsdModel(text).apply({ do: "moveTo", path: "0.0.0", to: "0", where }), /into itself/);
});

test("a shared value type drops limits that no longer fit", () => {
  const text = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:simpleType name="Code"><xs:restriction base="xs:string"><xs:enumeration value="NEW"/><xs:maxLength value="9"/></xs:restriction></xs:simpleType></xs:schema>';
  assert.doesNotMatch(xsd(text).do({ do: "set", path: "0", patch: { type: "dateTime" } }).text, /enumeration|maxLength/);
  assert.match(xsd(text).do({ do: "set", path: "0", patch: { type: "token" } }).text, /base="xs:token">\s*<xs:enumeration/);
});

test("a JSON field that uses a shared list is a list", () => {
  const model = new JsonModel('{"type":"object","properties":{"mails":{"$ref":"#/$defs/Mails"},"no":{"type":["string","null"]}},"$defs":{"Mails":{"type":"array","items":{"type":"string"}}}}');
  assert.deepEqual(JSON.parse(shapes.exampleDocument(model).text).mails, ["mails", "mails"]);
  assert.equal(JSON.parse(model.apply({ do: "set", path: '["properties","no"]', patch: { type: "null" } }).text).properties.no.type, "null");
});

test("examples say why no document can match", () => {
  const head = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">';
  assert.match(shapes.exampleDocument(new XsdModel(`${head}<xs:complexType name="A"><xs:sequence/></xs:complexType></xs:schema>`)).notes.join(), /only types/);
  assert.match(shapes.exampleDocument(new XsdModel(`${head}<xs:element name="a"><xs:complexType><xs:sequence><xs:choice/></xs:sequence></xs:complexType></xs:element></xs:schema>`)).notes.join(), /no options/);
});

test("a new schema can be built in Design from nothing, in both formats", () => {
  for (const format of ["xsd", "json"]) {
    let text = shapes.emptySchema(format), model = shapes.openModel(format, text);
    assert.deepEqual(model.problems(), []);
    assert.equal(model.globals().length, 1);
    const run = command => { const edit = model.apply(command); text = edit.text; model = shapes.openModel(format, text); return edit.select; };
    let at = run({ do: "set", path: model.globals()[0].path, patch: typedPatch("Order", format, []) }) ?? model.globals()[0].path;
    at = run({ do: "add", path: at, field: { name: "id", type: "string" }, where: "inside" });
    run({ do: "add", path: at, field: { name: "price", type: "decimal" }, where: "after" });
    assert.match(text, /Order/); assert.match(text, /id/); assert.match(text, /price/);
    assert.deepEqual(model.problems(), []);
  }
});

test("Design is available for a new schema", async () => {
  const { readFile } = await import("node:fs/promises");
  const source = await readFile(new URL("../src/xsd-studio/XsdStudio.tsx", import.meta.url), "utf8");
  assert.match(source, /disabled=\{!text\.trim\(\) && id === "test"\}/);
  assert.match(source, /id === "design" && !text\.trim\(\)\) \{ startDesign\(\)/);
});
