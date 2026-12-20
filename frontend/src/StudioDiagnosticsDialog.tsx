import { useEffect, useState } from "react";
import ModalLayer from "./ModalLayer";
import { getDiagnosticsStatus, type DiagnosticsStatus } from "./studioDiagnostics";

const labels: Record<DiagnosticsStatus["status"], string> = {
  disabled: "Disabled",
  ready: "Enabled · waiting for the next report",
  configuration_error: "Disabled · check the host configuration",
  storage_error: "Enabled · queue temporarily unavailable",
  delivery_retry: "Enabled · email delivery will retry",
  sent: "Enabled · most recent delivery accepted by SMTP",
};

export default function StudioDiagnosticsDialog({ onClose }: { onClose: () => void }) {
  const [status, setStatus] = useState("Checking reporting status…");
  useEffect(() => {
    const controller = new AbortController();
    getDiagnosticsStatus(controller.signal).then(
      report => setStatus(labels[report.status] ?? "Reporting status unavailable"),
      () => { if (!controller.signal.aborted) setStatus("Reporting status unavailable"); },
    );
    return () => controller.abort();
  }, []);
  return <ModalLayer className="modal-backdrop" onEscape={onClose}>
    <section className="runtime-modal help-dialog" role="dialog" aria-modal="true" aria-labelledby="diagnostics-reporting-title">
      <header><b id="diagnostics-reporting-title">Diagnostic reporting</b><button type="button" onClick={onClose} aria-label="Close reporting status">×</button></header>
      <main>
        <p role="status">{status}</p>
        <p>Reports include aggregate activity timings, warning and error counts, Studio version, and operating system family. Project names, payloads, credentials, log text, and stack traces stay local.</p>
        <p>Configure the recipient, SMTP server, and opt-in in <code>diagnostics.ini</code> on the Studio host. Restart Studio to apply changes.</p>
        <p><a href="/diagnostics.example.ini" download="diagnostics.ini">Download configuration template</a></p>
      </main>
      <footer><button type="button" className="primary" onClick={onClose}>Close</button></footer>
    </section>
  </ModalLayer>;
}
