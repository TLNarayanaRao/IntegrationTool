// Resources folder: variable values, lookup table references, library versions,
// variable renames, project search and the connection dialog.
import test, { after } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createServer } from "vite";

const vite = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom", logLevel: "error" });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const { variableText, variableValue, convertVariableText } = await load("variableValues.ts");
const { lookupUsages, mapLookupNames, renameLookupReferences } = await load("lookupReferences.ts");
const { compareVersions, newerRelease, nextVersion, sortReleases } = await load("libraryVersions.ts");
const { planTaskVariablesSave, variableUsages } = await load("studioRefactor.ts");
const { projectReferences, projectSearchIndex } = await load("projectSearch.ts");
const { connectionMessage, connectionTimeout } = await load("connectionChecks.ts");
const { keyParts } = await load("LookupTableEditor.tsx");
const read = name => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");

test("variable values are typed as text, and a type change keeps what still fits", () => {
  assert.equal(variableText("new", "string"), "new");
  assert.equal(variableText("new", "any"), '"new"');
  assert.equal(variableValue("a", 'say "hi"', "string"), 'say "hi"');
  assert.equal(variableValue("a", "7", "integer"), 7);
  for (const [text, type] of [["7.5", "integer"], ["yes", "boolean"], ["[]", "object"], ["", "any"], ["1e999", "number"]])
    assert.throws(() => variableValue("total", text, type), /"total" must be/);
  for (const [text, type] of [["12345678901234567890", "number"], ['{"id":12345678901234567890}', "object"], ["12345678901234567890", "integer"]])
    assert.throws(() => variableValue("total", text, type), /12345678901234567890 has more digits than a number keeps; write it as text/);
  assert.deepEqual(variableValue("a", '{"id":"12345678901234567890"}', "object"), { id: "12345678901234567890" });
  assert.equal(convertVariableText("7", "string", "integer"), "7");
  assert.equal(convertVariableText("abc", "string", "integer"), "0");
  assert.equal(convertVariableText("null", "any", "string"), "");
  assert.equal(convertVariableText("abc", "string", "any"), '"abc"');
  assert.equal(convertVariableText('{"a":1}', "any", "array"), "[]");
  // Whatever the previous type held, the converted text is always valid for the new type.
  const types = ["any", "string", "integer", "number", "boolean", "object", "array"];
  for (const from of types) for (const to of types) for (const text of ["null", "x", "1", "true", "{}", "[]", '"q"', ""])
    if (from === "string" || (() => { try { variableValue("", text, from); return true; } catch { return false; } })())
      assert.doesNotThrow(() => variableValue("", convertVariableText(text, from, to), to), `${from}->${to} ${text}`);
});

test("lookup table names are found and renamed only where they name a table", () => {
  const rename = text => mapLookupNames(text, name => name === "Old" ? "New" : name);
  assert.equal(rename('requireLookup(${input.code}, "Old")'), 'requireLookup(${input.code}, "New")');
  assert.equal(rename("concat('Old', lookupTable(upper(trim('Old')), 'Old', 'Old'))"), "concat('Old', lookupTable(upper(trim('Old')), 'New', 'Old'))");
  assert.equal(rename("__mina_constant__:lookupTable(1, 'Old')"), "__mina_constant__:lookupTable(1, 'Old')");
  assert.equal(rename("myLookup(1, 'Old')"), "myLookup(1, 'Old')");
  const project = {
    custom_functions: [{ name: "country", expression: "lookupTable(code, 'Old')" }],
    tasks: [
      { id: "t", name: "Main", activities: [
        { id: "a", name: "Map", config: { inputMappings: { x: "requireLookup(${input.a}, 'Old')" }, rule: { name: "lookupTable", args: ["Old", "z"] }, note: "Old" } },
        { id: "b", name: "Local", config: { lookupTables: { Old: {} }, value: "requireLookup(1, 'Old')" } }, { id: "c", name: "Plain", config: { value: "Old" } }],
        transitions: [{ id: "e", source: "a", target: "b", condition: "lookupIf(1, 'Old') = 1" }] },
      { id: "l", name: "Lib", library_origin: { alias: "ops" }, activities: [{ id: "z", name: "Z", config: { value: "requireLookup(1, 'Old')" } }] }],
  };
  assert.deepEqual(lookupUsages(project, "Old").map(row => [row.name, row.kind, !!row.library]),
    [["Map", "Activity", false], ["Map → Local", "Transition", false], ["Z", "Activity", true], ["country", "Custom function", false]]);
  const next = renameLookupReferences(project, "Old", "New");
  assert.deepEqual(next.tasks[0].activities[0].config, { inputMappings: { x: "requireLookup(${input.a}, 'New')" }, rule: { name: "lookupTable", args: ["New", "z"] }, note: "Old" });
  assert.equal(next.tasks[0].activities[1], project.tasks[0].activities[1]);
  assert.equal(next.tasks[1], project.tasks[1]);
  assert.deepEqual(lookupUsages({ ...next, tasks: [next.tasks[0]] }, "Old"), []);
  assert.deepEqual([keyParts('["a","b"]'), keyParts("[1]"), keyParts("[x"), keyParts("a")], [["a", "b"], [], [], []]);
});

