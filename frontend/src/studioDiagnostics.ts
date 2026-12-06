const diagnosticsApi = "/api/studio-diagnostics";
type StudioEvent = "studio.opened" | "studio.render_error" | "studio.script_error" | "studio.unhandled_rejection";
export type DiagnosticsStatus = {
  enabled: boolean;
  status: "disabled" | "ready" | "configuration_error" | "storage_error" | "delivery_retry" | "sent";
};

export async function getDiagnosticsStatus(signal?: AbortSignal): Promise<DiagnosticsStatus> {
  const response = await fetch(diagnosticsApi, { signal, cache: "no-store" });
  if (!response.ok) throw new Error("Reporting status unavailable");
  return response.json();
}

const reported = new Set<StudioEvent>();
let optedIn: Promise<boolean> | undefined;

export function recordStudioDiagnostic(event: StudioEvent) {
  if (reported.has(event)) return;
  reported.add(event);
  optedIn ??= getDiagnosticsStatus().then(status => status.enabled, () => false);
  void optedIn.then(async enable => {
    if (enable) {
      await fetch(`${diagnosticsApi}/events`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify(event), keepalive: true,
      });
    }
  }).catch(() => {});
}
