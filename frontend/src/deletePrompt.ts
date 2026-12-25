// Ask before anything is deleted or renamed. The pop-up lists every place that
// uses it, so the user can go there, continue, or cancel.
import type { DeleteReference } from "./deleteReferences";

export type DeleteRequest = {
  /** For example: Delete the connection “Orders DB”? */
  title: string;
  message?: string;
  references?: DeleteReference[];
  /** What happens to the listed references. */
  consequence?: string;
  confirmLabel?: string;
  /** Replaces the "Used in…" line, for a change that keeps references working. */
  summary?: string;
  /** Places the user has to check, because Studio cannot update them safely. */
  review?: DeleteReference[];
  harmless?: boolean;
  /** The deletion is not possible. The message says why, and there is only a Close button. */
  blocked?: boolean;
  /** Opens one reference. The deletion is cancelled first. */
  onOpen?: (location: NonNullable<DeleteReference["location"]>) => void;
};

let asking = false;

/** True when the user confirmed. Only one question is open at a time. */
export async function askToDelete(request: DeleteRequest): Promise<boolean> {
  if (asking) return false;
  asking = true;
  try {
    const { showDeleteDialog } = await import("./DeleteReferencesDialog").catch(() => ({ showDeleteDialog: null }));
    if (showDeleteDialog) return await showDeleteDialog(request);
    // The dialog could not be downloaded: still name the references.
    const rows = [...request.references || [], ...request.review || []];
    if (request.blocked) { window.alert(`${request.title}\n\n${request.message}`); return false; }
    return window.confirm([request.title, request.message, rows.length && `Used in ${rows.length} place${rows.length === 1 ? "" : "s"}:\n${
      rows.slice(0, 12).map(row => `${row.name} (${row.kind})`).join("\n")}${rows.length > 12 ? `\nand ${rows.length - 12} more` : ""}`].filter(Boolean).join("\n\n"));
  } finally { asking = false; }
}
