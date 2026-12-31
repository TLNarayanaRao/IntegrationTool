/** The names a loop declares for the activities inside it, as the runtime sets them. */
export function loopVariableNames(group: { id?: string; type?: unknown; config?: Record<string, any> }): string[] {
  const config = group.config || {}, type = String(group.type || ""), text = (value: unknown) => typeof value === "string" ? value.trim() : "";
  const collection = ["iterate", "for_each", "parallel_for_each"].includes(type);
  return [...new Set([
    ...(collection || ["while", "repeat", "repeat_on_error"].includes(type) ? [text(config.indexVariable) || "index", "currentIndex"] : []),
    ...(collection ? [text(config.currentElementName) || text(config.itemVariable) || "currentElement", "currentElement"] : []),
    ...(config.accumulateOutput ? [text(config.accumulatorVariable) || `${group.id || ""}Results`] : []),
    ...(Array.isArray(config.localVariables) ? config.localVariables.map((item: any) => text(item) || text(item?.name)).filter(Boolean) : []),
  ])];
}
