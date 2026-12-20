// Pure state and presentation logic for the AI Build autonomous developer.
// The panel in AIDeveloperPanel.tsx polls /api/ai/develop/{jobId} and renders
// the timeline derived here. Keep this file free of React and DOM access.
import { aiRequestError } from "./aiRequestErrors";

export type DeveloperStepName = "plan" | "build" | "verify" | "repair" | "deliver";
export type DeveloperJobStatus = "queued" | "running" | "cancelling" | "completed" | "failed" | "cancelled";
export type DeveloperOutcome = "verified" | "partially verified" | "needs input";

export type DeveloperFailure = {
  id: string; kind: string; severity: string; fault: string; task?: string | null; activity?: string | null;
  field?: string | null; expected?: unknown; actual?: unknown; suite?: string; case?: string; mode?: string;
};
/** `pattern` and `why` explain which diagnosed failure pattern the repair applied. */
export type DeveloperRepair = { failure: string; strategy: string; change: string; pattern?: string; why?: string };
export type DeveloperConfidence = "high" | "medium" | "low";
export type LedgerEntry = {
  id: string; topic: string; statement: string; value?: unknown; confidence: DeveloperConfidence; source: string;
  task?: string | null; activity?: string | null; field?: string | null; overridable: boolean; impact?: string;
};
export type LedgerSummary = { total: number; high: number; medium: number; low: number; open: number; overridden: number;
  unusedOverrides: string[] };
export type HardeningStep = { step: string; task?: string | null; activity?: string | null; detail: string; skipped?: boolean };
export type QualityDimension = { name: string; score: number; max: number; detail: string };
export type QualityCard = { score: number; readyToDeploy: boolean; reasons: string[]; dimensions: QualityDimension[];
  coverage: { clause: string; covered: boolean; evidence: string }[] };
export type PropertyRow = { key: string; dataType: string; environments: string[] };
export type DeveloperTests = { total: number; passed: number; failed: number; complete: boolean };
export type DeveloperEvent = {
  seq: number; step: DeveloperStepName; status: string; title: string; atMs: number; iteration?: number;
  failures?: DeveloperFailure[]; repairs?: DeveloperRepair[]; tests?: DeveloperTests; outcome?: DeveloperOutcome;
};
export type DeveloperReport = {
  plan?: { summary?: string; flows?: string[]; connections?: string[]; contracts?: string[]; testStrategy?: string[];
    hardening?: { step: string; title: string; enabled: boolean }[]; defaultedStructure?: boolean };
  assumptions?: string[];
  questions?: { blocking: string[]; nonBlocking: string[] };
  iterations?: { number: number; failures: DeveloperFailure[]; repairs: DeveloperRepair[]; result: string;
    tests: DeveloperTests; modelRepair?: string; warnings?: DeveloperFailure[]; rolledBack?: DeveloperRepair[] }[];
  ledger?: LedgerEntry[];
  ledgerSummary?: LedgerSummary;
  hardening?: HardeningStep[];
  buildRecovery?: DeveloperRepair[];
  edgeCaseFindings?: { case: string; task: string; detail: string }[];
  quality?: QualityCard;
  properties?: PropertyRow[];
  finalTests?: DeveloperTests & { suites: { suite: string; total: number; passed: number }[];
    failures: { suite: string; name: string; mode: string; errors: string[] }[] };
  regressions?: { suite: string; name: string; mode: string; errors: string[] }[];
  remainingIssues?: string[];
  environmentSetup?: string[];
  changeSummary?: { lines: string[] } | null;
  smoke?: { task: string; status: string; detail: string }[];
  stopReason?: string;
  timings?: Record<string, number>;
  safety?: string[];
};
export type DeveloperResult = { status: DeveloperOutcome; draft: boolean; proposal: any; report: DeveloperReport };
export type DeveloperView = {
  jobId: string; status: DeveloperJobStatus; step: DeveloperStepName; iteration: number; elapsedMs: number;
  events: DeveloperEvent[]; lastSeq: number; result?: DeveloperResult; error?: string;
};

export type DeveloperState = {
  phase: "idle" | "starting" | "running" | "stopping" | "done";
  jobId: string;
  status: DeveloperJobStatus | "";
  events: DeveloperEvent[];
  lastSeq: number;
  result: DeveloperResult | null;
  error: string;
  elapsedMs: number;
};

