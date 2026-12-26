// How a mapping, setting or expression names an environment property. One place,
// so Validate Project, Attention, Find References, rename and MINA Review agree
// with the runtime about what counts as a use.

/** Which property key a `${...}` body refers to, and the path after it. */
export function propertyReference(body: string, keys: Set<string>): { key: string; suffix: string; prefix: string } | undefined {
  if (body.startsWith("properties.")) {
    const rest = body.slice("properties.".length);
    if (keys.has(rest)) return { key: rest, suffix: "", prefix: "properties." };
    // A JSON property read with a path (${properties.limits.max}) belongs to the
    // longest declared key it starts with.
    let best = "";
    for (const key of keys) if (key.length > best.length && (rest.startsWith(key + ".") || rest.startsWith(key + "["))) best = key;
    return best ? { key: best, suffix: rest.slice(best.length), prefix: "properties." } : { key: rest, suffix: "", prefix: "properties." };
  }
  // ${connections.amqp.host} reads the property named connections.amqp.host.
  if (body.startsWith("connections.") && keys.has(body)) return { key: body, suffix: "", prefix: "" };
  return undefined;
}

/** The names given to getMinaProperty('name'), also inside an expression with escaped quotes. */
export const propertyCalls = (text: string) =>
  text.includes("getMinaProperty") ? [...text.matchAll(/getMinaProperty\s*\(\s*\\*(['"])([^'"\\]+)\\*\1\s*\)/g)].map(match => match[2]) : [];

/** Every text in a value, however deep. */
export function eachText(value: unknown, visit: (text: string) => void): void {
  if (typeof value === "string") visit(value);
  else if (value && typeof value === "object") for (const item of Object.values(value)) eachText(item, visit);
}

/** The properties a value uses. `keys` are the declared names: with them a path
 * inside a JSON property and the short form ${connections.name} are recognised too. */
export function propertyReferences(value: unknown, keys: Set<string> = new Set()): string[] {
  const found: string[] = [];
  eachText(value, text => {
    if (text.includes("${")) for (const match of text.matchAll(/\$\{([^{}]+)\}/g)) {
      const reference = propertyReference(match[1], keys);
      if (reference) found.push(reference.key);
      // Nothing else can be named like this, so it is a property nobody has defined.
      else if (match[1].startsWith("connections.")) found.push(match[1]);
    }
    found.push(...propertyCalls(text));
  });
  return found;
}

const plainText = (value: unknown) => value !== null && typeof value === "object" ? JSON.stringify(value) : String(value ?? "");

/** A property's value for a list: JSON as JSON, and a password never in the clear. */
export const propertyDisplay = (property: { value?: unknown; data_type?: string } | undefined, secret = false) => {
  const text = plainText(property?.value);
  return !text ? "empty" : secret || property?.data_type === "password" ? "••••••" : text;
};

export const propertyPath = (value: unknown, path: string): unknown => {
  for (const [, name, position] of path.matchAll(/\.([^.[\]]+)|\[(\d+)\]/g)) {
    // The first item is [1], as in every mapping.
    value = value && typeof value === "object" ? (value as Record<string, unknown>)[position ? String(Number(position) - 1) : name] : undefined;
  }
  return value;
};

/** A setting with its properties filled in the way the runtime does it. One reference
 * on its own keeps the property's type, and gives undefined when no property has the name. */
export function fillProperties(value: unknown, values: Map<string, unknown>, depth = 0): unknown {
  if (typeof value !== "string" || !value.includes("${") || depth > 5) return value;
  const keys = new Set(values.keys());
  const read = (body: string): { found: unknown } | undefined => {
    const reference = propertyReference(body, keys);
    if (!reference) return undefined;
    const found = values.get(reference.key);
    return { found: fillProperties(reference.suffix ? propertyPath(found, reference.suffix) : found, values, depth + 1) };
  };
  const whole = /^\$\{([^{}]+)\}$/.exec(value.trim());
  if (whole) { const result = read(whole[1]); return result ? result.found : value; }
  return value.replace(/\$\{([^{}]+)\}/g, (text, body: string) => { const result = read(body); return result ? plainText(result.found) : text; });
}

export const declaredProperties = (properties: Record<string, { key: string }[]>) =>
  new Set(Object.values(properties).flatMap(items => items.map(item => item.key)));
