// What a mapping field offers while a function name is typed: any part of the name, in any case.
import { mapperFunctionCatalog } from "./mapper-functions";
import { functionRank, openXPath, propertyArgument, unquotedText, xpathSuggestions } from "./xpathPalette";

export type FunctionOption = { label: string; insert: string; needsArguments?: boolean };
export type SuggestionSources = { functions?: Array<{ name: string; parameters?: string[] }>; properties?: string[] };

const xpathCalls = [
  { name: "xpath2", label: "xpath2(expression, xmlSource?) · XPath 2.0", insert: 'xpath2("")', needsArguments: true },
  { name: "xpath1", label: "xpath1(expression, xmlSource?) · XPath 1.0", insert: 'xpath1("")', needsArguments: true },
];

/** Names that start with the typed text come first, then a word of the name, then any other place. */
export function functionSuggestions(prefix: string, { functions = [], properties = [] }: SuggestionSources = {}): FunctionOption[] {
  // Inside xpath2("…") and getMinaProperty('…') only XPath functions and property names have a meaning.
  if (propertyArgument(prefix) !== undefined || openXPath(prefix)) return xpathSuggestions(prefix, properties);
  const token = prefix.match(/[\w:-]+$/)?.[0] || "";
  if (!token || /^-?\d*$/.test(token) || /["']|\$\{?[^}]*$/.test(unquotedText(prefix))) return [];
  const ranked: Array<{ rank: number; option: FunctionOption }> = [];
  const add = (name: string, option: FunctionOption, later = 0) => {
    const rank = functionRank(name, token);
    if (rank >= 0) ranked.push({ rank: rank + later, option });
  };
  for (const fn of functions) {
    const parameters = fn.parameters || [];
    add(`custom:${fn.name}`, { label: `custom:${fn.name}(${parameters.join(", ")}) · Project function`,
      insert: `custom:${fn.name}(${parameters.map(name => "$" + name).join(", ")})`, needsArguments: parameters.length > 0 });
  }
  for (const { name, ...option } of xpathCalls) add(name, option);
  for (const fn of mapperFunctionCatalog) add(fn.name, { label: fn.signature, insert: fn.template, needsArguments: fn.template.includes("$value") });
  for (const option of xpathSuggestions(prefix, properties)) add(option.name, { label: option.label, insert: option.insert, needsArguments: option.needsArguments });
  if (token.length > 1) for (const name of properties) add(name, { label: `Property · ${name}`, insert: "${properties." + name + "}" }, 0.5);
  return ranked.sort((left, right) => left.rank - right.rank).map(item => item.option);
}

/** Where the first argument goes in an inserted call: the text to select, counted from the start of the call. */
export function argumentSelection(insert: string): [number, number] | undefined {
  const placeholder = /(?<![\w"'])\$[A-Za-z_]\w*/.exec(insert);
  if (placeholder) return [placeholder.index, placeholder.index + placeholder[0].length];
  const quotes = /\((""|'')\)/.exec(insert);
  if (quotes) return [quotes.index + 2, quotes.index + 2];
  const empty = insert.lastIndexOf("()");
  return empty < 0 ? undefined : [empty + 1, empty + 1];
}
