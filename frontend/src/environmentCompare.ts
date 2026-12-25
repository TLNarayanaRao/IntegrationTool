// Compare the property values of a project's environments side by side.
export type EnvironmentProperty = { key: string; value: any; data_type: string };
export type EnvironmentCell = { state: "missing" | "empty" | "set"; text: string };
export type EnvironmentRow = { key: string; secret: boolean; status: "missing" | "type" | "different" | "same"; types: string[]; cells: Record<string, EnvironmentCell> };

const SECRET = /password|passwd|secret|token|private.?key|credential|service.?account|passphrase|api.?key/i;
export const secretProperty = (property: { key: string; data_type?: string }) => property.data_type === "password" || SECRET.test(property.key);
const text = (value: unknown) => value === undefined || value === null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);

export function compareEnvironments(properties: Record<string, EnvironmentProperty[]>, environments: string[]): EnvironmentRow[] {
  const maps = new Map(environments.map(name => [name, new Map((properties[name] || []).map(item => [item.key, item]))]));
  const keys = [...new Set([...maps.values()].flatMap(map => [...map.keys()]))].sort((a, b) => a.localeCompare(b));
  return keys.map(key => {
    const found = environments.map(name => maps.get(name)!.get(key));
    const present = found.flatMap(item => item ? [item] : []);
    const secret = present.some(secretProperty), types = [...new Set(present.map(item => item.data_type))];
    const values = new Set(present.map(item => text(item.value)));
    const cells = Object.fromEntries(environments.map((name, index) => {
      const item = found[index], value = item ? text(item.value) : "";
      return [name, item ? { state: value ? "set" : "empty", text: value && secret ? "••••••" : value } : { state: "missing", text: "" }];
    })) as Record<string, EnvironmentCell>;
    return { key, secret, types, cells, status: present.length < environments.length ? "missing" : types.length > 1 ? "type" : values.size > 1 ? "different" : "same" };
  });
}

/** Adds each missing property to every compared environment. Values are copied
 * from the first environment that has it. Secrets, and values only production has,
 * are added empty so a test environment never points at production. */
export function addMissingProperties<T extends EnvironmentProperty>(properties: Record<string, T[]>, environments: string[], keys: string[], production: (name: string) => boolean = () => false) {
  const next = { ...properties };
  let added = 0;
  for (const name of environments) {
    const own = new Set((next[name] || []).map(item => item.key));
    const extra = keys.filter(key => !own.has(key)).flatMap(key => {
      const has = (other: string) => (properties[other] || []).find(item => item.key === key);
      const shared = environments.filter(other => !production(other)).map(has).find(Boolean), source = shared ?? environments.map(has).find(Boolean);
      return source ? [{ ...source, value: !shared || secretProperty(source) ? "" : structuredClone(source.value) }] : [];
    });
    if (extra.length) { next[name] = [...(next[name] || []), ...extra]; added += extra.length; }
  }
  return { properties: next, added };
}
