// What a loop shows on the canvas, and how activities join or leave it there.
import { joinLoop, loopAt } from "./activitySelection";
import { describeGroupWiring, type GroupType } from "./groupDesigner";
import { pruneGroupMembers, type EditableGroup } from "./groupEditing";

type Config = Record<string, any>;
type Loop = EditableGroup & { type: GroupType; config: Config };
type Step = { id: string; type: string; position: { x: number; y: number } };
type Edge = { source: string; target: string; type?: string };
type Box = { x: number; y: number; width: number; height: number };

const collections = ["iterate", "for_each", "parallel_for_each"];
const routed = ["scatter_gather", "first_successful", "parallel_for_each", "async"];
const text = (value: unknown) => typeof value === "string" ? value.replace(/^__mina_constant__:/, "").trim() : value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
const isRange = (config: Config) => !text(config.source ?? config.collection) && config.start != null && config.end != null || config.iterationMode === "range";

/** What the loop repeats, in a few words: "each currentElement in ${Read.rows}". */
export function loopSummary({ type, config }: { type: GroupType; config: Config }): string {
  const condition = text(config.condition), count = text(config.count ?? config.iterations);
  if (type === "if") return condition && `if ${condition}`;
  if (type === "while") return condition && `while ${condition}`;
  if (type === "repeat") return condition ? `until ${condition}` : count && `${count} times`;
  if (type === "repeat_on_error") return text(config.retryCount) && `up to ${text(config.retryCount)} retries`;
  if (type === "critical_section") return text(config.lockName) && `lock ${text(config.lockName)}`;
  if (!collections.includes(type)) return "";
  if (type === "for_each" && isRange(config)) return text(config.start) && text(config.end) ? `from ${text(config.start)} to ${text(config.end)}` : "";
  const source = text(config.source ?? config.collection), size = text(config.batchSize);
  return source && `${size && size !== "1" ? `batches of ${size}` : `each ${text(config.currentElementName || config.itemVariable) || "currentElement"}`} in ${source}`;
}

/** The setting that is still missing; empty when the loop can run. */
export function loopSetupProblem({ type, config }: { type: GroupType; config: Config }, hasConnection = !!config.resourceId): string {
  const blank = (value: unknown) => value == null || String(value).trim() === "";
  if ((["if", "while"].includes(type) || type === "repeat" && config.count == null && config.iterations == null) && blank(config.condition)) return "Enter a condition.";
  if (type === "for_each" && isRange(config)) return blank(config.start) || blank(config.end) ? "Enter the start and end counters." : "";
  if (collections.includes(type) && blank(config.source ?? config.collection)) return "Choose the collection to iterate.";
  if (type === "repeat_on_error" && !config.resetOnRetry && blank(config.stopCondition)) return "Enter a stop condition, or restore input and variables on retry.";
  return type === "transaction_jdbc" && !hasConnection ? "Select a JDBC shared connection." : "";
}

/** Everything about the arrows and the nesting that stops the loop from running. The engine checks the same rules. */
export function loopWiringProblems(loop: Loop, loops: readonly Loop[], members: ReadonlySet<string>, edges: readonly Edge[], activities: readonly { id: string; type: string }[]): string[] {
  const issues = describeGroupWiring(loop.type, members, edges).issues;
  if (!routed.includes(loop.type)) return issues;
  if (loop.type === "async" && loop.parent_group_id) issues.push("Move the background loop to the top level.");
  const seen = new Set([loop.id]);
  for (let parent = loops.find(item => item.id === loop.parent_group_id); parent && !seen.has(parent.id); parent = loops.find(item => item.id === parent!.parent_group_id)) {
    seen.add(parent.id);
    if (parent.type !== "transaction_jdbc" && parent.type !== "critical_section") continue;
    issues.push(`Activities cannot run in parallel inside ${parent.name}. Move this loop out of it, or use For Each.`);
    break;
  }
  if (activities.some(item => members.has(item.id) && item.type === "http_response")) issues.push("Send the HTTP response after the loop, not inside it.");
  return issues;
}

