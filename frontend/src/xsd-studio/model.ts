/** What the Schema Studio shows and edits, the same for XSD and JSON Schema.
 * The source text is always the truth: every edit changes the text and nothing else. */
export type SchemaFormat = "xsd" | "json";
export type NodeKind = "element" | "attribute" | "sequence" | "choice" | "all" | "anyOf" | "type" | "simple" | "group" | "any" | "root";
export type Facets = { enum?: string[]; pattern?: string } & Partial<Record<NumericFacet, string>>;
export type NumericFacet = "length" | "minLength" | "maxLength" | "minInclusive" | "maxInclusive" | "minExclusive" | "maxExclusive"
  | "totalDigits" | "fractionDigits" | "multipleOf" | "minItems" | "maxItems";

export type NodeInfo = {
  path: string;
  kind: NodeKind;
  name: string;
  /** Value for the type list: a built-in type, "object", "any", or "#Name" for a type of this schema. */
  type: string;
  /** The type in words, also when it cannot be chosen from the list. */
  typeText: string;
  min: number;
  max: number | null;
  doc: string;
  nillable: boolean;
  value: string;
  fixed: boolean;
  facets: Facets;
  facetNames: (keyof Facets)[];
  /** Fields can be added below. */
  container: boolean;
  /** Its content comes from this shared type or element, so an edit changes every use. */
  shared: string;
  global: boolean;
  /** Only the source view can change this part. */
  locked: string;
};
export type GlobalEntry = { path: string; name: string; kind: NodeKind; group: string };
export type TypeOption = { value: string; label: string; group: string };
export type Problem = { message: string; line?: number; path?: string };
export type NodePatch = Partial<Pick<NodeInfo, "name" | "type" | "min" | "max" | "doc" | "nillable" | "value" | "fixed" | "facets" | "kind">>;
export type NewField = { name: string; type?: string; min?: number; max?: number | null; doc?: string; facets?: Facets; kind?: NodeKind };
export type Command =
  | { do: "addGlobal"; kind: "element" | "type" | "simple"; name: string }
  | { do: "add"; path: string; field: NewField; where: "inside" | "before" | "after" }
  | { do: "set"; path: string; patch: NodePatch }
  | { do: "remove" | "duplicate"; path: string }
  | { do: "move"; path: string; by: -1 | 1 }
  | { do: "moveTo"; path: string; to: string; where: "inside" | "before" | "after" }
  | { do: "makeType"; path: string }
  | { do: "namespace"; value: string };
export type Edit = { text: string; select?: string };

export interface SchemaModel {
  format: SchemaFormat;
  namespace: string;
  globals(): GlobalEntry[];
  info(path: string): NodeInfo | undefined;
  children(path: string): string[];
  types(): TypeOption[];
  /** How many places use this shared type or element. */
  usages(path: string): number;
  problems(): Problem[];
  apply(command: Command): Edit;
}

/** An edit that is not possible, explained for the person editing. */
export class SchemaEditError extends Error {}

export const NAME = /^[\p{L}_][\p{L}\p{N}._-]*$/u;
export const xmlName = (name: string) => {
  const text = name.trim().replace(/[^\p{L}\p{N}._-]+/gu, "_").replace(/^_+(?=[\p{L}])|_+$/gu, "");
  return text && !/^[\p{L}_]/u.test(text) ? "_" + text : text;
};
export function freeName(wanted: string, taken: Iterable<string>) {
  const names = new Set(taken);
  if (!names.has(wanted)) return wanted;
  const base = wanted.replace(/\d+$/, "") || wanted;
  let index = 2;
  while (names.has(base + index)) index += 1;
  return base + index;
}
export const range = (min: number, max: number | null) => `${min}..${max ?? "∞"}`;

export const textFacets: (keyof Facets)[] = ["enum", "pattern", "minLength", "maxLength", "length"];
export const numberFacets: (keyof Facets)[] = ["enum", "minInclusive", "maxInclusive", "minExclusive", "maxExclusive"];
export const facetLabels: Record<keyof Facets, string> = {
  enum: "Allowed values", pattern: "Pattern (regular expression)", length: "Exact length", minLength: "Shortest length", maxLength: "Longest length",
  minInclusive: "Smallest value", maxInclusive: "Largest value", minExclusive: "Greater than", maxExclusive: "Less than",
  totalDigits: "Total digits", fractionDigits: "Decimal places", multipleOf: "Multiple of", minItems: "Fewest items", maxItems: "Most items",
};
export const cleanFacets = (facets: Facets): Facets => Object.fromEntries(Object.entries(facets).filter(([, value]) =>
  Array.isArray(value) ? value.length : value !== undefined && value !== ""));