test("library versions are ordered numerically and a release candidate is not an update", () => {
  assert.ok(compareVersions("1.10.0", "1.9.0") > 0);
  assert.ok(compareVersions("1.0.0", "1.0.0-rc1") > 0);
  const release = version => ({ id: "a", name: "A", version });
  const catalog = ["1.9.0", "2.0.0-rc1", "1.10.0", "1.0.0"].map(release);
  assert.deepEqual(sortReleases(catalog).map(item => item.version), ["2.0.0-rc1", "1.10.0", "1.9.0", "1.0.0"]);
  assert.equal(newerRelease(catalog, "a", "1.9.0").version, "1.10.0");
  assert.equal(newerRelease(catalog, "a", "1.10.0"), undefined);
  assert.deepEqual([nextVersion(["1.9.0", "1.10.3"]), nextVersion([])], ["1.11.0", "1.0.0"]);
});

const project = () => ({
  id: "p", name: "P", active_environment: "local", properties: { local: [] }, resources: [], schemas: [],
  lookup_tables: { Countries: { "*": { IN: "India" } } },
  shared_variables: [{ id: "s1", name: "limit", scope: "job", value: 1, data_type: "integer" }],
  libraries: [{ alias: "ops", library: { name: "Operations", version: "1.0.0" } }],
  tasks: [{ id: "t", name: "Main", kind: "starter", transitions: [], task_variables: [{ name: "total", value: 0 }, { name: "spare", value: 0 }], activities: [
    { id: "a", name: "Use", type: "transform", config: { value: "${vars.total}" } },
    { id: "b", name: "Read", type: "basic", config: { operation: "get_shared_variable", sharedVariableId: "s1" } },
    { id: "c", name: "Look", type: "transform", config: { value: "requireLookup(1, 'Countries')" } }] }],
});

test("saving task variables renames the references of a used variable", () => {
  const entry = name => ({ name, value: 0, data_type: "integer" });
  const plan = planTaskVariablesSave(project(), "t", [entry("sum"), entry("spare")], ["total", "spare"]);
  assert.equal(plan.error, "");
  assert.deepEqual(plan.renamed, [["total", "sum"]]);
  assert.equal(plan.project.tasks[0].activities[0].config.value, "${vars.sum}");
  assert.deepEqual(plan.project.tasks[0].task_variables.map(item => item.name), ["sum", "spare"]);
  // Taking the name of a variable removed in the same edit works.
  const replaced = planTaskVariablesSave(project(), "t", [entry("spare")], ["total"]);
  assert.equal(replaced.project.tasks[0].activities[0].config.value, "${vars.spare}");
  assert.equal(variableUsages(replaced.project, { kind: "variable", taskId: "t", id: "spare" }).length, 1);
  const unused = planTaskVariablesSave(project(), "t", [entry("total"), entry("extra")], ["total", "spare"]);
  assert.deepEqual([unused.renamed, unused.project.tasks[0].task_variables.map(item => item.name)], [[], ["total", "extra"]]);
});

test("project search finds lookup tables, shared variables and libraries with their usages", () => {
  const rows = projectSearchIndex(project(), { tasks: [], resources: [], schemas: [] });
  const found = kind => rows.find(row => row.kind === kind);
  assert.deepEqual([found("Lookup Table").name, found("Shared Variable").name, found("Library").name], ["Countries", "limit", "Operations"]);
  assert.deepEqual(projectReferences(project(), { kind: "lookup", id: "Countries" }).map(row => row.name), ["Look"]);
  assert.deepEqual(projectReferences(project(), { kind: "sharedVariable", id: "s1" }).map(row => row.name), ["Read"]);
  assert.deepEqual(found("Library").location, { kind: "library", alias: "ops" });
});

test("connection answers are readable and timeouts are always numbers", () => {
  assert.equal(connectionMessage({ detail: [{ msg: "Field required" }] }, "x"), "Field required");
  assert.equal(connectionMessage({ detail: { code: 1 } }, "Failed"), "Failed");
  assert.equal(connectionMessage(null, "Failed"), "Failed");
  assert.equal(connectionTimeout({ connectionTimeoutSeconds: "abc" }), 33000);
  assert.equal(connectionTimeout({ timeoutSeconds: 10 }), 13000);
});

test("each Resources editor asks before discarding edits and the explorer has its commands", () => {
  for (const name of ["SharedConnectionDialog.tsx", "TaskVariablesDialog.tsx", "LookupResources.tsx"]) {
    const text = read(name);
    assert.match(text, /window\.confirm\([`"]Discard your changes to/, name);
    assert.doesNotMatch(text, /onClick=\{onClose\}/, `${name} must close through its check`);
  }
  assert.match(read("main.tsx"), /item\("Test Connection"/);
  for (const label of ["Edit Table", "Find References", "Edit Variable", "Open Library"]) assert.match(read("ResourceFolders.tsx"), new RegExp(`label: "${label}"`));
});

test('renaming a variable that a mapping or script reads without ${ } is refused, not broken', () => {
  const project = config => ({ tasks: [{ id: 't', name: 'T', activities: [{ id: 'a', name: 'a', type: 'mapper', config }], transitions: [],
    task_variables: [{ name: 'count', data_type: 'integer', value: 1 }] }], resources: [], schemas: [], properties: {} });
  const save = config => planTaskVariablesSave(project(config), 't', [{ name: 'total', data_type: 'integer', value: 1 }], ['count']);
  for (const config of [{ mappings: { n: { source: 'vars.count' } } }, { script: 'return vars.count' }]) {
    assert.match(save(config).error, /Cannot rename "count" to "total"/);
    assert.equal(variableUsages(project(config), { kind: 'variable', taskId: 't', id: 'count' }).length, 1, 'the delete warning lists it');
  }
  assert.equal(save({ description: 'reads vars.count' }).error, '');
  assert.equal(save({ text: '${vars.count}' }).project.tasks[0].activities[0].config.text, '${vars.total}');
});