/** Where each loop is drawn. A loop around other loops is larger than they are, so no title bar or border covers another. */
export function loopFrames(loops: readonly (Loop & { position: { x: number; y: number }; size?: { width?: number; height?: number } })[],
                           layout: ReadonlyMap<string, { inner: number; members: ReadonlySet<string> }>, activities: Record<string, Step>): Record<string, Box> {
  const frames: Record<string, Box> = {};
  for (const loop of [...loops].sort((a, b) => layout.get(a.id)!.inner - layout.get(b.id)!.inner)) {
    const { inner, members } = layout.get(loop.id)!, steps = [...members].flatMap(id => activities[id] ? [activities[id].position] : []);
    if (!steps.length) {
      frames[loop.id] = { ...loop.position, width: loop.size?.width || 420, height: loop.size?.height || 220 };
      continue;
    }
    const xs = steps.map(item => item.x), ys = steps.map(item => item.y), side = 42 + inner * 12;
    // The title bar moves and edits the loop, so it stays in reach when its activities are at the edge.
    const x = Math.max(0, Math.min(...xs) - side), y = Math.max(0, Math.min(...ys) - 54 - inner * 28);
    const nested = loops.filter(item => item.parent_group_id === loop.id && frames[item.id] && layout.get(item.id)!.members.size).map(item => frames[item.id]);
    const right = Math.max(x + 230, Math.max(...xs) + 104 + side, ...nested.map(box => box.x + box.width + 12));
    const bottom = Math.max(y + 165, Math.max(...ys) + 129 + inner * 12, ...nested.map(box => box.y + box.height + 12));
    frames[loop.id] = { x, y, width: right - x, height: bottom - y };
  }
  return frames;
}

export const canJoinLoop = (type: string, event = false) => !event && !["start", "end", "catch", "http_response"].includes(type);

/** The loops that moved activities were dropped into. An activity that already is in a loop only moves to one inside it. */
export function loopsForDrop(loops: readonly Loop[], boxes: Record<string, Box>, depth: (id: string) => number, moved: readonly Step[]): Record<string, string> {
  const owner = new Map(loops.flatMap(loop => loop.member_activity_ids.map(id => [id, loop.id] as const)));
  const inside = (id: string, ancestor: string) => {
    const seen = new Set<string>();
    for (let loop = loops.find(item => item.id === id); loop?.parent_group_id && !seen.has(loop.id); loop = loops.find(item => item.id === loop!.parent_group_id)) {
      if (loop.parent_group_id === ancestor) return true;
      seen.add(loop.id);
    }
    return false;
  };
  const found: Record<string, string> = {};
  for (const step of moved) {
    const current = owner.get(step.id);
    const target = loopAt(loops.filter(loop => !current || inside(loop.id, current)), boxes, depth, { x: step.position.x + 52, y: step.position.y + 38 });
    if (target) found[step.id] = target.id;
  }
  return found;
}

export function moveIntoLoops<T extends Loop>(loops: readonly T[], targets: Record<string, string>): T[] {
  let next = loops.map(loop => loop.member_activity_ids.some(id => targets[id])
    ? { ...loop, member_activity_ids: loop.member_activity_ids.filter(id => !targets[id]) } : loop);
  for (const [activityId, loopId] of Object.entries(targets)) next = joinLoop(next, loopId, activityId);
  return next;
}

/** Take an activity out of its loop, into the loop around it when there is one. */
export function leaveLoop<T extends Loop>(loops: readonly T[], activityId: string): T[] {
  const owner = loops.find(loop => loop.member_activity_ids.includes(activityId));
  if (!owner) return [...loops];
  const next = pruneGroupMembers(loops, new Set([activityId]));
  return owner.parent_group_id ? joinLoop(next, owner.parent_group_id, activityId) : next;
}