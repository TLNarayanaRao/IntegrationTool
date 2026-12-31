// Pure state helpers for AI Build's "Explain my understanding" step.
// AIUnderstandingPanel.tsx renders these; keep this file free of React and DOM access.

export type EndpointDetails = Partial<Record<"topic" | "queue" | "subscription" | "table" | "bucket" | "index" | "collection" | "path" | "url" | "method", string>>;
export type UnderstoodEndpoint = { system: string; label?: string; role?: string; kind?: string; inbound?: boolean; details: EndpointDetails };
export type TriggerType = "listener" | "event" | "schedule" | "file" | "manual";
export type UnderstoodTrigger = { type: TriggerType; cron?: string; intervalSeconds?: number; description?: string };
export type RuleOp = "=" | "!=" | ">" | ">=" | "<" | "<=" | "in" | "not in" | "exists" | "not exists" | "contains" | "not contains";
export type UnderstoodRule = { kind: "filter" | "validate"; field: string; op: RuleOp; value: unknown };
export type UnderstoodMapping = { source: string; target: string; transform: string | null };
export type UnderstoodRetry = { count: number; intervalSeconds?: number | null; backoff?: string | null; on: string[]; notOn: string[] } | null;
export type OpenQuestion = { id: string; question: string; suggestions: string[] };
export type ErrorAction = "dead_letter" | "email" | "alert" | "log" | "file";
export type Understanding = {
  requirement: string;
  sources: UnderstoodEndpoint[];
  destinations: UnderstoodEndpoint[];
  trigger: UnderstoodTrigger;
  rules: UnderstoodRule[];
  routes: unknown[];
  retry: UnderstoodRetry;
  onError: ErrorAction[];
  errorDetails: { deadLetter?: string; email?: string; path?: string };
  mappings: UnderstoodMapping[];
  transformation?: { requested: boolean; keyword: string; formatOnly: boolean; document: "workbook" | "schema" | "file" | null } | null;
  operations: string[];
  assumptions: string[];
  openQuestions: OpenQuestion[];
  corrections?: { from: string; to: string }[];
  refinements?: string[];
  confidence?: number;
  provider?: string;
  [key: string]: unknown;
};
export type SystemOption = { id: string; label: string; kind: string };
export type SampleCase = { name: string; expected: string; document: unknown };
/** What the attached workbook and schemas contribute to the build. */
export type FileMapping = {
  /** Fields of the source schema, offered when correcting a rule. */
  sourceFields?: string[];
  files: string[]; error?: string; workbooks?: string[]; mapped?: boolean; automatic?: boolean;
  rows?: { source: string; target: string; rule: string }[]; total?: number;
  workbookRules?: Record<string, number>; findings?: string[]; notes?: string[];
};
export type UnderstandResponse = {
  mapping?: FileMapping | null;
  understanding: Understanding; summary: string; compiledRequirement: string; buildNotes: string[];
  samples: { cases: SampleCase[] }; systems: SystemOption[]; ready: boolean;
  changes?: string[]; proposal?: unknown; impact?: { added: string[]; removed: string[]; changed: string[]; unchanged: number };
  rebuildSkipped?: string;
};
export type RequirementTemplate = { id: string; category: string; title: string; requirement: string; summary: string };

export const RULE_OPERATORS: RuleOp[] = ["=", "!=", ">", ">=", "<", "<=", "in", "not in", "contains", "not contains", "exists", "not exists"];
export const ERROR_ACTIONS: { id: ErrorAction; label: string }[] = [
  { id: "dead_letter", label: "Dead-letter the message" }, { id: "email", label: "Email" },
  { id: "alert", label: "Alert webhook" }, { id: "log", label: "Log" }, { id: "file", label: "Write to a failure folder" },
];
export const TRIGGERS: { id: TriggerType; label: string }[] = [
  { id: "event", label: "Event or message arrives" }, { id: "listener", label: "Hosted endpoint is called" },
  { id: "schedule", label: "Schedule" }, { id: "file", label: "File arrives" }, { id: "manual", label: "Manual" },
];
const CRON_LIMITS = [[0, 59], [0, 23], [1, 31], [1, 12], [0, 6]];
const cronFieldIsValid = (field: string, [low, high]: number[]) => field.split(",").every(part => {
  const match = /^(?:\*|(\d+)(?:-(\d+))?)(?:\/(\d+))?$/.exec(part);
  if (!match || match[3] !== undefined && Number(match[3]) < 1) return false;
  const start = Number(match[1] ?? low), end = Number(match[2] ?? match[1] ?? high);
  return start >= low && end <= high && start <= end;
});

