// Turn an AI Build/AI Flow error response into a message the user can act on.
// FastAPI returns `detail` as a string for handled errors and as a list of
// field errors for request validation (422). A proxy or crashed worker can
// return HTML or plain text (for example a 502), which is not JSON at all.

type FieldError = { loc?: unknown[]; msg?: unknown };

export async function readJsonBody(response: Response): Promise<any> {
  try { return await response.json(); } catch { return null; }
}

export function aiRequestError(status: number, body: any, fallback: string): string {
  const detail = body?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && typeof detail.message === "string") return detail.message;
  if (Array.isArray(detail) && detail.length) {
    const lines = (detail as FieldError[]).slice(0, 3).map(item => {
      const path = Array.isArray(item?.loc) ? item.loc.filter(part => part !== "body").join(".") : "";
      return `${path ? `${path}: ` : ""}${String(item?.msg ?? "is invalid")}`;
    });
    return `The request was rejected: ${lines.join("; ")}${detail.length > 3 ? ` (+${detail.length - 3} more)` : ""}.`;
  }
  if (status === 502 || status === 503 || status === 504) return `${fallback} The AI service did not respond (HTTP ${status}). Try again shortly.`;
  return status ? `${fallback} (HTTP ${status})` : fallback;
}

/** /api/ai/flow accepts this much flow metadata (backend/app/ai_flow_design.py FlowContext). */
export const AI_FLOW_LIMITS = { activities: 200, transitions: 500, text: 256 } as const;

export function aiFlowLimitError(activities: number, transitions: number): string {
  if (activities > AI_FLOW_LIMITS.activities || transitions > AI_FLOW_LIMITS.transitions) {
    return `Review or Extend Flow supports tasks with up to ${AI_FLOW_LIMITS.activities} activities and ${AI_FLOW_LIMITS.transitions} transitions. ` +
      `This task has ${activities} activities and ${transitions} transitions. Split it into Sub Tasks and review each one.`;
  }
  return "";
}
