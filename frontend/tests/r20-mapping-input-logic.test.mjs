// Guided conditions, Subtask input, AI Build understanding, assertions, properties, packages, IDoc and XSD helpers.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { DOMParser as XmlParser, XMLSerializer } from "@xmldom/xmldom";
import { createServer } from "vite";

// xmldom has no children, remove() or querySelector(); xsdSelection.ts needs those three.
const Node = Object.getPrototypeOf(Object.getPrototypeOf(new XmlParser().parseFromString("<a/>", "application/xml").documentElement));
const ElementPrototype = Object.getPrototypeOf(new XmlParser().parseFromString("<a/>", "application/xml").documentElement);
Object.defineProperty(ElementPrototype, "children", { configurable: true, get() { return Array.from(this.childNodes).filter(node => node.nodeType === 1); } });
Object.defineProperty(ElementPrototype, "remove", { configurable: true, value() { this.parentNode.removeChild(this); } });
Object.defineProperty(ElementPrototype, "lookupNamespaceURI", { configurable: true, value(prefix) {
  if (prefix) return Node.lookupNamespaceURI.call(this, prefix) || null;
  for (let node = this; node?.nodeType === 1; node = node.parentNode) if (node.hasAttribute("xmlns")) return node.getAttribute("xmlns") || null;
  return null;
} });
Object.assign(globalThis, {
  DOMParser: class { parseFromString(text, type) {
    const doc = new XmlParser({ errorHandler: () => {} }).parseFromString(text, type);
    doc.querySelector = () => null;
    return doc;
  } }, XMLSerializer,
});

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent" });
test.after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const b = await load("mappingAssistBuilders.ts");
const input = await load("subtaskInput.ts");
const ai = await load("aiUnderstanding.ts");
const assertions = await load("mypyUnitAssertions.ts");
const props = await load("propertyNames.ts");
const packages = await load("ProjectPackages.tsx");
const idoc = await load("idocParser.ts");
const security = await load("securityActivities.ts");
const resilience = await load("activityResilience.ts");
const xsd = await load("xsdSelection.ts");

/* ------------------------------------------------------------------ guided conditions */

const reopen = (text, paths) => { const parsed = b.parseCondition(text, paths); return parsed && b.conditionExpression(parsed, paths); };
for (const text of [
  '${a} = "x"', '${a} = "5"', '${a} = 5', '${a} = -1.5', '${a} = "true"', '${a} != true', '${a} = ""', '${a.b[1].c} >= ${d.e}', "empty(${a})", "exists(${a})",
  'contains(${a}, "x, y")', 'contains(${a}, "5")', 'matches(${a}, "^\\\\d+$")', 'startsWith(${a}, "(")', '${a} = "x" and ${b} = "y or z"', '(${a} = "x" or ${a} = "y") and ${b} = 1',
  '${a} = "say \\"hi\\""', './qty > 1', '${größe} = "ä"', '${constructor} = "x"', '${properties.limit} < 5', '${a} = "${b}"',
]) test(`guided condition keeps its meaning when reopened: ${text}`, () => assert.equal(reopen(text), text));

test("a condition on the text null does not become a condition on a missing value", () => {
  assert.equal(reopen('${status} = "null"'), '${status} = "null"');
});
// BUG: mappingAssistBuilders.ts:162 drops quotes that keepAsWritten or quoted then read as code, not as text.
for (const text of ['${size} = "XL(tall)"', '${path} = ".."', '${name} = "\'A\'"'])
  test(`a quoted value that looks like an expression stays text: ${text}`, () => assert.equal(reopen(text), text));
// BUG: mappingAssistBuilders.ts:162 drops the quotes of a value that has the name of a data path, and line 80 makes it a reference.
test("a quoted value with the name of a field stays text", () => {
  assert.equal(reopen('${type} = "status"', ["type", "status"]), '${type} = "status"');
});
// BUG: mappingAssistBuilders.ts:164 strips ${...}, and fieldExpression (line 51) does not put it back for such a name.
for (const field of ["Read.order date", "Read.a/b"])
  test(`a field called ${field} is still a reference after reopening`, () => assert.equal(reopen(`\${${field}} = "x"`), `\${${field}} = "x"`));
