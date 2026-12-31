import { useEffect, useId, useMemo, useRef, useState } from "react";
import { CalendarClock, Download, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { TimeZoneSelect } from "./TimerSchedule";
import "./developer-tools.css";

type SchedulePreview = {
  expression: string;
  after: string;
  engineTimeZone: string;
  occurrences: string[];
  searchLimitDays: number;
  complete: boolean;
};

const examples = [
  { label: "Every 15 minutes", expression: "*/15 * * * *" },
  { label: "Weekdays at 09:00", expression: "0 9 * * 1-5" },
  { label: "First of each month at 00:00", expression: "0 0 1 * *" },
];

export default function ScheduleLab({ onClose, onDownload, initial }: { initial?: { input: string; after: string; count: number };
  onClose: () => void;
  onDownload: (blob: Blob, filename: string) => void;
}) {
  const title = useId();
  const [expression, setExpression] = useState(initial?.input ?? examples[1].expression);
  const [after, setAfter] = useState(initial?.after ?? "");
  const [timerZone, setTimerZone] = useState("UTC");
  const [count, setCount] = useState(initial?.count ?? 10);
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const [zone, setZone] = useState(initial ? "UTC" : localZone);
  const [preview, setPreview] = useState<SchedulePreview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const formatter = useMemo(() => {
    try {
      return zone.trim() ? new Intl.DateTimeFormat(undefined, {
        timeZone: zone.trim(), dateStyle: "medium", timeStyle: "long",
      }) : undefined;
    } catch (reason) {
      if (reason instanceof RangeError) return undefined;
      throw reason;
    }
  }, [zone]);

  useEffect(() => () => request.current?.abort(), []);

  function invalidatePreview() {
    setPreview(undefined);
    setError("");
  }

  async function loadPreview() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    invalidatePreview();
    setBusy(true);
    try {
      const response = await fetch("/api/schedule-preview", {
        method: "POST", headers: { "Content-Type": "application/json" }, signal: controller.signal,
        body: JSON.stringify({ expression: expression.trim(), after: after ? `${after}Z` : undefined, count, timezone: timerZone }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "The runtime could not preview this schedule.");
      if (!controller.signal.aborted) setPreview(body);
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Unable to preview the schedule.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function downloadPreview() {
    if (!preview || !formatter) return;
    const displayTimeZone = formatter.resolvedOptions().timeZone;
    const report = { ...preview, displayTimeZone,
      occurrences: preview.occurrences.map(utc => ({ utc, display: formatter.format(new Date(utc)) })) };
    onDownload(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }), "mina-schedule-preview.json");
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><CalendarClock aria-hidden="true"/><h2 id={title}>Schedule Lab</h2>
      <button type="button" aria-label="Close Schedule Lab" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <form onSubmit={event => { event.preventDefault(); if (!busy) void loadPreview(); }}>
      <main>
        <fieldset disabled={busy}>
          <label>Cron expression<input autoFocus value={expression} maxLength={256} required
            aria-describedby={`${title}-cron`} onChange={event => { setExpression(event.target.value); invalidatePreview(); }}/></label>
          <small id={`${title}-cron`}>Minute, hour, day of month, month, day of week (0 is Sunday). Both day fields must match.</small>
          <label>Example<select value={examples.some(item => item.expression === expression) ? expression : ""}
            onChange={event => { setExpression(event.target.value); invalidatePreview(); }}>
            <option value="" disabled>Custom expression</option>
            {examples.map(item => <option key={item.expression} value={item.expression}>{item.label}</option>)}
          </select></label>
          <TimeZoneSelect config={{ scheduleMode: "cron", timezone: timerZone }} set={(_key, value) => { setTimerZone(value); invalidatePreview(); }}/>
          <label>Preview after (UTC)<input type="datetime-local" value={after}
            onChange={event => { setAfter(event.target.value); invalidatePreview(); }}/>
            <small>Leave blank to start from the current time.</small></label>
          <label>Occurrences<select value={count} onChange={event => { setCount(Number(event.target.value)); invalidatePreview(); }}>
            {[3, 5, 10, 15, 25].map(size => <option key={size}>{size}</option>)}
          </select></label>
        </fieldset>
        <label>Display time zone<input value={zone} list={`${title}-zones`} onChange={event => setZone(event.target.value)}
          aria-invalid={!formatter} spellCheck={false} autoComplete="off"/></label>
        <datalist id={`${title}-zones`}>{[...new Set([localZone, "UTC", "America/New_York", "America/Los_Angeles", "Europe/London", "Asia/Kolkata"])]
          .map(name => <option key={name} value={name}/>)}</datalist>
        {!formatter && <p role="alert">Enter a time zone such as UTC or America/New_York.</p>}
        {error && <p role="alert">{error}</p>}
        {preview && <>
          <p role="status">{preview.complete ? `${preview.occurrences.length} scheduled times.` :
            `${preview.occurrences.length} scheduled times found. No further match within ${preview.searchLimitDays} days of ${preview.occurrences.length ? "the last match" : "the preview start"}.`}</p>
          {preview.occurrences.length > 0 && <table aria-label="Scheduled trigger times">
            <thead><tr><th scope="col">Run (UTC)</th>{formatter && <th scope="col">{formatter.resolvedOptions().timeZone}</th>}</tr></thead>
            <tbody>{preview.occurrences.map(utc => <tr key={utc}><td><time dateTime={utc}>{utc.replace("T", " ").replace(/:00Z$/, "Z")}</time></td>
              {formatter && <td><time dateTime={utc}>{formatter.format(new Date(utc))}</time></td>}</tr>)}</tbody>
          </table>}
        </>}
      </main>
      <footer>
        <button type="button" onClick={onClose}>Close</button>
        {preview && <button type="button" disabled={!formatter} onClick={downloadPreview}><Download aria-hidden="true"/> Export preview</button>}
        <button type="submit" className="primary" disabled={busy || !expression.trim()}>{busy ? "Checking schedule…" : "Preview schedule"}</button>
      </footer>
    </form>
  </section></ModalLayer>;
}
