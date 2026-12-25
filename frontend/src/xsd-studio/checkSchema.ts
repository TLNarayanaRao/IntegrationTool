import type { Problem } from "./model";

export type Asset = { id: string; name: string; content: string; source_path?: string; sample?: boolean };
export type CheckResult = { problems: Problem[]; documentProblems: Problem[]; documentValid: boolean | null };

/** Ask the Studio server for the full check. Undefined means that it is not available, so only the checks in this window apply. */
export async function checkSchema(content: string, asset: { id?: string; name: string; source_path?: string }, assets: Asset[], instance?: string, signal?: AbortSignal): Promise<CheckResult | undefined> {
  // Other files matter only when this schema refers to them.
  const linked = content.trimStart().startsWith("<") ? /<(?:[\w.-]+:)?(?:import|include|redefine|override)\b/.test(content) : /"\$ref"\s*:\s*"[^#"]/.test(content);
  const documents = linked ? assets.filter(item => item.id !== asset.id && !item.sample).slice(0, 512).map(item => [item.source_path || item.name, item.content]) : [];
  let response: Response;
  try {
    response = await fetch("/api/schemas/check", { method: "POST", headers: { "Content-Type": "application/json" }, signal,
      body: JSON.stringify({ content, name: asset.source_path || asset.name, documents, ...(instance === undefined ? {} : { instance }) }) });
  } catch (error) {
    if (signal?.aborted) throw error;
    return undefined;
  }
  if ([404, 405].includes(response.status) || response.status >= 500) return undefined;
  const result = await response.json().catch(() => ({}));
  if (!response.ok) return { problems: [{ message: typeof result.detail === "string" ? result.detail : "This schema could not be checked." }], documentProblems: [], documentValid: null };
  return result as CheckResult;
}
