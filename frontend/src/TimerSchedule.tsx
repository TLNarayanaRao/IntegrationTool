// The time zone and the next runs of a Timer. The engine calculates the runs, so they are the real ones.
import { useEffect, useState } from "react";

const COMMON = ["America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles", "Europe/London", "Europe/Berlin", "Asia/Dubai", "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney"];

export function timeZoneNames(): string[] {
  let all: string[] = [];
  try { all = (Intl as unknown as { supportedValuesOf(key: string): string[] }).supportedValuesOf("timeZone"); } catch { /* an older browser: the common ones */ }
  // Some browsers still use the old name.
  return [...new Set([...COMMON, ...all.map(name => name === "Asia/Calcutta" ? "Asia/Kolkata" : name)])].filter(name => name !== "UTC").sort();
}

/** True when the engine can read this zone name. An expression is known only at run time. */
export function knownTimeZone(value: unknown): boolean {
  const text = String(value ?? "").trim();
  if (!text || text.includes("${") || /^(?:local|utc)$/i.test(text)) return true;
  if (!/^[A-Za-z]/.test(text)) return false;
  try { new Intl.DateTimeFormat("en", { timeZone: text }); return true; } catch { return false; }
}

/** A cron schedule never used the local time of a computer: a saved "local" means UTC there. */
export const timerZone = (config: { timezone?: unknown; scheduleMode?: unknown }) => {
  const text = String(config.timezone || "local").trim();
  return config.scheduleMode === "cron" && text.toLowerCase() === "local" ? "UTC" : text;
};

export function TimeZoneSelect({ config, set }: { config: any; set: (key: string, value: string) => void }) {
  const [names] = useState(timeZoneNames), value = timerZone(config), cron = config.scheduleMode === "cron";
  return <label>Time zone<select value={value} aria-invalid={!knownTimeZone(value)} onChange={event => set("timezone", event.target.value)}>
    {!cron && <option value="local">Machine local time</option>}
    <option value="UTC">UTC</option>
    {!["local", "UTC", ...names].includes(value) && <option value={value}>{value}{knownTimeZone(value) ? "" : " (unknown)"}</option>}
    <optgroup label="By name, with daylight saving time">{names.map(name => <option key={name} value={name}>{name}</option>)}</optgroup>
  </select></label>;
}

const time = (utc: string, zone: string) => {
  try { return new Intl.DateTimeFormat(undefined, { timeZone: zone, weekday: "short", dateStyle: undefined, year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" }).format(new Date(utc)); }
  catch { return utc; }
};

export function NextRuns({ expression, zone }: { expression: string; zone: string }) {
  const [state, setState] = useState<{ runs?: string[]; problem?: string }>({});
  const dynamic = expression.includes("${") || zone.includes("${");
  useEffect(() => {
    setState({});
    if (dynamic || !expression.trim()) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch("/api/schedule-preview", { method: "POST", headers: { "Content-Type": "application/json" }, signal: controller.signal,
          body: JSON.stringify({ expression: expression.trim(), timezone: zone, count: 3 }) });
        const body = await response.json();
        if (controller.signal.aborted) return;
        setState(response.ok ? { runs: body.occurrences } : { problem: typeof body.detail === "string" ? body.detail : "This schedule could not be read." });
      } catch { /* the runtime is not reachable: Studio says so elsewhere */ }
    }, 300);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [expression, zone, dynamic]);
  if (dynamic) return <p className="scheduler-next-runs">The next runs depend on a property of the environment.</p>;
  if (state.problem) return <p className="scheduler-next-runs" role="alert">{state.problem}</p>;
  if (!state.runs) return null;
  return <div className="scheduler-next-runs" role="status"><b>Next runs</b>
    {state.runs.length ? <ol>{state.runs.map(utc => <li key={utc}><time dateTime={utc}>{time(utc, zone)}</time></li>)}</ol> : <p>This schedule never runs.</p>}</div>;
}
