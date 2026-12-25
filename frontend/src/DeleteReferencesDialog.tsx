import { useId } from "react";
import { createRoot } from "react-dom/client";
import { ChevronRight, PencilLine, Trash2, TriangleAlert, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import type { DeleteRequest } from "./deletePrompt";
import type { DeleteReference } from "./deleteReferences";
import "./delete-references.css";

const SHOWN = 200;

export default function DeleteReferencesDialog({ request, onChoose }: { request: DeleteRequest; onChoose: (confirmed: boolean, open?: DeleteReference) => void }) {
  const id = useId();
  const rows = request.references || [], review = request.review || [], used = rows.length > 0 && !request.harmless;
  const list = (items: DeleteReference[]) => <ul>{items.slice(0, SHOWN).map((row, index) => {
    const text = <><strong>{row.name}</strong><small>{row.kind} · {row.detail}</small></>;
    return <li key={`${index}:${row.key}`}>{row.location && request.onOpen
      ? <button type="button" title="Cancel and open this place" onClick={() => onChoose(false, row)}><span>{text}</span><ChevronRight aria-hidden="true"/></button>
      : <span>{text}</span>}</li>;
  })}</ul>;
  return <ModalLayer onEscape={() => onChoose(false)}
    onKeyDown={event => { if (event.key !== "Escape") event.stopPropagation(); }}>
    <section className="delete-references" role="alertdialog" aria-modal="true" aria-labelledby={`${id}-title`} aria-describedby={`${id}-text`}>
      <header>
        {used || review.length || request.blocked ? <TriangleAlert aria-hidden="true" className="delete-references-warning"/> : request.harmless ? <PencilLine aria-hidden="true"/> : <Trash2 aria-hidden="true"/>}
        <h2 id={`${id}-title`}>{request.title}</h2>
        <button type="button" aria-label="Cancel" onClick={() => onChoose(false)}><X aria-hidden="true"/></button>
      </header>
      <div className="delete-references-body">
        <div id={`${id}-text`}>
          {request.message && <p>{request.message}</p>}
          {!request.blocked && <p role="status"><b>{request.summary || (used ? `Used in ${rows.length} place${rows.length === 1 ? "" : "s"}.` : "Nothing else in this project uses it.")}</b>
            {used && ` ${request.consequence || `Deleting it leaves ${rows.length === 1 ? "this reference" : "these references"} broken.`}`}</p>}
        </div>
        {rows.length > 0 && list(rows)}
        {rows.length > SHOWN && <p>and {rows.length - SHOWN} more. Find References lists them all.</p>}
        {review.length > 0 && <><p role="alert"><b>Check {review.length === 1 ? "this place" : "these places"} yourself.</b> {review.length === 1 ? "It mentions" : "They mention"} the old name in a way Studio cannot update safely.</p>{list(review)}</>}
      </div>
      <footer>
        {request.onOpen && [...rows, ...review].some(row => row.location) && <small>Select a row to cancel and open it.</small>}
        <button type="button" autoFocus={used || request.blocked} onClick={() => onChoose(false)}>{request.blocked ? "Close" : "Cancel"}</button>
        {!request.blocked && <button type="button" className={request.harmless ? "primary" : "danger"} autoFocus={!used} onClick={() => onChoose(true)}>{request.confirmLabel || "Delete"}{used ? " anyway" : ""}</button>}
      </footer>
    </section>
  </ModalLayer>;
}

export function showDeleteDialog(request: DeleteRequest): Promise<boolean> {
  return new Promise(resolve => {
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    root.render(<DeleteReferencesDialog request={request} onChoose={(confirmed, open) => {
      root.unmount();
      host.remove();
      resolve(confirmed);
      if (open?.location) request.onOpen?.(open.location);
    }}/>);
  });
}