export type DeveloperAction =
  | { type: "start" }
  | { type: "started"; jobId: string }
  | { type: "progress"; view: DeveloperView }
  | { type: "stop" }
  | { type: "error"; message: string }
  | { type: "reset" };

export const initialDeveloperState: DeveloperState = {
  phase: "idle", jobId: "", status: "", events: [], lastSeq: 0, result: null, error: "", elapsedMs: 0,
};

export const terminalJobStatus = (status: string) => status === "completed" || status === "failed" || status === "cancelled";

/** Merge incremental polls. Events are keyed by sequence so a repeated poll never duplicates them. */
export function developerReducer(state: DeveloperState, action: DeveloperAction): DeveloperState {
  switch (action.type) {
    case "start":
      return { ...initialDeveloperState, phase: "starting" };
    case "started":
      return { ...state, phase: state.phase === "stopping" ? "stopping" : "running", jobId: action.jobId, status: "queued" };
    case "progress": {
      const { view } = action;
      if (state.jobId && view.jobId !== state.jobId) return state;
      const known = new Set(state.events.map(event => event.seq));
      const events = [...state.events, ...view.events.filter(event => !known.has(event.seq))].sort((a, b) => a.seq - b.seq);
      const done = terminalJobStatus(view.status);
      return {
        ...state, events, status: view.status, lastSeq: Math.max(state.lastSeq, view.lastSeq ?? 0),
        elapsedMs: view.elapsedMs, result: view.result ?? state.result,
        error: view.status === "failed" ? view.error || "The autonomous developer stopped unexpectedly." : state.error,
        phase: done ? "done" : state.phase === "stopping" || view.status === "cancelling" ? "stopping" : "running",
      };
    }
    case "stop":
      return state.phase === "running" || state.phase === "starting" ? { ...state, phase: "stopping" } : state;
    case "error":
      return { ...state, phase: "done", error: action.message };
    case "reset":
      return initialDeveloperState;
  }
}

export type TimelineStatus = "pending" | "running" | "done" | "failed" | "skipped" | "cancelled";
export type TimelineStep = {
  key: string; step: DeveloperStepName; label: string; iteration?: number; status: TimelineStatus; detail: string;
  failures: DeveloperFailure[]; repairs: DeveloperRepair[]; tests?: DeveloperTests;
};

const LABELS: Record<DeveloperStepName, string> = { plan: "Plan", build: "Build", verify: "Verify", repair: "Repair", deliver: "Deliver" };

function eventStatus(status: string): TimelineStatus {
  if (status === "completed") return "done";
  if (status === "failed") return "failed";
  if (status === "skipped") return "skipped";
  if (status === "cancelled") return "cancelled";
  return "running";
}

/** Map the event list to Plan, Build, Verify n, Repair n … Deliver. */
export function developerTimeline(events: DeveloperEvent[], jobStatus: DeveloperJobStatus | ""): TimelineStep[] {
  const steps = new Map<string, TimelineStep>();
  const ensure = (step: DeveloperStepName, iteration?: number) => {
    // Baseline tests before the build belong to Verify without an iteration number.
    const key = iteration ? `${step}-${iteration}` : step;
    if (!steps.has(key)) {
      const label = step === "verify" && !iteration ? "Existing tests" : iteration ? `${LABELS[step]} ${iteration}` : LABELS[step];
      steps.set(key, { key, step, label, iteration, status: "pending", detail: "", failures: [], repairs: [] });
    }
    return steps.get(key)!;
  };
  ensure("plan");
  ensure("build");
  for (const event of events) {
    const item = ensure(event.step, event.step === "verify" || event.step === "repair" ? event.iteration : undefined);
    // The latest event of a step is its state: a rejected model round can be followed by applied repairs.
    item.status = eventStatus(event.status);
    item.detail = event.title;
    if (event.failures) item.failures = event.failures;
    if (event.repairs) item.repairs = event.repairs;
    if (event.tests) item.tests = event.tests;
  }
  const deliver = steps.get("deliver") ?? { key: "deliver", step: "deliver" as const, label: "Deliver", status: "pending" as TimelineStatus,
    detail: "", failures: [], repairs: [] };
  // Existing tests run before the build in Improve mode.
  const head = ["plan", "verify", "build"].map(key => steps.get(key)).filter((item): item is TimelineStep => !!item);
  const rest = [...steps.values()].filter(item => !["plan", "verify", "build", "deliver"].includes(item.key));
  const timeline = [...head, ...rest, deliver];
  if (terminalJobStatus(jobStatus)) {
    for (const item of timeline) {
      if (item.status === "running") item.status = jobStatus === "cancelled" ? "cancelled" : jobStatus === "failed" ? "failed" : "done";
      else if (item.status === "pending") item.status = "skipped";
    }
  }
  return timeline;
}

