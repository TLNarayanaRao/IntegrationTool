// One user at a time per saved project. The server keeps a lock file for each project that is open in a
// Studio window; this window names itself on every project request and refreshes its locks while it lives.
export type LockedProject = { code: "project_locked"; projectId: string; message: string; openedBy: string; openedAt: string; ownWindow: boolean };

export const USER_NAME = "mina-studio-user-name";
const CLIENT = "mina-studio-client";
const REFRESH = 60_000;
const newId = () => typeof crypto.randomUUID === "function" ? crypto.randomUUID()
  // A browser offers randomUUID only on https and localhost.
  : Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join("");

/** This window. A reloaded page is a new window: it gives its projects back when it goes. */
const session = newId();
function client(): string {
  try {
    let id = localStorage.getItem(CLIENT);
    if (!id) localStorage.setItem(CLIENT, id = newId());
    return id;
  } catch { return ""; }
}
export function userName(): string {
  try { return localStorage.getItem(USER_NAME) || ""; } catch { return ""; }
}

const PROJECT_REQUEST = /^\/api\/(projects|project-locks|workspace\/projects)(\/|\?|$)/;
type Fetch = typeof fetch;

/** Adds the identity of this window to the project requests, so the server can tell the windows apart. */
export function identifiedFetch(send: Fetch, origin: string, identity = () => ({ session: `${session}.${client()}`, user: userName() })): Fetch {
  return (input, init) => {
    if (typeof input !== "string" && !(input instanceof URL)) return send(input, init);
    let address: URL;
    try { address = new URL(String(input), origin); } catch { return send(input, init); }
    if (address.origin !== origin || !PROJECT_REQUEST.test(address.pathname)) return send(input, init);
    const headers = new Headers(init?.headers), { session, user } = identity();
    headers.set("X-MINA-Studio-Session", session);
    if (user) headers.set("X-MINA-Studio-User", encodeURIComponent(user));
    return send(input, { ...init, headers });
  };
}

const post = (action: string, projectIds: string[], more: object = {}, init: RequestInit = {}) => fetch(`/api/project-locks/${action}`, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ projectIds, ...more }), ...init });

/** Who has the project open, when the server refused a request for that reason. */
export async function lockedProject(response: Response): Promise<LockedProject | null> {
  if (response.status !== 423) return null;
  const detail = (await response.clone().json().catch(() => null))?.detail;
  return detail?.code === "project_locked" ? detail : null;
}

export class ProjectLockedError extends Error {
  constructor(readonly locked: LockedProject) { super(locked.message); this.name = "ProjectLockedError"; }
}

/** Reserves a project before it opens. Throws ProjectLockedError while another window has it open. */
export async function openProjectLock(id: string, takeOver = false): Promise<void> {
  const response = await post("open", [id], { takeOver });
  if (response.ok) return;
  const locked = await lockedProject(response);
  if (locked) throw new ProjectLockedError(locked);
  // The page is newer than the server: opening without a lock would let two users in.
  if (response.status === 404 || response.status === 405) throw new Error("The MINA Studio server is older than this page and cannot reserve projects. Restart the Studio server, then open the project again.");
  const detail = (await response.json().catch(() => null))?.detail;
  throw new Error(typeof detail === "string" ? detail : `Studio could not reserve the project (HTTP ${response.status}).`);
}

export function releaseProjectLocks(ids: string[], leaving = false): void {
  if (ids.length) void post("release", ids, {}, { keepalive: leaving }).catch(() => undefined);
}

/** Keeps the locks of the open projects while this window lives. */
export class ProjectLockKeeper {
  private timer: ReturnType<typeof setInterval> | undefined;
  private told = new Set<string>();
  constructor(private openIds: () => string[], private onLost: (lost: LockedProject[]) => void) {}

  refresh = async (): Promise<void> => {
    const ids = this.openIds();
    this.told.forEach(id => { if (!ids.some(open => open.toLowerCase() === id)) this.told.delete(id); });
    if (!ids.length) return;
    // A server that does not answer keeps the lock file: the next refresh is in time.
    const answer = await post("refresh", ids).then(response => response.ok ? response.json() : null).catch(() => null);
    if (!answer) return;
    const lost = (answer.lost as LockedProject[] || []).filter(item => this.openIds().includes(item.projectId));
    const now = new Set(lost.map(item => item.projectId.toLowerCase()));
    const news = lost.filter(item => !this.told.has(item.projectId.toLowerCase()));
    this.told = now;
    if (news.length) this.onLost(news);
  };
  /** Gives the lock back a moment later, after the last save of a closing tab. */
  released(id: string): void {
    setTimeout(() => { if (!this.openIds().some(open => open.toLowerCase() === id.toLowerCase())) releaseProjectLocks([id]); }, 1000);
  }
  start(): () => void {
    const visible = () => { if (document.visibilityState === "visible") void this.refresh(); };
    const again = () => void this.refresh();
    // The page is closed, reloaded or left: other users can open its projects at once.
    const leave = () => releaseProjectLocks(this.openIds(), true);
    this.timer = setInterval(again, REFRESH);
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("pageshow", again);
    window.addEventListener("mina-project-locked", again);
    window.addEventListener("pagehide", leave);
    return () => {
      clearInterval(this.timer);
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("pageshow", again);
      window.removeEventListener("mina-project-locked", again);
      window.removeEventListener("pagehide", leave);
    };
  }
}

if (typeof window !== "undefined" && typeof window.fetch === "function" && window.location)
  window.fetch = identifiedFetch(window.fetch.bind(window), window.location.origin);
