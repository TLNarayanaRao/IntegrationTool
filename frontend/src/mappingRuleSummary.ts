/** One mapping rule in words, for the rule list of Map & Test. Import-free so tests can load it. */

const text = (value: unknown) => typeof value === "string" ? value : value === undefined || value === null ? "" : JSON.stringify(value);

function branches(rule: any): any[] {
  if (Array.isArray(rule.whens) && rule.whens.length) return rule.whens;
  try {
    const saved = JSON.parse(rule.source || "[]");
    return Array.isArray(saved) ? saved : [];
  } catch { return []; }
}

export function mappingRuleSummary(rule: any): { source: string; detail: string } {
  const operator = String(rule.operator || rule.$rule || "");
  const source = "constant" in rule && rule.constant !== undefined ? JSON.stringify(rule.constant) : text(rule.select || rule.source);
  const otherwise = rule.otherwise === undefined || rule.otherwise === "" ? [] : [`otherwise → ${text(rule.otherwise)}`];
  let shown = source || "No source";
  if (operator === "choose") {
    const lines = branches(rule).map(item => `when ${text(item?.condition) || "…"} → ${text(item?.source) || "empty"}`);
    if (lines.length) shown = [...lines, ...otherwise].join("\n");
  } else if (operator === "if" || operator === "when-otherwise") {
    shown = [`if ${text(rule.condition) || "…"} → ${source || "empty"}`, ...(operator === "if" ? [] : otherwise)].join("\n");
  }
  const loop = operator === "for-each" || operator === "for-each-group";
  const functions = (Array.isArray(rule.functions) ? rule.functions : []).map((item: any) => typeof item === "string" ? item : item?.name);
  const detail = [[operator, ...functions].filter(Boolean).join(" → ") || "Direct mapping",
    operator === "for-each-group" && rule.groupBy && `grouped by ${rule.groupBy}`,
    loop && rule.sortBy && `sorted by ${rule.sortBy}${rule.sortOrder === "descending" ? ", descending" : ""}`,
    loop && rule.itemExpression && `each item: ${rule.itemExpression}`,
  ].filter(Boolean).join(" · ");
  return { source: shown, detail };
}
