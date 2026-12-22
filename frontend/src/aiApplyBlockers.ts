/** Why "Create project" / "Apply draft" is unavailable in AI Build, and where each step is done. */
export type AIApplyState = {
  newProject: boolean; templateMode: boolean; hasName: boolean; hasTemplateStarter: boolean;
  requirementLength: number; workbookOnly: boolean; explaining: boolean;
  /** A rule names a field that needs a choice before a preview can be generated. */
  fieldIssue?: boolean;
  hasPreview: boolean; stale: boolean;
  sampleFailures: number; ruleTestFailures: number;
  partial: boolean; accepted: boolean; openChecks: number;
};
export type AIApplyBlocker = { target: string; text: string };

const count = (value: number, noun: string) => `${value} ${noun}${value === 1 ? "" : "s"}`;

export function aiApplyBlockers(state: AIApplyState): AIApplyBlocker[] {
  const blockers: AIApplyBlocker[] = [];
  if (state.newProject && !state.hasName) blockers.push({ target: "name", text: "Enter the project name" });
  if (state.templateMode) {
    if (!state.hasTemplateStarter) blockers.push({ target: "starter", text: "Choose a router starter" });
    return blockers;
  }
  if (!state.hasPreview) {
    if (state.fieldIssue) blockers.push({ target: "rule-field", text: "Choose the field a rule reads" });
    else if (state.workbookOnly && !state.requirementLength) blockers.push({ target: "workbook", text: "Build from the workbook" });
    else if (state.requirementLength < 10) blockers.push({ target: "requirement", text: "Describe the integration" });
    else if (state.explaining) blockers.push({ target: "understanding", text: "Build from the understanding" });
    else blockers.push({ target: "generate", text: state.stale ? "Generate the design preview again" : "Generate the design preview" });
    return blockers;
  }
  if (state.sampleFailures) blockers.push({ target: "samples", text: `Fix ${count(state.sampleFailures, "failed sample test")}` });
  if (state.ruleTestFailures) blockers.push({ target: "rule-tests", text: `Fix ${count(state.ruleTestFailures, "failed rule test")}` });
  if (state.partial && !state.accepted) blockers.push({ target: "accept",
    text: state.openChecks ? `Review ${count(state.openChecks, "open check")} and tick the confirmation` : "Tick the verification confirmation" });
  return blockers;
}

/** Open the collapsed sections around a step, scroll to it, focus it and highlight it briefly. */
export function jumpToAIStep(dialog: Element | null | undefined, target: string) {
  const step = dialog?.querySelector<HTMLElement>(`[data-ai-step="${target}"]`);
  if (!step) return;
  for (let node: Element | null = step; node && node !== dialog; node = node.parentElement)
    if (node instanceof HTMLDetailsElement) node.open = true;
  const field = "input, select, textarea, button, summary";
  // A step can mark the control that fixes it; otherwise use the first one.
  const control = step.querySelector<HTMLElement>("[data-ai-fix]") ?? (step.matches(field) ? step : step.querySelector<HTMLElement>(field));
  control?.focus({ preventScroll: true });
  step.scrollIntoView({ block: step.offsetHeight > 300 ? "start" : "center" });
  step.classList.remove("ai-step-highlight");
  void step.offsetWidth; // Restart the highlight when the same step is chosen twice.
  step.classList.add("ai-step-highlight");
  window.setTimeout(() => step.classList.remove("ai-step-highlight"), 2400);
}
