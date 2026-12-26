// The properties part of MINA Review: is every mapped property defined, filled
// in and really read, in every environment? The rules follow the runtime, which
// is the same in Studio, a MINA package and the Python engine. A finding names
// properties and places, never a value.
import { callMapPath } from "./callMap";
import { eachText, propertyCalls, propertyReference } from "./propertyNames";
import type { SearchLocation } from "./projectSearch";
import type { ReviewFinding, ReviewProject, ReviewRules } from "./projectReview";

type Use = { where: string; location: SearchLocation; connection?: { id: string; field: string } };
type Finding = Omit<ReviewFinding, "id">;

const CONSTANT = "__mina_constant__:";
/** Kept for people, not read by the runtime. */
const NOTES = new Set(["description", "documentation", "notes", "sampleInput", "sampleOutput"]);
/** Program text has its own meaning for ${name}. */
const PROGRAM = new Set(["code", "script", "source"]);
const blank = (value: unknown) => value === null || value === undefined || typeof value === "string" && !value.trim();
const listed = (names: string[], limit = 5) => names.length > limit ? `${names.slice(0, limit).join(", ")} and ${names.length - limit} more` : names.join(", ");
const plural = (count: number) => `${count} ${count === 1 ? "property" : "properties"}`;
const files = (environments: string[]) => environments.map(name => `${name}.properties`).join(", ");

