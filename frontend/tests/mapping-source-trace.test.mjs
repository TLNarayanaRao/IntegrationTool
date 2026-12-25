import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const compile = name => ts.transpileModule(readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8"),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const url = code => `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`;
const names = url(compile("studioObjectName.ts"));
const trace = await import(url(compile("mappingSourceTrace.ts").replace(/["']\.\/studioObjectName["']/, JSON.stringify(names))));

const order = [{ key: "Order" }, { key: "Order.order_id" }, { key: "Order.lines" }, { key: "Order.lines.sku" }];
const start = { activity: { id: "a1", name: "Main Start", type: "start" }, distance: 1, fields: order, certain: true, passes: ["Order"] };
const lookup = { activity: { id: "Lookup", name: "Lookup", type: "jdbc" }, distance: 1, fields: [{ key: "code" }], certain: false };

test("references are found inside functions, conditions' values and nested payloads", () => {
  assert.deepEqual(trace.mappingReferences("concat(${last.a}, ${Lookup.b})"), ["${last.a}", "${Lookup.b}"]);
  assert.deepEqual(trace.mappingReferences({ operator: "choose", source: "x", whens: [{ condition: "${last.skip} = 1", source: "${last.a}" }], otherwise: "${last.b}" }), ["${last.a}", "${last.b}"]);
  assert.deepEqual(trace.mappingReferences({ "Order.id": "${A.id}" }), ["${A.id}"]);
});

test("last and activities references resolve to the row shown in the Data panel", () => {
  assert.deepEqual(trace.traceExpression("${last.Order.order_id}", [start]), ["${Main-Start.Order.order_id}"]);
  assert.deepEqual(trace.traceExpression("${activities.a1.output.Order}", [start]), ["${Main-Start.Order}"]);
  assert.deepEqual(trace.traceExpression("${last.code}", [start, lookup]), ["${Lookup.code}"]);
  assert.deepEqual(trace.traceExpression("${input.Order}", [start]), ["${input.Order}"]);
});

test("captions name the source of indirect references only", () => {
  assert.equal(trace.mappingOrigin("${last.Order.order_id}", [start]), "Main-Start › Order.order_id");
  assert.equal(trace.mappingOrigin("${input.Order}", [], "Main › Transformation"), "Main › Transformation › Order");
  assert.equal(trace.mappingOrigin("${Main-Start.Order}", [start]), "");
});

test("a whole copy gives each child its own source and flags fields the source lacks", () => {
  assert.deepEqual(trace.inheritedMapping("Order", "${input.Order}", "Order.order_id", [start], order), { expression: "${input.Order.order_id}", missing: false });
  assert.deepEqual(trace.inheritedMapping("Order", "${last.Order}", "Order.lines.sku", [start]), { expression: "${last.Order.lines.sku}", missing: false });
  assert.equal(trace.inheritedMapping("Order", "${input.Order}", "Order.other", [start], order).missing, true);
  assert.equal(trace.inheritedMapping("Order", "${input.Order}", "Order.other", [start], []).missing, false);
  assert.equal(trace.inheritedMapping("Order", "coalesce(${a}, ${b})", "Order.x", []), undefined);
});

test("exact names are used only where the source is certain", () => {
  const rules = [{ target: "x", source: "trim(${last.Order.order_id})" }, { target: "y", source: "${input.Order.lines}" }, { target: "z", source: "${input.transactionId}" }];
  assert.deepEqual(trace.preciseMappings(rules, [start]).map(rule => rule.source),
    ["trim(${Main-Start.Order.order_id})", "${Main-Start.Order.lines}", "${input.transactionId}"]);
  assert.equal(trace.impreciseMappingCount(rules, [start]), 2);
  const unsure = [{ ...start, certain: false, passes: [] }, lookup];
  assert.equal(trace.preciseMappings(rules, unsure), rules);
  const own = { x: "${input.Order}" };
  assert.equal(trace.preciseMappings(own, []), own);
});

test("transitions decide whether last is certain, and Start lists what it passes on", () => {
  const node = { id: "n" }, source = { id: "s", type: "start", config: { inputMappings: { Order: "${input.Order}", total: "${input.amount}" } } };
  const edge = { source: "s", target: "n", type: "success" };
  assert.deepEqual(trace.sourceCertainty(node, source, { transitions: [edge] }), { certain: true, passes: ["Order"] });
  assert.equal(trace.sourceCertainty(node, source, { transitions: [edge, { source: "o", target: "n" }] }).certain, false);
  assert.equal(trace.sourceCertainty(node, source, { transitions: [{ ...edge, type: "error" }] }).certain, false);
  assert.equal(trace.sourceCertainty(node, source, { transitions: [edge], groups: [{ id: "g", member_activity_ids: ["n"] }] }).certain, false);
  assert.equal(trace.taskInputCallers({ id: "t", name: "T" }, [{ name: "Main", activities: [{ name: "Call", type: "call_task", config: { taskId: "t" } }] }]), "Main › Call");
});

test("a connected mapping links one field with every source it reads, from either side", () => {
  const mappings = { due: ["${last.Order.order_id}", "${Main-Start.Order.lines[0].sku}"], id: ["${Main-Start.Order.order_id}"] };
  const inherited = { "Copy.order_id": "${Main-Start.Order.order_id}" };
  assert.deepEqual(trace.connectedMappings({ target: "due" }, mappings, inherited, [start]),
    [{ target: "due", source: "${Main-Start.Order.order_id}" }, { target: "due", source: "${Main-Start.Order.lines[0].sku}" }]);
  assert.deepEqual(trace.connectedMappings({ expression: "${Main-Start.Order.order_id}" }, mappings, inherited, [start]).map(link => link.target), ["due", "id", "Copy.order_id"]);
  assert.deepEqual(trace.connectedMappings({ expression: "${Main-Start.Order.lines.sku}" }, mappings, {}, [start]).map(link => link.target), ["due"]);
  assert.deepEqual(trace.connectedMappings({ target: "" }, mappings, inherited, [start]), []);
});

test("the mapping right-click menu starts with Connected Mapping", () => {
  const editor = readFileSync(new URL("../src/ActivityEditor.tsx", import.meta.url), "utf8");
  const menu = editor.slice(editor.indexOf("function MappingContextMenu"));
  assert.ok(menu.indexOf("<ConnectedMappingItem") > 0 && menu.indexOf("<ConnectedMappingItem") < menu.indexOf("Mapping assistant (guided)"));
});

test('a Start that passes its whole payload on supplies the task input fields', () => {
  const edge = { source: 's', target: 'n' }, node = { id: 'n' };
  const certainty = inputMappings => trace.sourceCertainty(node, { id: 's', type: 'start', config: { inputMappings } }, { transitions: [edge] });
  assert.equal(certainty({ payload: '${input}' }).passes, null);
  assert.deepEqual(certainty({ payload: '${input.body}' }).passes, []);
  assert.deepEqual(certainty({ payload: '${input}', id: '1' }).passes, []);

  const begin = { activity: { id: 's', name: 'Start', type: 'start' }, distance: 1, passes: null, inputFields: [], fields: [{ key: 'orders' }, { key: 'orders.orderId' }] };
  assert.deepEqual(trace.traceExpression('${input.orders.orderId}', [begin]), ['${Start.orders.orderId}']);
  assert.deepEqual(trace.traceExpression('${input.other}', [begin]), ['${input.other}'], 'unknown field');
  assert.deepEqual(trace.traceExpression('${input}', [begin]), ['${input}']);
  assert.deepEqual(trace.traceExpression('${input.orders}', [{ ...begin, inputFields: begin.fields }]), ['${input.orders}'], 'declared input keeps its own place');
  assert.deepEqual(trace.traceExpression('${input.orders}', [{ ...begin, passes: [] }]), ['${input.orders}'], 'Start changes the value');
  assert.deepEqual(trace.connectedMappings({ expression: '${Start.orders.orderId}' }, { id: ['${input.orders.orderId}'] }, {}, [begin]),
    [{ target: 'id', source: '${Start.orders.orderId}' }]);
});

test('fields written from the loop item are traced to the loop source', () => {
  const scope = '${input.orders}', refs = value => trace.mappingReferences(value, scope);
  assert.deepEqual(refs('titleCase(current()/customer/name)'), ['${input.orders.customer.name}']);
  assert.deepEqual(refs('concat(./id, "-", ./@type)'), ['${input.orders.id}', '${input.orders.@type}']);
  assert.deepEqual(refs('sum(current-group()/total)'), ['${input.orders.total}']);
  assert.deepEqual(refs('concat("./quoted", \'current()/x\')'), []);
  assert.deepEqual(refs('../id'), [], 'the parent item belongs to another loop');
  assert.deepEqual(refs('1.5 div 2'), []);
  assert.deepEqual(refs({ operator: 'if', condition: './total > 5', source: './note' }), ['${input.orders.note}'], 'conditions are not sources');
  assert.deepEqual(trace.mappingReferences('current()/id'), [], 'outside a loop');
  assert.deepEqual(trace.mappingReferences('./id', './lines'), [], 'unknown loop source');
  assert.equal(trace.mappingOrigin('lowerCase(current()/email)', [], 'Main › Call', scope), 'Main › Call › orders.email');
});

test('functions applied by a mapping are named in order', () => {
  assert.equal(trace.mappingSteps({ functions: ['trim', { name: 'formatDate', args: ['yyyy-MM-dd'] }] }), 'trim, then formatDate("yyyy-MM-dd")');
  assert.equal(trace.mappingSteps({ functions: [{ name: 'requireLookup', args: [{ A: 'B' }] }] }), 'requireLookup(…)');
  assert.equal(trace.mappingSteps({ functions: [] }), '');
  assert.equal(trace.mappingSteps(undefined), '');
});
