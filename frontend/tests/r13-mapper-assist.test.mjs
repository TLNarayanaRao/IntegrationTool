import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const load = async (path) => {
  const source = await readFile(new URL(path, import.meta.url), "utf8");
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
};
const b = await load("../src/mappingAssistBuilders.ts");
// The backend test test_r13_mapper_assist.py runs these exact rules in Map & Test, Input
// mappings, the Studio runtime/debugger and the exported Python engine.
const fixture = JSON.parse(await readFile(new URL("./r13-mapper-assist-cases.json", import.meta.url), "utf8"));
const plain = value => JSON.parse(JSON.stringify(value));
const catalog = await readFile(new URL("../src/mapper-functions.ts", import.meta.url), "utf8");
const assist = await readFile(new URL("../src/MappingAssist.tsx", import.meta.url), "utf8");
const slot = await readFile(new URL("../src/MappingAssistSlot.tsx", import.meta.url), "utf8");
const editor = await readFile(new URL("../src/ActivityEditor.tsx", import.meta.url), "utf8");
const css = await readFile(new URL("../src/mapping-assist.css", import.meta.url), "utf8");

function build(spec) {
  if (spec.kind === "if") return b.ifRule(b.conditionExpression(spec.condition), b.slotExpression(spec.value));
  if (spec.kind === "choose") return b.chooseRule(spec.branches.map(branch => ({ condition: b.conditionExpression(branch.condition), value: b.slotExpression(branch.value) })),
    b.slotExpression(spec.otherwise) || undefined);
  if (spec.kind === "function") return { source: b.functionCall(spec.name, spec.args.map(arg => b.slotExpression(arg)), b.functionParameters(spec.signature)) };
  const source = b.fieldExpression(spec.source);
  return b.loopRule(spec.loop, source, { groupBy: b.relativeKey(source, spec.groupBy || ""), sortBy: b.relativeKey(source, spec.sortBy || ""), sortOrder: spec.sortOrder });
}

test("guided builders produce exactly the rules the engines are verified with", () => {
  assert.ok(fixture.cases.length >= 25);
  for (const item of fixture.cases) assert.deepEqual(plain(build(item.build)), item.rule, item.target);
});

test("each guided operator writes engine condition syntax", () => {
  const field = "input.order.status";
  const expression = (operator, value = "") => b.conditionExpression({ parts: [{ field, operator, value }], join: "and" });
  assert.equal(expression("equals", "GOLD"), '${input.order.status} = "GOLD"');
  assert.equal(expression("notEquals", "42"), "${input.order.status} != 42");
  assert.equal(expression("greater", "1.5"), "${input.order.status} > 1.5");
  assert.equal(expression("lessOrEqual", "${input.limit}"), "${input.order.status} <= ${input.limit}");
  assert.equal(expression("empty"), "empty(${input.order.status})");
  assert.equal(expression("notEmpty"), "exists(${input.order.status})");
  assert.equal(expression("contains", "a\"b"), 'contains(${input.order.status}, "a\\"b")');
  assert.equal(expression("contains", "12"), 'contains(${input.order.status}, "12")', "text functions always compare text");
  assert.equal(expression("oneOf", "A"), '${input.order.status} = "A"');
  assert.equal(expression("oneOf", 'A, "B, C", 3'), '(${input.order.status} = "A" or ${input.order.status} = "B, C" or ${input.order.status} = 3)');
  assert.equal(expression("equals", ""), '${input.order.status} = ""');
  assert.equal(b.conditionExpression({ parts: [{ field: "", operator: "equals", value: "x" }], join: "and" }), "", "incomplete rows produce nothing");
  for (const name of ["contains", "startsWith", "endsWith", "matches", "empty", "exists"]) assert.match(catalog, new RegExp(`fn\\("[^"]+", "${name}"`), name);
});