export function developerErrorMessage(status: number, body: unknown, fallback: string): string {
  if (status === 429) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    return typeof detail === "string" && detail ? detail : "Too many autonomous developer runs are active. Stop one or wait for it to finish.";
  }
  if (status === 404) return "This autonomous developer run has expired. Start a new run.";
  return aiRequestError(status, body, fallback);
}

export const outcomeLabel: Record<DeveloperOutcome, string> = {
  "verified": "Verified",
  "partially verified": "Partially verified",
  "needs input": "Needs input",
};

/** Poll quickly at first, then back off to keep a long run inexpensive. */
export function pollDelay(polls: number): number {
  return polls < 10 ? 250 : polls < 40 ? 600 : 1500;
}

export type DeveloperMode = "new" | "append" | "task" | "project";

/** Production hardening the developer applies by default. Each can be switched off before a run. */
export const HARDENING_OPTIONS = [
  { key: "retries", label: "Retries with backoff for transient faults" },
  { key: "correlationLogging", label: "Transaction-id and fault logging" },
  { key: "connectionProperties", label: "Connection settings and secrets as environment properties" },
] as const;
export type HardeningKey = typeof HARDENING_OPTIONS[number]["key"];
export type HardeningChoice = Record<HardeningKey, boolean>;
export const defaultHardening = (): HardeningChoice => ({ retries: true, correlationLogging: true, connectionProperties: true });

/** Answers typed into the ledger become overrides; empty or unchanged answers are dropped. */
export function overridesFromAnswers(ledger: LedgerEntry[], answers: Record<string, string>, previous: Record<string, string> = {}) {
  const out: Record<string, string> = {};
  for (const entry of ledger) {
    if (!entry.overridable) continue;
    const answer = (answers[entry.id] ?? "").trim();
    if (answer && answer !== String(entry.value ?? "")) out[entry.id] = answer.slice(0, 2000);
    else if (previous[entry.id] && entry.source === "override") out[entry.id] = previous[entry.id];
  }
  return Object.keys(out).length ? out : undefined;
}

/** Order the ledger so low-confidence decisions come first. */
export function ledgerGroups(ledger: LedgerEntry[] = []) {
  const order: DeveloperConfidence[] = ["low", "medium", "high"];
  return order.map(confidence => ({ confidence, entries: ledger.filter(entry => entry.confidence === confidence) }))
    .filter(group => group.entries.length);
}

export const packageUrl = (jobId: string) => `/api/ai/develop/${encodeURIComponent(jobId)}/package`;

/** Build the POST /api/ai/develop body for the dialog scope. */
export function developerRequestBody(mode: DeveloperMode, requirement: string, options: {
  project?: unknown; projectId?: string; taskId?: string; inputs?: Record<string, unknown>;
  overrides?: Record<string, string>; hardening?: HardeningChoice;
}) {
  const base = {
    requirement: requirement.trim(), ...(options.inputs ?? {}),
    ...(options.overrides && Object.keys(options.overrides).length ? { assumption_overrides: options.overrides } : {}),
    ...(options.hardening && Object.values(options.hardening).some(value => !value) ? { hardening: options.hardening } : {}),
  };
  if (mode === "new") return { ...base, mode: "new" };
  const change = mode === "append" ? "append" : mode === "task" ? "replace_task" : "replace_project";
  return { ...base, mode: "improve", change, project: options.project, project_id: options.projectId,
    ...(mode === "task" ? { target_task_id: options.taskId } : {}) };
}
