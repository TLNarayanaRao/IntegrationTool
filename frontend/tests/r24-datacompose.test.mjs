import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { mappingRuleSummary } from "../src/mappingRuleSummary.ts";

const source = name => readFile(new URL(`../src/${name}`, import.meta.url), "utf8");

test("Map & Test shows conditions, grouping and sorting in words", () => {
  const choose = { target: "tier", operator: "choose", whens: [{ condition: "./total >= 10", source: '"Gold"' }], otherwise: '"Basic"',
    source: '[{"condition":"./total >= 10","source":"\\"Gold\\""}]' };
  assert.deepEqual(mappingRuleSummary(choose), { source: 'when ./total >= 10 → "Gold"\notherwise → "Basic"', detail: "choose" });
  assert.equal(mappingRuleSummary({ ...choose, whens: undefined }).source, 'when ./total >= 10 → "Gold"\notherwise → "Basic"');
  assert.equal(mappingRuleSummary({ operator: "if", condition: "exists(./a)", source: "./a" }).source, "if exists(./a) → ./a");
  assert.equal(mappingRuleSummary({ operator: "when-otherwise", condition: "./a = 1", source: "./a", otherwise: "0" }).source, "if ./a = 1 → ./a\notherwise → 0");
  assert.deepEqual(mappingRuleSummary({ operator: "for-each-group", source: "${input.orders}", groupBy: "region", sortBy: "region", sortOrder: "descending" }),
    { source: "${input.orders}", detail: "for-each-group · grouped by region · sorted by region, descending" });
  assert.deepEqual(mappingRuleSummary({ source: "${a}", functions: ["trim", { name: "upperCase" }] }), { source: "${a}", detail: "trim → upperCase" });
  assert.deepEqual(mappingRuleSummary({ constant: 0 }), { source: "0", detail: "Direct mapping" });
});

test("unusual or half-finished rules never break the list", () => {
  for (const rule of [{}, { operator: "choose", source: "not json" }, { operator: "choose", source: "{}" }, { operator: "choose", whens: [null] },
    { operator: "if" }, { source: { a: 1 }, functions: "x" }, { source: null, functions: [null] }])
    assert.equal(typeof mappingRuleSummary(rule).source, "string");
});

test("a sample holds every field the rules read, with matching types", async t => {
  const { createServer } = await import("vite");
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: "custom", logLevel: "silent" });
  t.after(() => server.close());
  const { mappingSampleInput } = await server.ssrLoadModule("/src/mappingSampleInput.ts");
  const rules = [{ target: "id", source: "${input.batchId}" },
    { target: "rows", operator: "for-each-group", source: "${input.orders}", groupBy: "region", sortBy: "total" },
    { target: "rows.day", source: 'formatDate(./orderDate, "yyyy")' },
    { target: "rows.big", operator: "if", condition: "./total >= 10", source: '"yes"' },
    { target: "rows.lines", operator: "for-each", source: "./lines" },
    { target: "rows.lines.qty", source: "./qty", targetType: "integer" },
    { target: "rows.lines.customer", source: "../customer/name" },
    { target: "ignored", source: "${input.off}", enabled: false }];
  assert.deepEqual(mappingSampleInput({}, rules), { batchId: "batchId-1", orders: [1, 2].map(n => ({ region: `region-${n}`, total: n, lines: [{ qty: 1 }, { qty: 2 }],
    customer: { name: `name-${n}` }, orderDate: `2026-01-0${n}` })) });
  assert.deepEqual(mappingSampleInput({}, [{ target: "a", source: "${input.amount}", functions: ["round"] }, { target: "r", operator: "for-each", source: "${input.rows}" },
    { target: "r.d", source: 'formatDate(current()/day, "dd MMM yyyy")' }]), { rows: [{ day: "2026-01-01" }, { day: "2026-01-02" }], amount: 1 });
  // Field types of the activity before win over guesses.
  const sources = [{ activity: { name: "Parse Order" }, reference: "Parse-Order", fields: [{ key: "items", type: "object[]" }, { key: "items.sku", type: "string" }, { key: "paid", type: "boolean" }] }];
  assert.deepEqual(mappingSampleInput({}, [{ target: "a", source: "${Parse-Order.items}", operator: "copy-of" }, { target: "b", source: "${Parse-Order.paid}" }], undefined, sources),
    { items: [{ sku: "sku-1" }, { sku: "sku-2" }], paid: true });
  const schema = { type: "object", properties: { id: { type: "string", minLength: 8 }, kind: { enum: ["A", "B"] }, when: { type: "string", format: "date" }, next: { $ref: "#" }, n: { type: ["null", "integer"], minimum: 5 } } };
  assert.deepEqual(mappingSampleInput({ sourceSchema: schema }, rules), { id: "id-1xxxx", kind: "A", when: "2026-01-01", next: { id: "id-1xxxx", kind: "A", when: "2026-01-01", next: {}, n: 5 }, n: 5 });
  assert.equal(mappingSampleInput({ xmlStylesheet: "<x/>" }, rules), undefined);
  assert.equal(mappingSampleInput({}, rules, "<xs:schema/>"), undefined);
  assert.equal(mappingSampleInput({}, [{ target: "a", constant: 1 }]), undefined);
});

test("duplicated mapping rows keep their row class", async () => {
  const text = await source("ActivityEditor.tsx");
  assert.equal(text.match(/tree-row\$\{row\.occurrenceId \? " mapping-duplicate-row" : ""\}/g)?.length, 2);
});

test("importing or restoring a template replaces settings it does not have", async () => {
  const text = await source("TransformationTools.tsx");
  assert.match(text, /\(result\.absent \|\| \[\]\)\.map\(\(key:string\)=>\[key,undefined\]\)/);
  assert.equal(text.match(/setConfig\(templateSettings\(result\)\)/g)?.length, 2);
});
