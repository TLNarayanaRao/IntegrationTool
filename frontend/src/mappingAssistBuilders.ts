// Pure builders for the guided mapping assistant. Every expression produced
// here uses the condition and function syntax that the DataCompose engine
// (backend/app/mapper.py) and the exported Python engine already execute.

export type ConditionOperator = "equals" | "notEquals" | "greater" | "greaterOrEqual" | "less" | "lessOrEqual"
  | "empty" | "notEmpty" | "contains" | "startsWith" | "endsWith" | "oneOf" | "matches";
export type ConditionPart = { field: string; operator: ConditionOperator; value: string };
export type ConditionJoin = "and" | "or";
export type GuidedCondition = { parts: ConditionPart[]; join: ConditionJoin };
export type Branch = { condition: string; value: string };
export type FunctionParameter = { name: string; optional: boolean; variadic: boolean };

export const conditionOperators: Array<{ id: ConditionOperator; label: string; needsValue: boolean; hint?: string }> = [
  { id: "equals", label: "equals", needsValue: true },
  { id: "notEquals", label: "does not equal", needsValue: true },
  { id: "greater", label: "is greater than", needsValue: true },
  { id: "greaterOrEqual", label: "is at least", needsValue: true },
  { id: "less", label: "is less than", needsValue: true },
  { id: "lessOrEqual", label: "is at most", needsValue: true },
  { id: "empty", label: "is empty or missing", needsValue: false },
  { id: "notEmpty", label: "has a value", needsValue: false },
  { id: "contains", label: "contains text", needsValue: true },
  { id: "startsWith", label: "starts with", needsValue: true },
  { id: "endsWith", label: "ends with", needsValue: true },
  { id: "oneOf", label: "is one of", needsValue: true, hint: "Separate values with commas" },
  { id: "matches", label: "matches pattern (regex)", needsValue: true },
];

const comparison: Partial<Record<ConditionOperator, string>> = {
  equals: "=", notEquals: "!=", greater: ">", greaterOrEqual: ">=", less: "<", lessOrEqual: "<=",
};
const textFunctions: Partial<Record<ConditionOperator, string>> = {
  contains: "contains", startsWith: "startsWith", endsWith: "endsWith", matches: "matches",
};
const focusExpressions = new Set([".", "..", "current()", "position()", "last()", "current-group()", "current-grouping-key()",
  "current-element()", "parent-item()"]);
const numberPattern = /^-?(?:\d+|\d*\.\d+)(?:[eE][+-]?\d+)?$/;
const quoted = (text: string) => /^"(?:\\[\s\S]|[^"\\])*"$/.test(text) || /^'[^']*'$/.test(text);
const reference = (text: string) => /^\$\{[^{}]+\}$/.test(text);
const functionCallPattern = /^(?:custom:)?[A-Za-z_][\w:-]*\([\s\S]*\)$/;
// Paths from the loop focus, e.g. ./sku, ../id or current()/sku, as the loop rows write them.
const focusPathPattern = /^(?:\.\.?|current\(\)|current-element\(\)|parent-item\(\))(?:\/[\p{L}\p{M}\p{So}\u200d_@][\p{L}\p{M}\p{So}\u200d\p{N}_.@:-]*)+$/u;
const keepAsWritten = (text: string) => reference(text) || focusExpressions.has(text) || focusPathPattern.test(text) || functionCallPattern.test(text);
const stringTypes = /^(?:xs[d]?:)?(?:string|text|normalizedstring|token|date|datetime|time|anyuri|id|idref|nmtoken|language|name|ncname|qname)$/i;

