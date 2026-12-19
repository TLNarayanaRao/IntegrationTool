/** Pure helpers for Mapper Studio editor features. Kept import-free so tests can load them directly. */

export type TrialRequest = { error: string } | { body: Record<string, unknown> };

/** Build a /api/mapper/test request that evaluates one built-in function with JSON argument values. */
export function builtInTrialRequest(name: string, argumentsText: string, lookupTables?: unknown): TrialRequest {
  let values: unknown;
  try { values = JSON.parse(argumentsText); }
  catch { return { error: "Enter a valid JSON array of argument values, for example [\"text\", 2]." }; }
  if (!Array.isArray(values)) return { error: "Enter the argument values as a JSON array in signature order." };
  if (values.length > 32) return { error: "Enter at most 32 argument values." };
  if (!/^[A-Za-z][\w-]*$/.test(name)) return { error: "This function cannot be evaluated here." };
  // Arguments are passed as sample input so every JSON type reaches the function unchanged.
  const source = `${name}(${values.map((_, index) => "${input[" + (index + 1) + "]}").join(", ")})`;
  const options: Record<string, unknown> = { nullPolicy: "keep" };
  if (lookupTables && typeof lookupTables === "object") options.lookupTables = lookupTables;
  return { body: { inputJson: JSON.stringify(values), mappings: [{ target: "result", source }], options } };
}

/** Extract the evaluated function result from a /api/mapper/test response. */
export function trialResult(response: { output?: unknown; outputText?: unknown }): string {
  const output = response?.output;
  if (output && typeof output === "object" && !Array.isArray(output) && "result" in output)
    return JSON.stringify((output as Record<string, unknown>).result, null, 2);
  if (output && typeof output === "object" && !Array.isArray(output) && !Object.keys(output).length) return "null";
  return typeof response?.outputText === "string" ? response.outputText : JSON.stringify(output ?? null, null, 2);
}

/** Summarize unmapped required targets for the Studio coverage banner. */
export function requiredCoverageSummary(missing: readonly { path: string }[], requiredCount: number, shown = 5) {
  if (!requiredCount) return { complete: true, text: "", hidden: 0, paths: [] as string[] };
  if (!missing.length) return { complete: true, text: `All ${requiredCount} required target field${requiredCount === 1 ? " is" : "s are"} mapped.`, hidden: 0, paths: [] as string[] };
  const paths = missing.slice(0, shown).map(item => item.path);
  return {
    complete: false,
    text: `${missing.length} required target${missing.length === 1 ? " is" : "s are"} not mapped`,
    hidden: Math.max(0, missing.length - shown),
    paths,
  };
}
