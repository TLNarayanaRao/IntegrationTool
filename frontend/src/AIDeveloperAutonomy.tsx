// Autonomy results of an autonomous developer run: quality gate, assumption ledger with
// overrides, production hardening, build recovery and the delivery package.
// Loaded lazily by AIDeveloperPanel so the Studio chunk stays within its budget.
import { useState } from "react";
import { Download, RotateCcw, ShieldCheck, TriangleAlert } from "lucide-react";
import { ledgerGroups, overridesFromAnswers, packageUrl, type DeveloperReport } from "./aiDeveloper";

type Props = {
  jobId: string;
  report: DeveloperReport;
  hasDraft: boolean;
  /** Overrides sent with the run that produced this report, kept on a replay. */
  previous?: Record<string, string>;
  busy: boolean;
  onReplay: (overrides: Record<string, string>) => void;
};

const confidenceText = { low: "Low confidence: review", medium: "Medium confidence", high: "High confidence" } as const;

export default function AIDeveloperAutonomy({ jobId, report, hasDraft, previous, busy, onReplay }: Props) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const quality = report.quality;
  const ledger = report.ledger ?? [];
  const overrides = overridesFromAnswers(ledger, answers, previous);
  const hardening = report.hardening ?? [];
  const recovery = report.buildRecovery ?? [];
  const rolledBack = (report.iterations ?? []).flatMap(item => item.rolledBack ?? []);
  return <div className="ai-developer-autonomy">
    {quality && <section className={`ai-developer-quality ${quality.readyToDeploy ? "is-ready" : "is-review"}`} aria-label="Quality score">
      <header>
        {quality.readyToDeploy ? <ShieldCheck aria-hidden="true"/> : <TriangleAlert aria-hidden="true"/>}
        <b>Quality {quality.score}/100</b>
        <span role="status">{quality.readyToDeploy ? "Ready to deploy" : "Review before deploying"}</span>
      </header>
      <ul className="ai-developer-dimensions">{quality.dimensions.map(item => <li key={item.name}>
        <span>{item.name}</span>
        <meter min={0} max={item.max} value={item.score} aria-label={`${item.name} ${item.score} of ${item.max}`}/>
        <small>{item.score}/{item.max} · {item.detail}</small>
      </li>)}</ul>
      {!!quality.reasons.length && <ul className="ai-developer-reasons">{quality.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>}
    </section>}
    {hasDraft && <p className="ai-developer-package">
      <a href={packageUrl(jobId)} download>
        <Download size={14} aria-hidden="true"/> Download delivery package
      </a>
      <small>mpackage, Python engine export, runbook, test report and change summary. Secrets are never included.</small>
    </p>}
    {!!ledger.length && <details className="ai-developer-ledger" open={!!report.ledgerSummary?.open}>
      <summary>Assumptions · {ledger.length} decisions{report.ledgerSummary?.open ? `, ${report.ledgerSummary.open} to review` : ""}</summary>
      <p>Where the requirement left something open, the developer chose a safe default and continued. Type a better answer to replace a default, then rebuild.</p>
      {ledgerGroups(ledger).map(group => <div key={group.confidence} className={`ai-developer-ledger-group is-${group.confidence}`}>
        <b>{confidenceText[group.confidence]}</b>
        <ul>{group.entries.map(entry => <li key={entry.id}>
          <span><b>{entry.topic}{entry.field ? ` · ${entry.field}` : ""}</b> {entry.statement}</span>
          {entry.source === "override" && <small> Your answer.</small>}
          {entry.overridable && <label>
            <input type="text" maxLength={2000} aria-label={`Your answer for ${entry.topic}${entry.field ? ` ${entry.field}` : ""}`} placeholder={entry.value == null ? "Your answer" : String(entry.value)}
              value={answers[entry.id] ?? ""} onChange={event => setAnswers({ ...answers, [entry.id]: event.target.value })}/>
          </label>}
        </li>)}</ul>
      </div>)}
      <button type="button" disabled={busy || !overrides} onClick={() => overrides && onReplay(overrides)}>
        <RotateCcw size={13} aria-hidden="true"/> Rebuild with my answers
      </button>
      {!!report.ledgerSummary?.unusedOverrides.length && <small> Not used in this run: {report.ledgerSummary.unusedOverrides.join(", ")}.</small>}
    </details>}
    {!!hardening.length && <details className="ai-developer-hardening">
      <summary>Production hardening · {hardening.filter(item => !item.skipped).length} applied</summary>
      <ul>{hardening.map((item, index) => <li key={index} className={item.skipped ? "is-skipped" : undefined}>{item.detail}</li>)}</ul>
    </details>}
    {!!(recovery.length || rolledBack.length) && <details className="ai-developer-explained" open>
      <summary>How the developer recovered</summary>
      <ul>{[...recovery, ...rolledBack].map((repair, index) => <li key={index}>
        <b>{repair.pattern ?? repair.strategy}</b> {repair.change}{repair.why && <small> {repair.why}</small>}
      </li>)}</ul>
    </details>}
    {!!report.edgeCaseFindings?.length && <details className="ai-developer-edge" open>
      <summary>{report.edgeCaseFindings.length} edge-case inputs make the flow fault</summary>
      <ul>{report.edgeCaseFindings.map(row => <li key={row.case}><b>{row.case}</b> {row.detail}</li>)}</ul>
    </details>}
    {!!report.properties?.length && <details>
      <summary>Environment properties to supply · {report.properties.length}</summary>
      <ul>{report.properties.map(row => <li key={row.key}><code>{row.key}</code> {row.dataType === "password" ? "password" : row.dataType} · {row.environments.join(", ")}</li>)}</ul>
    </details>}
  </div>;
}