/** Turn a picked or typed data path into a `${path}` reference. */
export function fieldExpression(raw: string): string {
  const text = String(raw ?? "").trim();
  if (!text) return "";
  if (keepAsWritten(text)) return text;
  if (/^[\p{L}\p{So}_][\p{L}\p{M}\p{So}\u200d\p{N}_.@#:[\]-]*$/u.test(text)) return "${" + text + "}";
  return text;
}

/**
 * The expression for a value slot. Data references, numbers, booleans,
 * quoted literals and function calls are kept as written; a known data path
 * becomes a reference and any other text becomes a quoted string literal.
 * A number typed for a text target is quoted too, because the engine checks
 * literal types against the target field.
 */
export function slotExpression(raw: string, options: { paths?: string[]; type?: string } = {}): string {
  const text = String(raw ?? "").trim();
  if (!text) return "";
  if (keepAsWritten(text) || quoted(text)) return text;
  if ((options.paths || []).includes(text)) return "${" + text + "}";
  if (/^(?:true|false|null)$/.test(text) && !(options.type && stringTypes.test(options.type))) return text;
  if (numberPattern.test(text) && !(options.type && stringTypes.test(options.type))) return text;
  if (/^[[{]/.test(text)) {
    try { JSON.parse(text); return text; } catch { /* Not JSON: keep as text. */ }
  }
  return JSON.stringify(String(raw).trim());
}

/** A comparison value: numbers and booleans stay unquoted so data compares by value. */
export function comparisonValue(raw: string, paths: string[] = []): string {
  const text = String(raw ?? "").trim();
  if (!text) return '""';
  if (keepAsWritten(text) || quoted(text)) return text;
  if (paths.includes(text)) return "${" + text + "}";
  if (numberPattern.test(text) || /^(?:true|false|null)$/.test(text)) return text;
  return JSON.stringify(text);
}

export function conditionPartExpression(part: ConditionPart, paths: string[] = []): string {
  const field = fieldExpression(part.field);
  if (!field) return "";
  const operator = part.operator;
  if (operator === "empty") return `empty(${field})`;
  if (operator === "notEmpty") return `exists(${field})`;
  if (operator === "oneOf") {
    const values = splitList(part.value).map(value => `${field} = ${comparisonValue(value, paths)}`);
    if (!values.length) return `${field} = ""`;
    return values.length === 1 ? values[0] : `(${values.join(" or ")})`;
  }
  const textFunction = textFunctions[operator];
  if (textFunction) {
    const value = String(part.value ?? "").trim();
    const argument = reference(value) || quoted(value) || paths.includes(value) ? comparisonValue(value, paths) : JSON.stringify(value);
    return `${textFunction}(${field}, ${argument})`;
  }
  return `${field} ${comparison[operator] || "="} ${comparisonValue(part.value, paths)}`;
}

/** Build the condition text. Parts of an `or` group inside `and` are kept in parentheses. */
export function conditionExpression(condition: GuidedCondition, paths: string[] = []): string {
  const parts = condition.parts.map(part => conditionPartExpression(part, paths)).filter(Boolean);
  if (parts.length <= 1) return parts[0] || "";
  return parts.join(` ${condition.join} `);
}

/** Split a comma-separated list while keeping quoted commas and references intact. */
export function splitList(text: string): string[] {
  const output: string[] = [];
  let current = "", quote = "", depth = 0, escaped = false;
  for (const character of String(text ?? "")) {
    if (quote) {
      current += character;
      if (escaped) escaped = false;
      else if (character === "\\" && quote === "\"") escaped = true;
      else if (character === quote) quote = "";
      continue;
    }
    // The apostrophe of O'Brien is part of the value; a quote opens one only at its start or inside brackets.
    if ((character === "\"" || character === "'") && (depth > 0 || !current.trim())) { quote = character; current += character; continue; }
    if ("({[".includes(character)) depth += 1;
    if (")}]".includes(character)) depth -= 1;
    if (character === "," && depth === 0) { if (current.trim()) output.push(current.trim()); current = ""; continue; }
    current += character;
  }
  if (current.trim()) output.push(current.trim());
  return output;
}

/** Split text on a top-level keyword or comma, ignoring quotes, references and brackets. */
function splitTopLevel(text: string, separator: RegExp): string[] {
  const parts: string[] = [];
  let start = 0, depth = 0, quote = "", inReference = false;
  for (let index = 0; index < text.length; index += 1) {
    const character = text[index];
    if (quote) { if (character === "\\") index += 1; else if (character === quote) quote = ""; continue; }
    if (inReference) { if (character === "}") inReference = false; continue; }
    if (character === "\"" || character === "'") { quote = character; continue; }
    if (text.startsWith("${", index)) { inReference = true; index += 1; continue; }
    if ("([{".includes(character)) { depth += 1; continue; }
    if (")]}".includes(character)) { depth -= 1; continue; }
    if (depth === 0) {
      const match = separator.exec(text.slice(index));
      if (match && match.index === 0 && (index === 0 || /\s/.test(text[index - 1]) || match[0].trim() === ",")) {
        parts.push(text.slice(start, index));
        start = index + match[0].length;
        index = start - 1;
      }
    }
  }
  parts.push(text.slice(start));
  return parts.map(part => part.trim());
}

function unquote(text: string): string {
  if (/^"(?:\\[\s\S]|[^"\\])*"$/.test(text)) { try { return JSON.parse(text); } catch { return text.slice(1, -1); } }
  if (/^'[^']*'$/.test(text)) return text.slice(1, -1);
  return text;
}
// Quoted text loses its quotes only when it reads back as the same text, not as a number, reference, field or function.
const valueText = (text: string, paths: string[]) => {
  if (!quoted(text)) return text;
  const inner = unquote(text);
  return comparisonValue(inner, paths) === JSON.stringify(inner) ? inner : text;
};
const barePath = (text: string) => (reference(text) ? text.slice(2, -1) : text);
/** A name with a space or slash keeps its ${...}: without it, it would not read back as a field. */
const fieldText = (text: string) => (fieldExpression(barePath(text)) === text ? barePath(text) : text);
const listItem = (value: string) => !quoted(value) && !reference(value) && /[,"'()[\]{}]/.test(value) ? JSON.stringify(value) : value;
const isField = (text: string) => reference(text) || focusPathPattern.test(text);

function parsePart(text: string, paths: string[]): ConditionPart | null {
  const value = text.trim();
  const call = value.match(/^(empty|exists|contains|startsWith|endsWith|matches)\((.*)\)$/s);
  if (call) {
    const args = splitTopLevel(call[2], /^,/);
    if (!isField(args[0] || "")) return null;
    if (call[1] === "empty" || call[1] === "exists") return args.length === 1 ? { field: fieldText(args[0]), operator: call[1] === "empty" ? "empty" : "notEmpty", value: "" } : null;
    if (args.length !== 2) return null;
    return { field: fieldText(args[0]), operator: call[1] as ConditionOperator, value: valueText(args[1], paths) };
  }
  if (value.startsWith("(") && value.endsWith(")")) {
    const inner = splitTopLevel(value.slice(1, -1), /^or\s/i);
    const parsed = inner.map(part => parsePart(part, paths));
    if (parsed.length > 1 && parsed.every(part => part?.operator === "equals" && part.field === parsed[0]!.field)) {
      return { field: parsed[0]!.field, operator: "oneOf", value: parsed.map(part => listItem(part!.value)).join(", ") };
    }
    return null;
  }
  const match = value.match(/^(\$\{[^{}]+\}|(?:\.\.?|current\(\))(?:\/[\p{L}\p{M}\p{So}\u200d_@][\p{L}\p{M}\p{So}\u200d\p{N}_.@:-]*)+)\s*(!=|>=|<=|==|=|>|<)\s*(.+)$/su);
  if (!match) return null;
  const right = match[3].trim();
  if (!(quoted(right) || isField(right) || numberPattern.test(right) || /^(?:true|false|null)$/.test(right))) return null;
  const operator = ({ "=": "equals", "==": "equals", "!=": "notEquals", ">": "greater", ">=": "greaterOrEqual", "<": "less", "<=": "lessOrEqual" } as const)[match[2] as "="];
  return { field: fieldText(match[1]), operator, value: valueText(match[3].trim(), paths) };
}

/** Re-open a condition in the guided builder. Returns null for custom expressions. `paths` are the fields a value could be mistaken for. */
export function parseCondition(text: string, paths: string[] = []): GuidedCondition | null {
  const value = String(text ?? "").trim();
  if (!value) return { parts: [{ field: "", operator: "equals", value: "" }], join: "and" };
  for (const join of ["and", "or"] as const) {
    const parts = splitTopLevel(value, join === "and" ? /^and\s/i : /^or\s/i);
    if (parts.length > 1) {
      const parsed = parts.map(part => parsePart(part, paths));
      return parsed.every(Boolean) ? { parts: parsed as ConditionPart[], join } : null;
    }
  }
  const part = parsePart(value, paths);
  return part ? { parts: [part], join: "and" } : null;
}

const cleared = { select: undefined, constant: undefined, condition: undefined, whens: undefined, otherwise: undefined,
  groupBy: undefined, duplicateOf: undefined } as const;

/** "Only if": the value is written when the condition is true; otherwise the field is omitted. */
export function ifRule(condition: string, value: string, previous: any = {}) {
  const base = previous && typeof previous === "object" ? previous : {};
  return { ...base, ...cleared, $rule: "if", operator: "if", condition, source: value };
}

/** "Choose between values": the first true branch wins; Otherwise is optional. */
export function chooseRule(branches: Branch[], otherwise: string | undefined, previous: any = {}) {
  const base = previous && typeof previous === "object" ? previous : {};
  const whens = branches.map(branch => ({ condition: branch.condition, source: branch.value }));
  return { ...base, ...cleared, $rule: "choose", operator: "choose", whens, source: JSON.stringify(whens),
    ...(otherwise !== undefined && otherwise !== "" ? { otherwise } : {}) };
}

export function loopRule(kind: "for-each" | "for-each-group", source: string, options: { groupBy?: string; sortBy?: string; sortOrder?: string } = {}, previous: any = {}) {
  const base = previous && typeof previous === "object" ? previous : {};
  return { ...base, ...cleared, $rule: kind, operator: kind, source, select: source,
    ...(kind === "for-each-group" ? { groupBy: options.groupBy || "" } : {}),
    sortBy: options.sortBy?.trim() || undefined, sortOrder: options.sortBy?.trim() ? options.sortOrder || "ascending" : undefined };
}

/** A grouping key or sort key relative to the repeating source, as the loop row expects. */
export function relativeKey(source: string, field: string): string {
  const base = barePath(String(source ?? "").trim());
  const path = barePath(String(field ?? "").trim());
  if (!path) return "";
  return base && path.startsWith(base + ".") ? path.slice(base.length + 1) : path;
}

/** Parameters from a catalog signature such as `substring(value, start, length?)`. */
export function functionParameters(signature: string): FunctionParameter[] {
  const inner = signature.slice(signature.indexOf("(") + 1, signature.lastIndexOf(")"));
  return splitTopLevel(inner, /^,/).filter(Boolean).map(name => {
    const variadic = /^(?:…|\.\.\.)/.test(name);
    const clean = name.replace(/^(?:…|\.\.\.)/, "").replace(/\?$/, "").trim();
    return { name: clean, optional: name.endsWith("?") || variadic, variadic };
  });
}

/** Default arguments taken from a catalog template such as `substring($value, 1, 10)`. */
export function functionDefaults(template: string): string[] {
  const open = template.indexOf("(");
  if (open < 0 || !template.endsWith(")")) return [];
  const inner = template.slice(open + 1, -1);
  return inner.trim() ? splitTopLevel(inner, /^,/).map(argument => argument === "$value" ? "" : argument) : [];
}

/** Build `name(arg, …)`, dropping trailing empty optional arguments. */
export function functionCall(name: string, args: string[], parameters: FunctionParameter[] = []): string {
  const values = args.map(argument => String(argument ?? "").trim());
  while (values.length && !values[values.length - 1] && (parameters[values.length - 1]?.optional ?? true)) values.pop();
  return `${name}(${values.map(value => value || '""').join(", ")})`;
}

/** Missing required arguments, by parameter name. */
export function missingArguments(args: string[], parameters: FunctionParameter[]): string[] {
  return parameters.filter((parameter, index) => !parameter.optional && !String(args[index] ?? "").trim()).map(parameter => parameter.name);
}

/** A short, plain-language description of a mapping for the assistant header. */
export function describeMapping(rule: any): string {
  if (rule === undefined || rule === null || rule === "") return "Not mapped";
  if (typeof rule !== "object") return `Value: ${typeof rule === "string" ? rule : JSON.stringify(rule)}`;
  if ("constant" in rule && rule.constant !== undefined) return `Fixed value: ${JSON.stringify(rule.constant)}`;
  const statement = rule.$rule || rule.operator;
  const source = rule.select || rule.source || "";
  if (statement === "if") return `Only if ${rule.condition || "…"} → ${source || "…"}`;
  if (statement === "choose" || statement === "when-otherwise") {
    const count = Array.isArray(rule.whens) ? rule.whens.length : 1;
    return `Choose between ${count} condition${count === 1 ? "" : "s"}${rule.otherwise !== undefined && rule.otherwise !== "" ? " and an Otherwise value" : ""}`;
  }
  if (statement === "for-each") return `Repeat for each ${source || "…"}${rule.sortBy ? `, sorted by ${rule.sortBy}` : ""}`;
  if (statement === "for-each-group") return `Group ${source || "…"} by ${rule.groupBy || "…"}`;
  if (statement === "copy-of") return `Copy ${source}`;
  return source ? `Value: ${source}` : "Not mapped";
}

/** Rule-shaped value for a quick preview against sample data. */
export function previewRule(change: { kind: string; value?: any }, targetType = "any") {
  const base = { target: "value", targetType, functions: [], enabled: true };
  if (change.kind === "constant") return { ...base, constant: change.value };
  if (change.kind === "rule") {
    const { $rule, ...rule } = change.value || {};
    const operator = $rule || rule.operator;
    // A loop preview has no child mappings, so list each item's position or each group's key.
    const item = operator === "for-each-group" ? { itemExpression: "current-grouping-key()" } : operator === "for-each" ? { itemExpression: "position()" } : {};
    // The preview always writes to "value": the rule being edited may still carry its real target and children.
    const { target: _target, targetType: _targetType, mapChildren: _mapChildren, ...fields } = rule;
    return { ...base, ...Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined)), operator, ...item };
  }
  return { ...base, source: change.value };
}