// BUG: mappingAssistBuilders.ts:118 takes an apostrophe inside a word for an opening quote.
test("is one of: a name with an apostrophe does not swallow the values after it", () => {
  assert.equal(b.conditionPartExpression({ field: "name", operator: "oneOf", value: "O'Brien, Smith" }), '(${name} = "O\'Brien" or ${name} = "Smith")');
});
test("is one of: a list saved with an apostrophe reopens with every value", () => {
  const text = '(${name} = "O\'Brien" or ${name} = "Smith")'; // BUG: same cause as above, through parsePart (line 181).
  assert.equal(reopen(text), text);
});
for (const [text, expected] of [["a, b", ["a", "b"]], ["a,,b,", ["a", "b"]], ['"a,b",c', ['"a,b"', "c"]], ["${x[1,2]},c", ["${x[1,2]}", "c"]], ["f(a,b),c", ["f(a,b)", "c"]], ["", []], [undefined, []]])
  test(`list ${JSON.stringify(text)} is split`, () => assert.deepEqual(b.splitList(text), expected));
for (const text of ['${a} = "x" and ${b} = 1 or ${c} = 2', "not(${a} = 1)", "${a} = 1 + 2", 'contains(${a}, "x", "y")', "upper(${a}) = 1", "(${a} = 1 or ${b} = 1)"])
  test(`a condition the builder cannot show stays an expression: ${text}`, () => assert.equal(b.parseCondition(text), null));
test("a part without a field is left out instead of writing a broken condition", () => {
  assert.equal(b.conditionExpression({ join: "and", parts: [{ field: "", operator: "equals", value: "x" }, { field: "a", operator: "greater", value: "1" }] }), "${a} > 1");
});

for (const [raw, options, expected] of [
  ["Order.id", { paths: ["Order.id"] }, "${Order.id}"], ["Order.id", {}, '"Order.id"'], ["007", { type: "string" }, '"007"'], ["5", { type: "xs:string" }, '"5"'], ["5", { type: "integer" }, "5"],
  ["true", {}, "true"], ["true", { type: "string" }, '"true"'], [' say "hi" ', {}, '"say \\"hi\\""'], ['{"a":1}', {}, '{"a":1}'], ["{a", {}, '"{a"'], ["${a.b}", {}, "${a.b}"], ["concat('a','b')", {}, "concat('a','b')"], ["", {}, ""], [null, {}, ""],
]) test(`value slot ${JSON.stringify(raw)} with ${JSON.stringify(options)}`, () => assert.equal(b.slotExpression(raw, options), expected));

test("changing a rule to another kind leaves nothing of the old one behind", () => {
  const choose = b.chooseRule([{ condition: "a", value: "1" }], "2", { target: "x", groupBy: "g", constant: 1 });
  assert.deepEqual([choose.target, choose.constant, choose.groupBy, choose.otherwise, JSON.parse(choose.source)], ["x", undefined, undefined, "2", [{ condition: "a", source: "1" }]]);
  const only = b.ifRule("c", "v", choose);
  assert.deepEqual([only.whens, only.otherwise, only.source, only.operator], [undefined, undefined, "v", "if"]);
  const loop = b.loopRule("for-each", "${Read.lines}", { sortBy: " " }, only);
  assert.deepEqual([loop.condition, loop.select, loop.sortBy, loop.sortOrder], [undefined, "${Read.lines}", undefined, undefined]);
});
for (const [source, field, expected] of [["${Read.lines}", "${Read.lines.sku}", "sku"], ["${Read.lines}", "Read.linesTotal", "Read.linesTotal"], ["", "a.b", "a.b"], ["${Read.lines}", "", ""], ["${Read.lines}", "${Read.lines.a.b}", "a.b"]])
  test(`the key ${field || "(empty)"} is relative to ${source || "nothing"}`, () => assert.equal(b.relativeKey(source, field), expected));
test("function parts: optional and repeated parameters, defaults with commas in text, empty calls", () => {
  assert.deepEqual(b.functionParameters("concat(first, ...rest)").map(item => [item.name, item.optional, item.variadic]), [["first", false, false], ["rest", true, true]]);
  assert.deepEqual(b.functionParameters("now()"), []);
  assert.deepEqual(b.functionDefaults('join($value, ", ")'), ["", '", "']);
  const optional = b.functionParameters("f(a, b, c?)");
  assert.equal(b.functionCall("f", ["1", "", ""], optional), 'f(1, "")');
  assert.deepEqual(b.missingArguments(["1", " "], optional), ["b"]);
});
test("a preview writes to value and never to the real target", () => {
  const rule = b.previewRule({ kind: "rule", value: { $rule: "for-each", target: "Order.lines", mapChildren: [1], source: "x", sortBy: undefined } });
  assert.deepEqual([rule.target, rule.operator, rule.itemExpression, "mapChildren" in rule, "sortBy" in rule, "$rule" in rule], ["value", "for-each", "position()", false, false, false]);
  assert.equal(b.previewRule({ kind: "constant", value: 0 }).constant, 0);
});
for (const [rule, text] of [[0, "Value: 0"], [false, "Value: false"], ["", "Not mapped"], [{ constant: null }, "Fixed value: null"], [{ constant: "" }, 'Fixed value: ""'], [{ $rule: "choose", whens: [1, 2], otherwise: "" }, "Choose between 2 conditions"], [{}, "Not mapped"]])
  test(`mapping ${JSON.stringify(rule)} is described`, () => assert.equal(b.describeMapping(rule), text));

