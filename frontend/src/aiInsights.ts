// AI Build project insights (backend/app/ai_insights.py): explain, trace, impact, estimate, fix, document.
// Pure helpers only, so they can be tested without a browser.

export type InsightTab = "explain" | "criteria" | "impact" | "estimate" | "fix" | "document";

export const INSIGHT_TABS: { id: InsightTab; label: string; hint: string }[] = [
  { id: "explain", label: "Explain", hint: "A plain-English walkthrough of every task, branch and error path." },
  { id: "criteria", label: "Acceptance criteria", hint: "Criteria from the requirement, traced to activities and tests." },
  { id: "impact", label: "Change impact", hint: "Everything that reads or writes a field before you change it." },
  { id: "estimate", label: "Volume & latency", hint: "Runs, connector calls and latency per starter task." },
  { id: "fix", label: "Fix a failed run", hint: "Likely causes and fixes from a fault message or the latest run logs." },
  { id: "document", label: "Design document", hint: "A Markdown design document with no credential or property values." },
];

export type ExplainedTask = { name: string; kind: string; trigger: string; steps: string[]; branches: string[]; errorHandling: string[]; systems: string[] };
export type Explanation = { summary: string; tasks: ExplainedTask[]; connections: { name: string; type: string }[]; properties: string[]; tests: Record<string, number>; markdown: string };
export type Criterion = { id: string; criterion: string; status: "tested" | "designed" | "missing"; activities: string[]; tests: string[] };
export type CriteriaResult = { criteria: Criterion[]; totals: Record<"tested" | "designed" | "missing", number>; summary: string };
export type ImpactRow = { task: string | null; activity: string; kind: string; where: string; text: string };
export type ImpactResult = { field: string; references: ImpactRow[]; tests: string[]; tasks: string[]; kinds: string[]; risk: "high" | "medium" | "none"; summary: string; advice: string[] };
export type EstimateFlow = { task: string; trigger: string; runsPerDay: number | null; basis: string; activitiesPerRun: number; connectorCallsPerRun: number; connectorCallsPerDay: number | null; typicalLatencyMs: number; worstCaseLatencyMs: number; connectors: string[] };
export type EstimateResult = { flows: EstimateFlow[]; messagesPerDay: number; notes: string[] };
export type FixSuggestion = { id: string; cause: string; steps: string[]; transient: boolean; activity?: string };
export type FixResult = { suggestions: FixSuggestion[]; summary: string; activity: string | null; faultTypes?: string[]; errorsAnalysed?: number };
export type DesignDocument = { markdown: string; filename: string };

export const insightEndpoint: Record<InsightTab, string> = {
  explain: "/api/ai/insights/explain", criteria: "/api/ai/insights/criteria", impact: "/api/ai/insights/impact",
  estimate: "/api/ai/insights/estimate", fix: "/api/ai/insights/fix", document: "/api/ai/insights/document",
};

export type InsightInputs = { requirement?: string; field?: string; messagesPerDay?: number; fault?: string; useRecentLogs?: boolean; environment?: string };

/** Request body for one insight. The open project is sent as edited; a saved id lets the server read recent logs. */
export function insightRequestBody(tab: InsightTab, project: unknown, projectId: string | undefined, inputs: InsightInputs): Record<string, unknown> {
  const body: Record<string, unknown> = { project, project_id: projectId || undefined };
  if (tab === "criteria" || tab === "document") body.requirement = (inputs.requirement ?? "").slice(0, 20000);
  if (tab === "impact") body.field = (inputs.field ?? "").trim();
  if (tab === "estimate" || tab === "document") body.messages_per_day = clampVolume(inputs.messagesPerDay);
  if (tab === "fix") {
    body.fault = (inputs.fault ?? "").slice(0, 50000);
    body.use_recent_logs = !!inputs.useRecentLogs && !!projectId;
    body.environment = inputs.environment || "local";
  }
  return body;
}

export function clampVolume(value: number | undefined): number {
  if (value === undefined || !Number.isFinite(value)) return 10000;
  return Math.min(1_000_000_000, Math.max(0, Math.round(value)));
}

/** Why an insight cannot run yet, or "" when it can. */
export function insightBlocker(tab: InsightTab, inputs: InsightInputs, hasProject: boolean, hasSavedProject: boolean): string {
  if (!hasProject) return "Open a project first.";
  if (tab === "criteria" && (inputs.requirement ?? "").trim().length < 3) return "Type or paste the requirement in AI Build to trace it.";
  if (tab === "impact" && !/^[\w@$-]+(?:[./][\w@$-]+)*$/.test((inputs.field ?? "").trim())) return "Name a field such as customerId or customer.address.city.";
  if (tab === "fix" && !(inputs.fault ?? "").trim() && !(inputs.useRecentLogs && hasSavedProject)) {
    return hasSavedProject ? "Paste a fault message or use the latest run logs." : "Paste a fault message (save the project to use its run logs).";
  }
  return "";
}

export const criterionLabel: Record<Criterion["status"], string> = { tested: "Tested", designed: "Designed, not tested", missing: "Missing" };

export function formatLatency(ms: number): string {
  if (!Number.isFinite(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)} s`;
  return `${(ms / 60000).toFixed(1)} min`;
}

export function formatCount(value: number | null): string {
  return value === null || value === undefined ? "on demand" : value.toLocaleString("en-US");
}

/** File name safe on every desktop OS, always ending in .md. */
export function documentFileName(name: string | undefined): string {
  const base = (name || "integration").replace(/\.md$/i, "").replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "integration";
  return `${base}.md`;
}
