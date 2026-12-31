// Every environment property and the places that read it. Values of password
// properties are never part of the result.
import { secretProperty } from "./environmentCompare";
import { eachText, propertyDisplay, propertyReferences } from "./propertyNames";
import { projectReferences, type ProjectSearchRow, type SearchProject, type SettingTexts } from "./projectSearch";
import { RUNTIME_SETTINGS } from "./unusedItems";

export type PropertyUsageRow = {
  key: string; type: string;
  /** used: something reads it. runtime: the runtime reads it itself. unused: no direct use was found. undefined: it is read, but no environment has it. */
  state: "used" | "runtime" | "unused" | "undefined";
  /** Environments without this property. */
  missing: string[];
  /** The value per environment as text for the screen; "" when it is not defined there. */
  values: Record<string, string>;
  uses: ProjectSearchRow[];
};

const CONSTANT = "__mina_constant__:";

export function propertyUsage(project: SearchProject): PropertyUsageRow[] {
  const environments = Object.keys(project.properties);
  const profiles = environments.map(name => new Map((project.properties[name] as { key: string; value: unknown; data_type?: string }[]).map(item => [item.key, item])));
  const declared = new Set(profiles.flatMap(items => [...items.keys()]));
  const unknown = new Set<string>(), texts: SettingTexts = new WeakMap();
  const read = (config: unknown) => eachText(config, text => {
    // A mapped constant is sent as it is written.
    if (text.includes("$") && !text.startsWith(CONSTANT) || text.includes("getMinaProperty")) for (const key of propertyReferences(text, declared)) if (!declared.has(key)) unknown.add(key);
  });
  for (const task of project.tasks) if (!task.library_origin) {
    for (const item of [...task.activities, ...task.groups || []]) read(item.config);
    for (const edge of task.transitions || []) read(edge.condition);
  }
  for (const resource of project.resources) if (!resource.library_origin) read(resource.config);

  return [...declared, ...unknown].sort((a, b) => a.localeCompare(b)).map(key => {
    const found = profiles.map(items => items.get(key)), present = found.flatMap(item => item ? [item] : []);
    const secret = present.some(secretProperty), uses = projectReferences(project, { kind: "property", id: key }, texts);
    return {
      key, type: [...new Set(present.map(item => item.data_type || "string"))].join(", "), uses,
      state: !present.length ? "undefined" as const : uses.length ? "used" as const : RUNTIME_SETTINGS.test(key) ? "runtime" as const : "unused" as const,
      missing: environments.filter((_name, index) => !found[index]),
      values: Object.fromEntries(environments.map((name, index) => [name, found[index] ? propertyDisplay(found[index], secret) : ""])),
    };
  }).filter(row => row.state !== "undefined" || row.uses.length);
}

export const stateText: Record<PropertyUsageRow["state"], string> = { used: "Used", runtime: "Read by the runtime itself", unused: "No direct use found", undefined: "Used but not defined" };

export const propertyUsageCsv = (rows: PropertyUsageRow[], environment: string) => [["Property", "Type", `Value in ${environment}`, "State", "Missing from", "Used in", "Where"],
  ...rows.flatMap(row => (row.uses.length ? row.uses : [undefined]).map(use => [row.key, row.type, row.values[environment] || "", stateText[row.state], row.missing.join("; "),
    use ? `${use.name} (${use.kind})` : "", use?.detail || ""]))];
