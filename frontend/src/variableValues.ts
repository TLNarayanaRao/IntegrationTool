// Initial values of task and shared variables as text in an editor.
// Text and XML values are typed as they are; every other type is typed as JSON.
import { lostNumber } from "./exactNumbers";

export type JSONValue = string | number | boolean | null | JSONValue[] | { [key: string]: JSONValue };
export type VariableType = "any" | "string" | "integer" | "number" | "boolean" | "object" | "array";

export function matchesVariableType(value: JSONValue, type: VariableType) {
  if (type === "any") return true;
  if (type === "object") return value !== null && typeof value === "object" && !Array.isArray(value);
  if (type === "array") return Array.isArray(value);
  if (type === "integer") return typeof value === "number" && Number.isSafeInteger(value);
  return typeof value === type;
}

export const variableText = (value: JSONValue, type: VariableType, xml = false) =>
  (type === "string" || xml) && (value == null || typeof value === "string") ? value ?? "" : JSON.stringify(value ?? null, null, 2);

const expected: Record<VariableType, string> = {
  any: "valid JSON. Put text in double quotes, or choose the String data type", string: "text",
  integer: "a whole number", number: "a number", boolean: "true or false",
  object: 'a JSON object such as {"id": 1}', array: "a JSON array such as [1, 2]",
};

/** The value typed in the editor. Throws a sentence that says what to enter. */
export function variableValue(name: string, text: string, type: VariableType, xml = false): JSONValue {
  if (type === "string" || xml) return text;
  let value: JSONValue;
  const invalid = `The initial value of "${name}" must be ${expected[type]}.`, lost = lostNumber(text);
  try { value = JSON.parse(text); } catch { throw new Error(invalid); }
  if (lost) throw new Error(`${invalid} ${lost} has more digits than a number keeps; write it as text.`);
  if (!matchesVariableType(value, type)) throw new Error(invalid);
  return value;
}

const empty: Record<VariableType, string> = { any: "null", string: "", integer: "0", number: "0", boolean: "false", object: "{}", array: "[]" };

/** Keep what was typed when the data type changes, or start from a valid empty value. */
export function convertVariableText(text: string, from: VariableType, to: VariableType): string {
  if (from === to) return text;
  if (from === "string") {
    if (to === "any") return JSON.stringify(text);
    const plain = text.trim();
    if (to === "boolean") return /^(true|yes|1)$/i.test(plain) ? "true" : "false";
    try { variableValue("", plain, to); return plain; } catch { return empty[to]; }
  }
  if (to === "any") return text;
  let value: JSONValue;
  try { value = JSON.parse(text); } catch { return to === "string" ? text : empty[to]; }
  if (to === "string") return value === null ? "" : typeof value === "string" ? value : text;
  if (matchesVariableType(value, to)) return text;
  return typeof value === "string" ? convertVariableText(value, "string", to) : empty[to];
}
