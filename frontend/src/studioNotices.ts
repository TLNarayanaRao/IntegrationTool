export type Notice = { level?: string; message?: string; kind?: string; time?: string; correlationId?: string; runtimeActivityId?: string };

/** The newest entry, when Studio wrote it itself. Entries of a job have a kind or a time and belong in the console. */
export function latestNotice(logs: readonly Notice[]): Notice | undefined {
  const last = logs[logs.length - 1];
  return last?.message && !last.kind && !last.time && !last.correlationId && !last.runtimeActivityId ? last : undefined;
}