test("conditions written by the builder reopen in the guided builder", () => {
  for (const item of fixture.cases.filter(item => item.build.kind === "choose")) {
    for (const branch of item.build.branches) {
      const text = b.conditionExpression(branch.condition);
      const reopened = b.parseCondition(text);
      assert.ok(reopened, text);
      assert.equal(b.conditionExpression(reopened), text, text);
    }
  }
  assert.equal(b.parseCondition("xpath('/a') = 1 and position() > 2"), null, "custom expressions stay in expression mode");
  assert.equal(b.parseCondition("${a} = 1 and"), null);
  assert.deepEqual(b.parseCondition(""), { parts: [{ field: "", operator: "equals", value: "" }], join: "and" });
  assert.deepEqual(b.parseCondition("${a.b} = 'x y' or ${c} >= 2").parts, [
    { field: "a.b", operator: "equals", value: "x y" }, { field: "c", operator: "greaterOrEqual", value: "2" }]);
  assert.equal(b.parseCondition('${a} = "x and y"').parts[0].value, "x and y", "keywords inside literals do not split");
});

test("value slots quote text but keep references, numbers and functions", () => {
  const paths = ["Start.customer.id"];
  assert.equal(b.slotExpression("Gold"), '"Gold"');
  assert.equal(b.slotExpression(" two words "), '"two words"');
  assert.equal(b.slotExpression("12"), "12");
  assert.equal(b.slotExpression("12", { type: "string" }), '"12"', "text targets reject bare numbers");
  assert.equal(b.slotExpression("true", { type: "xs:string" }), '"true"');
  assert.equal(b.slotExpression("true", { type: "boolean" }), "true");
  assert.equal(b.slotExpression("Start.customer.id", { paths }), "${Start.customer.id}");
  assert.equal(b.slotExpression("${x}"), "${x}");
  assert.equal(b.slotExpression("'kept'"), "'kept'");
  assert.equal(b.slotExpression("upperCase(${x})"), "upperCase(${x})");
  assert.equal(b.slotExpression("custom:clean(${x})"), "custom:clean(${x})");
  assert.equal(b.slotExpression("current()"), "current()");
  // Loop focus paths, as the loop rows write them, stay paths (not text).
  assert.equal(b.slotExpression("current()/sku"), "current()/sku");
  assert.equal(b.slotExpression("./qty", { type: "string" }), "./qty");
  assert.equal(b.slotExpression("../order/id"), "../order/id");
  assert.equal(b.slotExpression("a/b"), '"a/b"');
  assert.deepEqual(b.parseCondition("./qty > 1"), { parts: [{ field: "./qty", operator: "greater", value: "1" }], join: "and" });
  assert.deepEqual(b.parseCondition('contains(current()/sku, "A")').parts[0], { field: "current()/sku", operator: "contains", value: "A" });
  assert.equal(b.slotExpression('{"a":1}'), '{"a":1}');
  assert.equal(b.slotExpression("{not json"), '"{not json"');
  assert.equal(b.slotExpression(""), "");
  assert.equal(b.fieldExpression("input.order.lines"), "${input.order.lines}");
  assert.equal(b.fieldExpression("position()"), "position()");
});

test("function slots follow the catalog signature and template", () => {
  assert.deepEqual(b.functionParameters("substring(value, start, length?)"), [
    { name: "value", optional: false, variadic: false }, { name: "start", optional: false, variadic: false }, { name: "length", optional: true, variadic: false }]);
  assert.deepEqual(b.functionParameters("concat(value, …values)")[1], { name: "values", optional: true, variadic: true });
  assert.deepEqual(b.functionParameters("currentDate()"), []);
  assert.deepEqual(b.functionDefaults('formatDate($value, "yyyy-MM-dd")'), ["", '"yyyy-MM-dd"']);
  assert.deepEqual(b.functionDefaults('lookup($value, ${input.table}, "Unknown")'), ["", "${input.table}", '"Unknown"']);
  const parameters = b.functionParameters("substring(value, start, length?)");
  assert.equal(b.functionCall("substring", ["${x}", "1", ""], parameters), "substring(${x}, 1)");
  assert.equal(b.functionCall("currentDate", [], []), "currentDate()");
  assert.deepEqual(b.missingArguments(["${x}", ""], parameters), ["start"]);
  assert.deepEqual(b.missingArguments(["${x}", "1"], parameters), []);
});