/** A five-field cron expression with values the scheduler accepts: minute hour day-of-month month day-of-week (0-6). */
export function cronIsValid(cron: string): boolean {
  const parts = cron.trim().split(/\s+/);
  return parts.length === 5 && parts.every((part, index) => cronFieldIsValid(part, CRON_LIMITS[index]));
}

export function valueText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map(valueText).join(", ");
  return String(value);
}

/** Parse what the user typed into a rule value: numbers stay numbers, "a, b" becomes a list for in / not in. */
export function parseRuleValue(op: RuleOp, text: string): unknown {
  if (op === "exists" || op === "not exists") return null;
  const one = (raw: string): unknown => {
    const item = raw.trim();
    if (/^-?\d+(\.\d+)?$/.test(item) && !/^-?0\d/.test(item)
      // An account number longer than a number can hold stays text instead of being rounded.
      && (Number.isSafeInteger(Number(item)) || item.includes(".") && item.replace(/\D/g, "").length <= 15)) return Number(item);
    if (item === "true" || item === "false") return item === "true";
    return /^(["']).*\1$/s.test(item) && item.length > 1 ? item.slice(1, -1) : item;
  };
  if (op === "in" || op === "not in") return text.split(",").map(one).filter(item => item !== "");
  return one(text);
}

export function ruleLabel(rule: UnderstoodRule): string {
  const verb = rule.kind === "filter" ? "Keep when" : "Reject unless";
  const value = rule.op === "exists" || rule.op === "not exists" ? "" : ` ${valueText(rule.value)}`;
  return `${verb} ${rule.field} ${rule.op}${value}`;
}

export function endpointLabel(endpoint: UnderstoodEndpoint, systems: SystemOption[]): string {
  const name = systems.find(item => item.id === endpoint.system)?.label ?? endpoint.label ?? endpoint.system;
  const detail = Object.entries(endpoint.details ?? {}).filter(([, value]) => value).map(([key, value]) => `${key} ${value}`).join(", ");
  return detail ? `${name} (${detail})` : name;
}

export type UnderstandingEdit =
  | { type: "set-endpoint"; list: "sources" | "destinations"; index: number; endpoint: UnderstoodEndpoint }
  | { type: "add-endpoint"; list: "sources" | "destinations"; system: string }
  | { type: "remove-endpoint"; list: "sources" | "destinations"; index: number }
  | { type: "set-trigger"; trigger: UnderstoodTrigger }
  | { type: "set-rule"; index: number; rule: UnderstoodRule }
  | { type: "add-rule" }
  | { type: "remove-rule"; index: number }
  | { type: "set-mapping"; index: number; mapping: UnderstoodMapping }
  | { type: "add-mapping" }
  | { type: "remove-mapping"; index: number }
  | { type: "toggle-error"; action: ErrorAction }
  | { type: "set-error-detail"; key: "deadLetter" | "email" | "path"; value: string }
  | { type: "set-retry"; retry: UnderstoodRetry };

/** Apply one edit without mutating the original understanding. */
export function editUnderstanding(u: Understanding, edit: UnderstandingEdit): Understanding {
  const next: Understanding = { ...u };
  switch (edit.type) {
    case "set-endpoint":
      next[edit.list] = u[edit.list].map((item, index) => index === edit.index ? edit.endpoint : item);
      break;
    case "add-endpoint":
      next[edit.list] = [...u[edit.list], { system: edit.system, details: {} }];
      break;
    case "remove-endpoint":
      next[edit.list] = u[edit.list].filter((_, index) => index !== edit.index);
      break;
    case "set-trigger":
      next.trigger = { ...edit.trigger };
      if (next.trigger.type !== "schedule") { delete next.trigger.cron; delete next.trigger.intervalSeconds; }
      break;
    case "set-rule":
      next.rules = u.rules.map((item, index) => index === edit.index ? edit.rule : item);
      break;
    case "add-rule":
      next.rules = [...u.rules, { kind: "filter", field: "", op: "=", value: "" }];
      break;
    case "remove-rule":
      next.rules = u.rules.filter((_, index) => index !== edit.index);
      break;
    case "set-mapping":
      next.mappings = u.mappings.map((item, index) => index === edit.index ? edit.mapping : item);
      break;
    case "add-mapping":
      next.mappings = [...u.mappings, { source: "", target: "", transform: null }];
      break;
    case "remove-mapping":
      next.mappings = u.mappings.filter((_, index) => index !== edit.index);
      break;
    case "toggle-error":
      next.onError = u.onError.includes(edit.action) ? u.onError.filter(item => item !== edit.action) : [...u.onError, edit.action];
      break;
    case "set-error-detail":
      next.errorDetails = { ...u.errorDetails, [edit.key]: edit.value || undefined };
      break;
    case "set-retry":
      next.retry = edit.retry;
      break;
  }
  // A question answered by an edit no longer blocks the build.
  next.openQuestions = (next.openQuestions ?? []).filter(question =>
    !(question.id === "source" && next.sources.length) && !(question.id === "target" && next.destinations.length) &&
    !(question.id === "schedule" && next.trigger.type === "schedule" && !!next.trigger.cron && cronIsValid(next.trigger.cron)));
  return next;
}

/** Problems to fix before the understanding can be built. */
export function understandingProblems(u: Understanding): string[] {
  const problems: string[] = [];
  if (!u.sources.length && !u.destinations.length) problems.push("Add at least a source or a destination.");
  if (u.trigger.type === "schedule" && !u.trigger.intervalSeconds && !cronIsValid(u.trigger.cron ?? ""))
    problems.push("Enter a five-field cron expression, for example */15 * * * *.");
  u.rules.forEach((rule, index) => {
    if (!/^[A-Za-z_@][\w.@-]*$/.test(rule.field)) problems.push(`Rule ${index + 1} needs a field name such as amount or customer.id.`);
  });
  u.mappings.forEach((mapping, index) => {
    if (!mapping.source.trim() || !mapping.target.trim()) problems.push(`Mapping ${index + 1} needs a source and a target field.`);
  });
  if (u.onError.includes("email") && u.errorDetails.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(u.errorDetails.email))
    problems.push("Enter a valid failure email address.");
  return problems;
}

export function openAnswers(questions: OpenQuestion[], answers: Record<string, string>): Record<string, string> {
  return Object.fromEntries(questions.filter(question => answers[question.id]?.trim()).map(question => [question.id, answers[question.id].trim()]));
}

export function groupTemplates(templates: RequirementTemplate[]): [string, RequirementTemplate[]][] {
  const groups = new Map<string, RequirementTemplate[]>();
  for (const template of templates) groups.set(template.category, [...(groups.get(template.category) ?? []), template]);
  return [...groups.entries()];
}

/** Examples whose title, category, systems or text contain every word of the search. */
export function searchTemplates(templates: RequirementTemplate[], query: string): RequirementTemplate[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return templates.filter(item => {
    const text = `${item.title} ${item.category} ${item.summary} ${item.requirement}`.toLowerCase();
    return words.every(word => text.includes(word));
  });
}

/** One sentence that says where the field mappings come from. */
export function mappingSummary(u: Understanding, mapping?: FileMapping | null): string {
  if (mapping?.error) return "The attached files could not be used for the mapping.";
  if (mapping?.mapped) {
    const count = `${mapping.total ?? 0} ${mapping.total === 1 ? "field" : "fields"}`;
    return mapping.automatic ? `${count} matched by name between the attached schemas. Attach a mapping workbook for exact rules.`
      : `${count} mapped from ${(mapping.workbooks ?? []).join(", ") || "the attached files"}.`;
  }
  if (u.mappings.length) return "";
  if (u.transformation?.requested && !u.transformation.formatOnly)
    return `A Transformation step is added because the requirement says “${u.transformation.keyword}”. Attach a mapping workbook under Add design files, or add the fields here.`;
  return "No field mappings stated. Fields pass through.";
}

export function confidenceLabel(confidence?: number): string {
  if (confidence === undefined) return "";
  return confidence >= 0.8 ? "High confidence" : confidence >= 0.5 ? "Medium confidence" : "Low confidence";
}