/* ------------------------------------------------------------------ Subtask input */

const fieldsOf = (example, fields) => input.guidedInputFields({ format: "json", example, fields });
const form = (example, texts, fields) => { const list = fieldsOf(example, fields); return input.readSubtaskInput({ method: "form", json: "", values: Object.fromEntries(list.flatMap((field, index) => texts[index] === undefined ? [] : [[field.key, texts[index]]])) }, list); };
test("the example of every field gives the example back", () => {
  const example = { id: "007", count: 3, ok: false, none: null, tags: ["a"], empty: {}, "a.b": 1, a: { b: 2, constructor: "x" }, "größe": 1.5 };
  const list = fieldsOf(example);
  const values = Object.fromEntries(list.map(field => [field.key, input.exampleFieldValue(field)]));
  assert.deepEqual(input.readSubtaskInput({ method: "form", json: "", values }, list), example);
});
test("a field named __proto__ is sent as data and pollutes nothing", () => {
  const result = form(JSON.parse('{"__proto__":{"admin":true}}'), ["true"]);
  assert.equal(JSON.stringify(result), '{"__proto__":{"admin":true}}');
  assert.equal({}.admin, undefined);
});
test("an untouched field is omitted, an emptied text field is sent as empty text", () => {
  assert.deepEqual(form({ a: "x", b: "y" }, [undefined, ""]), { b: "" });
});
test("text stays text although it looks like a number or true", () => assert.deepEqual(form({ a: "x", b: "y" }, ["12", "true"]), { a: "12", b: "true" }));
test("a single value and a list can be the whole input", () => {
  assert.equal(form(5, ["7"]), 7);
  assert.deepEqual(form(["a"], ['["b","c"]']), ["b", "c"]);
});
for (const text of ["abc", '"5"', "true", ""]) test(`${JSON.stringify(text)} in a number field is refused with its name`, () => assert.throws(() => form({ order: { qty: 1 } }, [text]), /order\.qty must/));
for (const [draft, message] of [[{ method: "json", json: "{" }, /JSON input must contain valid JSON/], [{ method: "xml", xml: "  " }, /Paste XML/], [{ method: "file" }, /Choose a JSON file/], [{ method: "xml-file" }, /Choose an XML file/], [{ method: "file", file: { name: "a.json", text: "x" } }, /a\.json must/], [{ method: "file", file: { name: "a.json", error: "Too large" } }, /Too large/]])
  test(`input ${JSON.stringify(draft)} explains the problem`, () => assert.throws(() => input.readSubtaskInput({ values: {}, json: "", ...draft }, []), message));
test("no input and blank JSON are an empty object", () => {
  assert.deepEqual(input.readSubtaskInput({ method: "empty", values: {}, json: "x" }, []), {});
  assert.deepEqual(input.readSubtaskInput({ method: "json", values: {}, json: " \n" }, []), {});
});
test("a report without fields starts with JSON, one with fields with the form", () => {
  assert.equal(input.newSubtaskInputDraft().method, "json");
  assert.equal(input.newSubtaskInputDraft({ format: "none" }).method, "json");
  assert.equal(input.newSubtaskInputDraft({ format: "json", example: { a: 1 } }).method, "form");
});
for (const [type, control] of [["integer", "number"], ["boolean", "boolean"], ["string[]", "json"], ["string|null", "json"], ["date", "text"], ["null", "json"], ["constructor", "text"]])
  test(`a ${type} field is edited as ${control}`, () => assert.equal(input.inputControl(type), control));