test("loops keep grouping and sort keys relative to the repeating source", () => {
  assert.equal(b.relativeKey("${input.lines}", "${input.lines.cat}"), "cat");
  assert.equal(b.relativeKey("${input.lines}", "input.lines.a.b"), "a.b");
  assert.equal(b.relativeKey("${input.lines}", "${input.other}"), "input.other");
  assert.equal(b.relativeKey("${input.lines}", ""), "");
  const loop = plain(b.loopRule("for-each", "${input.lines}", { sortBy: "" }, { target: "x", condition: "1 = 1", whens: [{}], constant: 1 }));
  assert.deepEqual(loop, { target: "x", $rule: "for-each", operator: "for-each", source: "${input.lines}", select: "${input.lines}" }, "stale statement fields are cleared");
  const iff = plain(b.ifRule("${a} = 1", '"x"', { target: "t", sortBy: "id", operator: "for-each" }));
  assert.equal(iff.operator, "if");
  assert.equal(iff.select, undefined);
});

test("plain-language summaries and previews", () => {
  assert.equal(b.describeMapping(undefined), "Not mapped");
  assert.equal(b.describeMapping("${a}"), "Value: ${a}");
  assert.equal(b.describeMapping({ constant: 5 }), "Fixed value: 5");
  assert.match(b.describeMapping({ $rule: "if", condition: "${a} = 1", source: "${b}" }), /^Only if \$\{a\} = 1/);
  assert.match(b.describeMapping({ operator: "choose", whens: [{}, {}], otherwise: '"x"' }), /2 conditions and an Otherwise/);
  assert.match(b.describeMapping({ operator: "for-each-group", source: "${l}", groupBy: "cat" }), /Group \$\{l\} by cat/);
  assert.deepEqual(b.previewRule({ kind: "constant", value: 3 }, "int"), { target: "value", targetType: "int", functions: [], enabled: true, constant: 3 });
  const preview = b.previewRule({ kind: "rule", value: b.ifRule("${a} = 1", '"x"') });
  assert.equal(preview.operator, "if");
  assert.ok(!("$rule" in preview) && !("whens" in preview));
  // Loop previews have no child mappings, so they list each group key / item position.
  assert.equal(b.previewRule({ kind: "rule", value: b.loopRule("for-each-group", "${l}", { groupBy: "./cat" }) }, "object[]").itemExpression, "current-grouping-key()");
  assert.equal(b.previewRule({ kind: "rule", value: b.loopRule("for-each", "${l}") }, "object[]").itemExpression, "position()");
  // Editing an existing rule must still preview into "value", the key the assistant reads back.
  const existing = b.previewRule({ kind: "rule", value: b.loopRule("for-each", "${l}", {}, { target: "regions", targetType: "object[]" }) }, "object[]");
  assert.equal(existing.target, "value");
  assert.equal(existing.targetType, "object[]");
});

test("the assistant is lazy, reachable from every target row and keeps the right-click menu", () => {
  assert.match(slot, /lazy\(\(\) => import\("\.\/MappingAssist"\)\)/);
  assert.doesNotMatch(editor, /from "\.\/MappingAssist"/, "the activity editor must not import the assistant body statically");
  assert.equal((editor.match(/<MappingAssistTrigger /g) || []).length, 2, "DataCompose and activity input rows");
  assert.equal((editor.match(/<MappingAssistPanel /g) || []).length, 2);
  assert.match(editor, /Mapping assistant \(guided\)…/);
  assert.match(editor, /For Each…/, "the context menu stays");
  assert.equal((editor.match(/<MappingHistoryButtons /g) || []).length, 2);
  for (const label of ["Map a field", "Fixed value", "Only if…", "If / else", "Repeat for each…", "Group…", "Use a function…"]) assert.match(assist, new RegExp(label.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")));
  assert.match(assist, /role="tablist"/);
  assert.match(assist, /aria-label="Close mapping assistant"/);
  assert.match(assist, /Escape/);
  assert.match(assist, /onDrop/, "slots accept dragged source fields");
  assert.match(slot, /aria-expanded=\{open\}/);
});

test("assistant styles use theme variables, show focus and fit narrow panels", () => {
  assert.match(css, /var\(--accent/);
  assert.match(css, /var\(--panel/);
  assert.match(css, /:focus-visible/);
  assert.match(css, /max-height:min\(52vh,460px\)/, "long builders scroll inside the panel");
  assert.match(css, /@media \(max-width:760px\)/);
  assert.match(css, /\.input-mapper-dialog>:is\(header,\.input-mapper-content,footer\)\{grid-column:1\/-1\}/, "expanded editor keeps one column");
});
