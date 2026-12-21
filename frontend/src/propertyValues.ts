// Property Editor values: the table edits every value as text.
export type PropertyType = "string" | "integer" | "long" | "number" | "boolean" | "dateTime" | "password" | "json";
export type Property = { key: string; value: any; data_type: PropertyType };

/** Store a value typed in the editor with its declared type. The Studio API
 * converts typed values on every save (models.EnvironmentProperty) and refuses
 * the whole project when one cannot be converted, so autosave would keep
 * failing with a validation error. Explain the bad property here instead. */
export function typedPropertyValue(item: Property): Property {
  const { value, data_type: type } = item;
  if (typeof value !== "string") return item;
  const text = value.trim();
  if (["integer", "long", "number"].includes(type)) {
    if (text === "") return item;
    const valid = type === "number" ? /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(text) : /^[+-]?\d+$/.test(text);
    if (!valid) throw new Error(`Property ${item.key} must be ${type === "number" ? "a number" : "a whole number"}.`);
    const number = type === "number" ? Number(text) : Number.parseInt(text, 10);
    // A long beyond 2^53 keeps its digits as text; the Studio API stores it as an integer.
    return Number.isSafeInteger(number) || type === "number" ? { ...item, value: number } : item;
  }
  if (type === "boolean") {
    if (text === "") return item;
    if (!/^(true|false|yes|no|on|off|1|0)$/i.test(text)) throw new Error(`Property ${item.key} must be true or false.`);
    return { ...item, value: ["true", "yes", "on", "1"].includes(text.toLowerCase()) };
  }
  if (type === "json") {
    if (text === "") return item;
    // Text that is not JSON is kept as a JSON string, as the Studio API keeps it.
    try { return { ...item, value: JSON.parse(text) }; } catch { return item; }
  }
  return item;
}