const bytes = (...parts) => Uint8Array.from(parts.flatMap(part => typeof part === "string" ? [...Buffer.from(part, "latin1")] : part)).buffer;
for (const [label, buffer, expected] of [
  ["ISO-8859-1", bytes('<?xml version="1.0" encoding="ISO-8859-1"?><a>\xe9</a>'), /<a>é<\/a>/],
  ["windows-1252 in single quotes", bytes("<?xml version='1.0' encoding='windows-1252'?><a>\x80</a>"), /<a>€<\/a>/],
  ["UTF-16 without a byte order mark", (() => { const text = Buffer.from("<a>é</a>", "utf16le"); return Uint8Array.from(text).buffer; })(), /^<a>é<\/a>$/],
  ["UTF-8 with a mark and a wrong declaration", bytes([0xef, 0xbb, 0xbf], '<?xml version="1.0" encoding="latin1"?>', [0xc3, 0xa9]), /é$/],
]) test(`an XML file in ${label} is decoded`, () => assert.match(input.decodeSubtaskXmlFile(buffer), expected));
test("an XML file with bytes that are not UTF-8 is refused instead of damaged", () => assert.throws(() => input.decodeSubtaskXmlFile(bytes("<a>\xe9</a>"))));
test("an empty XML file is empty text", () => assert.equal(input.decodeSubtaskXmlFile(new ArrayBuffer(0)), ""));

/* ------------------------------------------------------------------ AI Build understanding */