export function propertyReview(project: ReviewProject, rules: ReviewRules, unused: string[]): Finding[] {
  const findings: Finding[] = [];
  const add = (level: Finding["level"], title: string, own: Pick<Finding, "where" | "location" | "issue">, message: string, remedy: string) =>
    findings.push({ level, area: "Properties", title, ...own, message, remedy });
  const environments = Object.keys(project.properties);
  const profiles = new Map(environments.map(name => [name, new Map(project.properties[name].map(item => [item.key, item]))]));
  const keys = new Set(environments.flatMap(name => project.properties[name].map(item => item.key)));
  const similar = new Map([...keys].map(key => [key.toLowerCase(), key]));
  const uses = new Map<string, Use[]>(), unknown = new Map<string, { short: boolean; uses: Use[] }>();
  const literals = new Map<string, Use>();
  const once = new Set<string>();
  const record = (key: string, place: Use) => {
    const list = uses.get(key) || [];
    if (!list.some(item => item.where === place.where && item.connection?.field === place.connection?.field)) list.push(place);
    uses.set(key, list);
  };

  function read(value: unknown, place: Use, activityNames: Set<string>, own: boolean, field = "") {
    if (value && typeof value === "object") {
      for (const [name, item] of Object.entries(value)) if (!NOTES.has(name))
        // A constant is used exactly as it is written.
        read(name === "constant" && typeof item === "string" ? CONSTANT + item : item, place, activityNames, own, Array.isArray(value) ? field : name);
      return;
    }
    if (typeof value !== "string" || !value) return;
    const report = (kind: string, name: string, action: () => void) => {
      const key = JSON.stringify([kind, name, place.where]);
      if (own && !once.has(key)) { once.add(key); action(); }
    };
    if (value.startsWith(CONSTANT)) {
      if (/\$\{(?:properties|connections)\./.test(value)) report("constant", value, () => add("check", "Properties sent as plain text", place,
        `${place.where} has a property inside a constant, so the text \${…} itself is sent.`, "Remove the constant and map the property."));
      return;
    }
    // Only addresses, paths and names with a dot: a short word can be the same by chance.
    if (own && value.trim().length >= 8 && /[:/\\@.]/.test(value) && !value.includes("${") && !literals.has(value.trim())) literals.set(value.trim(), place);
    for (const [, body] of value.matchAll(/\$\{([^{}]+)\}/g)) {
      const found = propertyReference(body, keys), short = body.startsWith("connections.");
      if (found && keys.has(found.key)) { record(found.key, place); continue; }
      if (PROGRAM.has(field) && !found) continue;
      if (found || short) {
        const name = found ? found.key : body;
        report("unknown", name, () => unknown.set(name, { short: !found, uses: [...unknown.get(name)?.uses || [], place] }));
      } else if (keys.has(body) && !activityNames.has(body.split(/[.[]/)[0])) report("prefix", body, () => add("fix", "Properties the application cannot read", place,
        `${place.where} reads \${${body}}, but nothing has that name. The property is \${properties.${body}}.`, `Write \${properties.${body}}.`));
    }
    for (const name of propertyCalls(value)) if (keys.has(name)) record(name, place);
      else report("unknown", name, () => unknown.set(name, { short: false, uses: [...unknown.get(name)?.uses || [], place] }));
    if (/\bgetModuleProperty\s*\(/.test(value)) report("function", "", () => add("fix", "Properties the application cannot read", place,
      `${place.where} calls getModuleProperty, which MINA does not have.`, "Use project:getMinaProperty('name') or ${properties.name}."));
  }

  for (const task of project.tasks) {
    const own = !task.library_origin, names = new Set(task.activities.flatMap(item => [item.name, item.id])), path = callMapPath(task);
    const name = (id: string) => task.activities.find(item => item.id === id)?.name || id;
    for (const activity of task.activities) read(activity.config, { where: `${path} / ${activity.name}`, location: { kind: "task", id: task.id, activityId: activity.id } }, names, own);
    for (const group of task.groups || []) read(group.config, { where: `${path} / ${group.name}`, location: { kind: "group", taskId: task.id, id: group.id } }, names, own);
    for (const edge of task.transitions) read((edge as { condition?: unknown }).condition, { where: `${path} / ${name(edge.source)} → ${name(edge.target)}`, location: { kind: "transition", taskId: task.id, id: edge.id } }, names, own);
  }
  for (const item of project.resources) for (const [field, value] of Object.entries(item.config))
    read(value, { where: `${item.package_path || "Default"}/${item.name}`, location: { kind: "resource", id: item.id }, connection: { id: item.id, field } }, new Set(), !item.library_origin, field);
  for (const item of (project as { custom_functions?: { name: string }[] }).custom_functions || [])
    eachText(item, text => { for (const [, body] of text.matchAll(/\$\{([^{}]+)\}/g)) { const key = propertyReference(body, keys)?.key; if (key && keys.has(key))
      record(key, { where: `Custom function ${item.name}`, location: { kind: "property", key, environment: environments[0] } }); } });

  // A property can take its value from another property.
  const aliases = (environment: string, key: string) => {
    const names: string[] = [];
    eachText(profiles.get(environment)!.get(key)?.value, text => { for (const [, body] of text.matchAll(/\$\{([^{}]+)\}/g)) {
      const found = propertyReference(body, keys);
      if (found) names.push(found.key); else if (body.startsWith("connections.")) names.push(body);
    } });
    return names;
  };
  const direct = new Set(uses.keys());
  for (const environment of environments) {
    const circles = new Set<string>();
    for (const start of direct) {
      const follow = (key: string, path: string[]) => {
        for (const next of aliases(environment, key)) {
          const property = { where: `${environment}.properties`, location: { kind: "property", key, environment } as SearchLocation };
          if (path.includes(next)) {
            const circle = [...path.slice(path.indexOf(next)), next], id = [...new Set(circle)].sort().join();
            if (!circles.has(id)) { circles.add(id); add("fix", "Properties that refer to each other in a circle", property, `${circle.join(" → ")} never gets a value in ${environment}.`, "Give one of them its own value."); }
          } else if (keys.has(next)) { record(next, property); follow(next, [...path, next]); }
          else if (!once.has(`alias-${environment}-${key}-${next}`)) { once.add(`alias-${environment}-${key}-${next}`);
            add("fix", "Properties the application cannot read", property, `${key} takes its value from ${next}, which does not exist.`, "Correct the name, or add the property."); }
        }
      };
      follow(start, [start]);
    }
  }

  for (const [name, { short, uses: places }] of unknown) {
    const suggestion = similar.get(name.toLowerCase()) || similar.get(name.trim().toLowerCase());
    add("fix", "Properties the application cannot read", places[0],
      `${name} is mapped in ${listed([...new Set(places.map(item => item.where))], 3)}, but no environment has it. ${short ? "The text itself is sent." : "The value is empty."}`,
      suggestion ? `Did you mean ${suggestion}? Names are case-sensitive.` : "Correct the name, or add the property to every environment.");
  }

  // One line per environment, not one per property.
  for (const environment of environments) {
    const missing = [...uses.keys()].filter(key => !profiles.get(environment)!.has(key));
    if (missing.length) add("fix", "Mapped properties an environment does not have",
      { where: `${environment}.properties`, issue: { id: environment, severity: "error", category: "Properties", message: "", remedy: "", target: { kind: "properties", id: environment } } },
      `${plural(missing.length)} missing from ${environment}: ${listed(missing)}. The mapped values are empty there.`, "Add them. Compare Environments adds missing properties in one step.");
  }

  for (const [key, places] of uses) {
    const empty = environments.filter(name => profiles.get(name)!.has(key) && blank(profiles.get(name)!.get(key)!.value));
    if (!empty.length) continue;
    const filled = environments.filter(name => !blank(profiles.get(name)!.get(key)?.value));
    const inFlow = places.filter(item => !item.connection);
    // Many connection settings are optional. One that is filled in elsewhere was probably forgotten.
    const forgotten = inFlow.length ? empty : filled.length ? empty.filter(environment => places.some(item => optionalFieldLeftBlank(item, environment))) : [];
    if (!forgotten.length) continue;
    const secret = environments.some(name => profiles.get(name)!.get(key)?.data_type === "password");
    const where = (inFlow.length ? inFlow : places).map(item => item.where);
    add(forgotten.every(name => name.toLowerCase() === "local") ? "tip" : "check", "Mapped properties without a value",
      { where: files(forgotten), location: { kind: "property", key, environment: forgotten[0] } },
      `${key} is mapped in ${listed([...new Set(where)], 3)}, but it is empty in ${forgotten.join(", ")}.`,
      secret ? "Enter it here, or in the profile of that environment in Control Plane. A deployment does not ask for an empty password." : "Enter a value, or keep it empty if that is intended.");
  }

  /** The connection form shows the field for this environment, and it is not a
   * required one: those are reported with the connection itself. */
  function optionalFieldLeftBlank({ connection }: Use, environment: string) {
    const item = project.resources.find(entry => entry.id === connection!.id)!, profile = profiles.get(environment)!;
    const config = Object.fromEntries(Object.entries(item.config).map(([name, value]) => {
      const body = typeof value === "string" ? /^\$\{([^{}]+)\}$/.exec(value.trim())?.[1] : undefined, found = body && propertyReference(body, keys);
      return [name, found ? profile.get(found.key)?.value : value];
    }));
    const field = rules.connectionFields(item.type).find(entry => entry.key === connection!.field);
    return !!field && (!field.when || field.when(config)) && !rules.missingFields({ ...item, config }).includes(field.label);
  }

  // Nothing reads the property, but its value is typed in somewhere.
  const typed = new Set<string>();
  for (const key of unused) for (const environment of environments) {
    const property = profiles.get(environment)!.get(key), text = typeof property?.value === "string" ? property.value.trim() : "";
    const place = property?.data_type === "password" ? undefined : literals.get(text);
    if (!place || typed.has(key)) continue;
    typed.add(key);
    add("check", "Values typed in instead of the property", place, `${place.where} has the value of ${key} (${environment}) typed in, so changing the property has no effect.`, `Map \${properties.${key}} there.`);
  }
  const unread = unused.filter(key => !typed.has(key));
  if (unread.length) add("tip", "Properties nothing reads", { where: "Properties", location: { kind: "property", key: unread[0], environment: environments.find(name => profiles.get(name)!.has(unread[0]))! } },
    `Nothing reads ${plural(unread.length)}: ${listed(unread)}.`, "Map them where they belong, or remove them. Insights → Unused Items lists them all.");
  return findings;
}