const understanding = (extra = {}) => ({ requirement: "", sources: [{ system: "kafka", details: {} }], destinations: [], trigger: { type: "event" }, rules: [], routes: [], retry: null, onError: [], errorDetails: {}, mappings: [], operations: [], assumptions: [], openQuestions: [], ...extra });
// The Value box (AIUnderstandingPanel.tsx:212) shows valueText(value) and stores parseRuleValue(text) on every key press.
const everyKey = /onChange=\{[^\n]*parseRuleValue\(rule\.op, event\.target\.value\)/.test(await readFile(new URL("../src/AIUnderstandingPanel.tsx", import.meta.url), "utf8"));
// Once the panel keeps the typed text and parses it when the field is left, the whole text is parsed at once.
const typed = (op, text) => (everyKey ? [...text] : [text]).reduce((shown, part) => ai.valueText(ai.parseRuleValue(op, shown + part)), "");
for (const [op, text] of [["=", "PAID"], [">", "1000"], ["=", "007"], ["<", "-5"]])
  test(`typing ${text} into a rule value gives ${text}`, () => assert.equal(typed(op, text), text));
// BUG: AIUnderstandingPanel.tsx:212 with aiUnderstanding.ts:78: the text is parsed and trimmed after each key, so a space, a
// comma and ".0" vanish while typing. "1.05" silently becomes 15.
for (const [op, text] of [["=", "New York"], ["in", "VOID, DRAFT"], [">", "1.05"], [">", "-0.5"]])
  test(`typing ${text} after ${op} into a rule value gives ${text}`, () => assert.equal(typed(op, text), text));
// BUG: aiUnderstanding.ts:82 turns a long number into a rounded one.
test("a long account number in a rule is not rounded", () => {
  assert.equal(ai.valueText(ai.parseRuleValue("=", "12345678901234567890")), "12345678901234567890");
});
// BUG: aiUnderstanding.ts:84 removes a quote at one end only, which belongs to the text.
test("a quote at one end of a rule value belongs to the value", () => assert.equal(ai.parseRuleValue("=", '19"'), '19"'));
for (const [op, text, expected] of [["=", "0", 0], ["=", "-1.50", -1.5], ["=", "1e5", "1e5"], ["=", "'5'", "5"], ["=", "", ""], ["in", "1, 2,,x", [1, 2, "x"]], ["in", "", []], ["not exists", "x", null]])
  test(`rule value ${op} ${JSON.stringify(text)}`, () => assert.deepEqual(ai.parseRuleValue(op, text), expected));
// BUG: aiUnderstanding.ts:54 has no contains. ai_language.py:669 writes such rules and the API accepts them, so the operator list shows "=" for one.
for (const op of ["contains", "not contains"]) test(`the operator list can show a rule with ${op}`, () => assert.ok(ai.RULE_OPERATORS.includes(op)));
// BUG: aiUnderstanding.ts:63 checks the form only; flow_intake.py:22 refuses these, so the finished flow has a schedule that cannot start.
for (const cron of ["61 * * * *", "0 25 * * *", "0 0 32 * *", "0 0 * 13 *", "0 0 * * 7", "*/0 * * * *", "0 17-9 * * *"])
  test(`the schedule ${cron} is refused, as by the runtime`, () => assert.equal(ai.cronIsValid(cron), false));
for (const cron of ["59 23 31 12 6", "0,30 8-18/2 * * 1-5", " 0  0 * * * ", "0/5 * * * *"]) test(`the schedule ${cron} is accepted`, () => assert.equal(ai.cronIsValid(cron), true));
test("a schedule edit answers its question only with a usable expression", () => {
  const open = understanding({ openQuestions: [{ id: "schedule", question: "When?", suggestions: [] }] });
  const after = cron => ai.editUnderstanding(open, { type: "set-trigger", trigger: { type: "schedule", cron } }).openQuestions.length;
  assert.deepEqual([after("nightly"), after("0 2 * * *")], [1, 0]);
});
test("an edit at an index that no longer exists changes nothing", () => {
  const source = understanding({ rules: [{ kind: "filter", field: "a", op: "=", value: 1 }] });
  assert.deepEqual(ai.editUnderstanding(source, { type: "remove-rule", index: 5 }).rules, source.rules);
  assert.deepEqual(ai.editUnderstanding(source, { type: "set-mapping", index: 0, mapping: { source: "a", target: "b", transform: null } }).mappings, []);
});
test("error actions and details can be set and cleared", () => {
  let next = ai.editUnderstanding(understanding(), { type: "toggle-error", action: "email" });
  next = ai.editUnderstanding(next, { type: "set-error-detail", key: "email", value: "ops" });
  assert.deepEqual(ai.understandingProblems(next), ["Enter a valid failure email address."]);
  next = ai.editUnderstanding(next, { type: "set-error-detail", key: "email", value: "" });
  assert.deepEqual([next.errorDetails.email, ai.understandingProblems(next)], [undefined, []]);
  assert.deepEqual(ai.editUnderstanding(next, { type: "toggle-error", action: "email" }).onError, []);
});
test("problems name the row to correct", () => {
  const problems = ai.understandingProblems(understanding({ sources: [], rules: [{ field: "ok" }, { field: "1x" }], mappings: [{ source: " ", target: "b" }] }));
  assert.deepEqual(problems.map(text => /Rule 2|Mapping 1|Add at least/.exec(text)?.[0]), ["Add at least", "Rule 2", "Mapping 1"]);
});
test("answers of blanks are left out and the rest trimmed", () => assert.deepEqual(ai.openAnswers([{ id: "a" }, { id: "b" }, { id: "c" }], { a: " x ", b: "  " }), { a: "x" }));
for (const [value, label] of [[undefined, ""], [0, "Low confidence"], [0.5, "Medium confidence"], [0.8, "High confidence"]]) test(`confidence ${value}`, () => assert.equal(ai.confidenceLabel(value), label));
test("a rule on false or 0 shows its value", () => assert.deepEqual([false, 0, null].map(value => ai.ruleLabel({ kind: "validate", field: "a", op: "=", value })), ["Reject unless a = false", "Reject unless a = 0", "Reject unless a = "]));

/* ------------------------------------------------------------------ MYPYUnit assertions */

for (const [check] of assertions.assertionChecks) test(`choosing the check ${check} shows that check and keeps where it looks`, () => {
  const row = assertions.withAssertionCheck({ on: "input", path: "/a", equals: null, attempt: 2 }, check);
  assert.equal(assertions.assertionCheck(row), check);
  assert.deepEqual([row.on, row.path, row.attempt], ["input", "/a", 2]);
  assert.equal(Object.keys(row).length, 4, "exactly one check");
});
test("a check on the value null or false is an Equals check", () => assert.deepEqual([{ equals: null }, { equals: false }].map(assertions.assertionCheck), ["equals", "equals"]));
test("switching what is observed gives a row the backend accepts", () => {
  const target = () => ({ task: "t", activity: "Start" });
  const result = assertions.withAssertionTarget({ on: "output", task: "t", activity: "A", attempt: 2, path: "/a", equals: 1 }, "result", target);
  assert.deepEqual(result, { on: "result", path: "/a", equals: 1 });
  assert.deepEqual(assertions.withAssertionTarget({ on: "log", level: "WARN", contains: "x" }, "output", target), { task: "t", activity: "Start", path: "", exists: true, on: "output" });
  assert.deepEqual(assertions.withAssertionTarget({ on: "input", task: "u", activity: "B", path: "/a", exists: true }, "output", target), { task: "u", activity: "B", path: "/a", exists: true, on: "output" });
});
for (const [text, value] of [["", undefined], [" ", undefined], ["0", 0], ["-1.5", -1.5], ["1e3", 1000], ["x", null], ["Infinity", null]]) test(`range bound ${JSON.stringify(text)}`, () => assert.equal(assertions.rangeBound(text), value));
for (const [row, ok] of [[{ range: { min: 1, max: 1 } }, true], [{ range: { min: 2, max: 1 } }, false], [{ range: {} }, false], [{ range: { max: 0 } }, true], [{ matches: "(" }, false], [{ matches: "" }, false], [{ matches: "a".repeat(513) }, false], [{ matches: "a".repeat(512) }, true], [{ on: "log", exists: true }, false], [{ on: "log", contains: "x" }, true], [{ on: "log", matches: "[" }, false]])
  test(`assertion ${JSON.stringify(row).slice(0, 60)} is ${ok ? "complete" : "reported"}`, () => assert.equal(!assertions.assertionProblem(row), ok));
// BUG: mypyUnitAssertions.ts:72 tests the pattern as JavaScript. The suite runs it with Python's re (mypyunit.py:159), where these are valid.
for (const matches of ["(?i)order rejected", "(?P<id>\\d+) failed", "(?s)a.b", "(?x) a b"])
  test(`the Python regular expression ${matches} is not reported as invalid`, () => assert.equal(assertions.assertionProblem({ matches }), ""));

/* ------------------------------------------------------------------ property values */

const values = new Map([["host", "h"], ["port", 80], ["url", "http://${properties.host}:${properties.port}"], ["limits", { max: [5, 6], "a b": 1 }], ["limits.x", "own"], ["loop", "${properties.loop}"], ["connections.db.host", "db1"], ["none", null], ["constructor", "c"]]);
for (const [text, expected] of [["${properties.port}", 80], ["p${properties.port}", "p80"], ["${properties.url}/x", "http://h:80/x"], ["${properties.limits.max[1]}", 5], ["${properties.limits.max[3]}", undefined], ["${properties.limits.x}", "own"], ["${properties.limits.a b}", 1],
  ["${connections.db.host}", "db1"], ["${connections.other}", "${connections.other}"], ["${Read.id}", "${Read.id}"], ["${properties.gone}", undefined], ["x${properties.gone}y", "xy"], ["x${properties.none}", "x"], ["${properties.constructor}", "c"], ["{${properties.limits}}", '{{"max":[5,6],"a b":1}}'], [5, 5]])
  test(`filled in: ${text}`, () => assert.deepEqual(props.fillProperties(text, values), expected));
test("properties that refer to themselves end", () => assert.equal(typeof props.fillProperties("${properties.loop}", values), "string"));
test("a password is never displayed, an empty one is called empty", () => {
  assert.equal(props.propertyDisplay({ value: "hunter2", data_type: "password" }), "••••••");
  assert.equal(props.propertyDisplay({ value: "x" }, true), "••••••");
  assert.deepEqual([props.propertyDisplay(undefined), props.propertyDisplay({ value: "", data_type: "password" }), props.propertyDisplay({ value: 0 }), props.propertyDisplay({ value: false }), props.propertyDisplay({ value: [1] })], ["empty", "empty", "0", "false", "[1]"]);
});
test("the longest declared key wins over a path in a shorter one", () => {
  const keys = new Set(["a", "a.b", "a.bc"]);
  assert.deepEqual(props.propertyReference("properties.a.b.c", keys), { key: "a.b", suffix: ".c", prefix: "properties." });
  assert.deepEqual(props.propertyReference("properties.a.bcd", keys), { key: "a", suffix: ".bcd", prefix: "properties." });
  assert.equal(props.propertyReference("connections.x", keys), undefined);
});

/* ------------------------------------------------------------------ packages */

for (const [value, expected] of [["Sales/Orders", "Sales/Orders"], ["Größe/注文", "Größe/注文"], ["", "Default"], [undefined, "Default"], ["a//b", "Default"], ["/a", "Default"], ["../x", "Default"], ["a b", "Default"], [Array(16).fill("a").join("/"), Array(16).fill("a").join("/")], [Array(17).fill("a").join("/"), "Default"]])
  test(`package path ${JSON.stringify(value)?.slice(0, 40)}`, () => assert.equal(packages.packagePath(value), expected));
test("every parent folder is listed once and Default can be left out", () => {
  assert.deepEqual(packages.packagePaths(["B/C"], [{ id: "1", package_path: "A/x/y" }, { id: "2", package_path: "A" }], false), ["A", "A/x", "A/x/y", "B", "B/C"]);
  assert.deepEqual(packages.packagePaths(), ["Default"]);
});
for (const [path, expected] of [["Sales", "Shop"], ["Sales/EU", "Shop/EU"], ["SalesEU", "SalesEU"], ["Old/Sales", "Old/Sales"]]) test(`renaming package Sales changes ${path} to ${expected}`, () => assert.equal(packages.renamedPackagePath(path, "Sales", "Shop"), expected));

/* ------------------------------------------------------------------ IDoc definition */

const orders = { idocType: "ORDERS05", schema: "o" }, invoice = { idocType: "INVOIC02", schema: "i" };
const connection = (id, config, type = "sap") => ({ id, name: id, type, config });
const listener = config => ({ id: "L", name: "L", type: "sap", config: { operation: "idoc_listener", ...config } }), parser = (config = {}) => ({ id: "P", type: "sap", config: { operation: "idoc_parser", ...config } });
test("a parser uses the definition of the listener's connection", () => {
  assert.deepEqual(idoc.inheritedIdocDefinition(parser(), [listener({ resourceId: "s" })], [connection("s", { selectedIdoc: orders })]), { idocType: "ORDERS05", definition: orders, from: "L" });
});
test("a parser with an IDoc type takes that type from the catalog, not the selected one", () => {
  assert.equal(idoc.inheritedIdocDefinition(parser({ idocType: "INVOIC02" }), [listener({ resourceId: "s" })], [connection("s", { selectedIdoc: orders, idocCatalog: [null, invoice] })]).definition, invoice);
});
test("a parser finds its type in any SAP connection, but not in another kind", () => {
  assert.equal(idoc.inheritedIdocDefinition(parser({ idocType: "INVOIC02" }), [], [connection("a", { selectedIdoc: orders }), connection("b", { selectedIdoc: invoice })]).from, "b");
  assert.deepEqual(idoc.inheritedIdocDefinition(parser({ idocType: "INVOIC02" }), [], [connection("b", { selectedIdoc: invoice }, "http")]), { idocType: "INVOIC02", definition: undefined, from: "" });
});
test("a parser without any hint has no definition", () => assert.equal(idoc.inheritedIdocDefinition(parser(), [listener({}), listener({ resourceId: "gone" })], [connection("s", {})]), undefined));
for (const [engine, own] of [["SAP JIDOC", true], [" sap jidoc 3", true], ["built-in", false], [undefined, false]]) test(`parser engine ${engine}`, () => assert.equal(idoc.usesJidocLibrary({ parserEngine: engine }), own));

/* ------------------------------------------------------------------ security activities */

const issues = (operation, config) => security.securityActivityIssues(operation, config).map(issue => issue.message).join(" ");
for (const [operation, config, message] of [
  ["jwt_sign", { jwtAlgorithm: "HS256" }, /HMAC secret is not/], ["jwt_sign", {}, /Private key/], ["jwt_sign", { jwtAlgorithm: "none" }, /none is not permitted/],
  ["jwt_verify", { allowedAlgorithms: "RS256, HS256", publicKey: "k" }, /mix HMAC/], ["jwt_verify", { allowedAlgorithms: " , " }, /not configured/], ["jwt_verify", { allowedAlgorithms: "RS256 None", publicKey: "k" }, /include none/], ["jwt_verify", { allowedAlgorithms: "RS256", keySource: "jwks" }, /JWKS URL/],
  ["encrypt_payload", { encryptionSecret: "abc" }, /inline secret/], ["encrypt_payload", { encryptionMode: "RSA-OAEP-256" }, /Recipient public key/], ["decrypt_payload", {}, /No decryption key/], ["sign_payload", { signatureAlgorithm: "RSA-SHA256" }, /Private key/],
  ["verify_signature", { inputMappings: { signingSecret: "${x}" } }, /mapped in Input/], ["webhook_verify", { signingSecret: "${properties.s}", toleranceSeconds: 0 }, /replay window/], ["webhook_sign", { signingSecret: "${properties.s}", webhookProfile: "hmac", signedContent: "timestamp.body" }, /Timestamp header/],
  ["data_mask", { maskMode: "hash", maskPaths: "a" }, /Hash salt/], ["data_mask", {}, /no paths or detectors/],
]) test(`${operation} with ${JSON.stringify(config)} is explained`, () => assert.match(issues(operation, config), message));
for (const [operation, config] of [["jwt_sign", { privateKey: "${properties.k}" }], ["jwt_verify", { allowedAlgorithms: "HS256 HS512", jwtSecret: "${properties.k}" }], ["jwt_verify", { allowedAlgorithms: "ES256", inputMappings: { publicKey: "${x}" } }], ["decrypt_payload", { privateKey: "${properties.k}" }], ["data_mask", { inputMappings: { maskPaths: "${x}" } }], ["hash_payload", {}], ["log", undefined]])
  test(`${operation} with ${JSON.stringify(config)} is complete`, () => assert.equal(issues(operation, config), ""));
test("an issue never repeats the secret itself", () => assert.doesNotMatch(JSON.stringify(security.securityActivityIssues("jwt_sign", { jwtAlgorithm: "HS256", jwtSecret: "hunter2" })), /hunter2/));
test("defaults are a copy, so one activity cannot change the next", () => {
  security.securityActivityDefaults("data_mask").keepLast = 0;
  assert.equal(security.securityActivityDefaults("data_mask").keepLast, 4);
});

/* ------------------------------------------------------------------ resilience */

for (const [type, operation, retry, circuit] of [["http", "write_precondition", false, false], ["http", "get", true, false], ["jdbc", "", true, true], ["amqp", "receive", false, false], ["amqp", "dead_letter", true, false], ["ems", "reply", true, false], ["sap", "read_table", true, true], ["sap", "idoc_listener", false, false], ["basic", "s3_put", true, true], ["basic", "as2_mdn_deliver", true, false], ["kafka", "consume", false, false], ["", "", false, false]])
  test(`${type || "nothing"} ${operation}: retry ${retry}, circuit ${circuit}`, () => assert.deepEqual([resilience.supportsOutboundRetry(type, operation), resilience.supportsActivityCircuit(type, operation)], [retry, circuit]));

/* ------------------------------------------------------------------ XSD structure selection */

const schema = (body, attributes = 'xmlns:o="urn:o" targetNamespace="urn:o"') => `<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" ${attributes}>${body}</xs:schema>`;
const A = '<xs:element name="A" type="xs:string"/>', B = '<xs:element name="B" type="xs:string"/>', T = '<xs:complexType name="T"/>';
test("structures list global elements and complex types with their namespace", () => {
  assert.deepEqual(xsd.xsdStructures(schema(A + T + '<xs:simpleType name="S"/>')).map(item => item.id), ["element|{urn:o}A", "type|{urn:o}T"]);
  for (const text of ["", "{}", "<a/>", undefined]) assert.deepEqual(xsd.xsdStructures(text), []);
});
test("choosing an element puts it first, after the imports, and is remembered", () => {
  const next = xsd.selectXsdStructure(schema('<xs:import namespace="urn:x"/>' + A + B), "element|{urn:o}B");
  assert.ok(next.indexOf("xs:import") < next.indexOf('name="B"') && next.indexOf('name="B"') < next.indexOf('name="A"'));
  assert.equal(xsd.xsdSelection(next), "element|{urn:o}B");
});
test("choosing a type adds one entry element, and choosing again does not add another", () => {
  let text = schema(A + T + '<xs:element name="T" type="xs:string"/>');
  for (let round = 0; round < 3; round++) text = xsd.selectXsdStructure(text, "type|{urn:o}T");
  assert.equal(text.match(/minaSelection:generated=/g).length, 1);
  assert.match(text, /name="TRoot"[^>]*type="o:T"|type="o:T"[^>]*name="TRoot"/);
  assert.deepEqual(xsd.xsdStructures(text).map(item => item.name).sort(), ["A", "T", "T"]);
  // Not A: it is already the first one, and xmldom (unlike a browser) loops when a node is inserted before itself.
  assert.doesNotMatch(xsd.selectXsdStructure(text, "element|{urn:o}T"), /generated=/);
});
test("a structure that is gone is an error when chosen, and visible when it was saved", () => {
  assert.throws(() => xsd.selectXsdStructure(schema(A), "element|{urn:o}Gone"), /no longer available/);
  const saved = xsd.selectXsdStructure(schema(A + B), "element|{urn:o}B");
  assert.match(xsd.selectedSchemaText(schema(A), saved), /element="#unavailable"/);
  assert.match(xsd.selectedSchemaText(schema(A + B + T), saved), /name="T"/);
});
test("a schema without a saved choice stays exactly as it is", () => {
  const source = schema(A + B);
  assert.equal(xsd.selectedSchemaText(source, undefined), source);
  assert.equal(xsd.selectedSchemaText(source, source), source);
});
test("a type in a schema whose default namespace is XML Schema gets a prefix that resolves", () => {
  const text = '<schema xmlns="http://www.w3.org/2001/XMLSchema"><complexType name="T"><sequence><element name="x" type="string"/><element ref="E"/></sequence></complexType><element name="E" type="T"/></schema>';
  const next = xsd.selectXsdStructure(text, "type|{}T");
  assert.match(next, /type="minaXsd:string"/);
  assert.match(next, /name="TRoot"|name="T"/);
  assert.equal(xsd.xsdSelection(next), "type|{}T");
});
test("only a real document contract counts as one", () => {
  assert.equal(xsd.inferredDocumentContract('{"x-mina-document-contract":true}'), true);
  for (const text of ['{"x-mina-document-contract":"true"}', '{"x-mina-document-contract"', "document-contract", 5, null]) assert.equal(xsd.inferredDocumentContract(text), false);
});
