import { Fragment, useMemo, useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { callMap, callMapPath, type CallMapTask } from "./callMap";
import "./environment-compare.css";

const notes = { recursion: "Calls itself again", repeated: "Its calls are listed above", missing: "Subtask not found", dynamic: "Chosen while running" };

export default function CallMapDialog({ tasks, onOpen, onClose }: {
  tasks: CallMapTask[]; onOpen: (taskId: string, activityId?: string) => void; onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const map = useMemo(() => callMap(tasks), [tasks]);
  const words = query.trim().toLowerCase();
  const visible = map.rows.map((row, index) => ({ row, index })).filter(({ row }) => !words ||
    `${row.task ? callMapPath(row.task) : row.detail || ""} ${row.caller?.name || ""}`.toLowerCase().includes(words));
  return <ModalLayer onEscape={onClose}>
    <section className="environment-compare" role="dialog" aria-modal="true" aria-labelledby="call-map-title">
      <header><h2 id="call-map-title">Call Map</h2>
        <button type="button" aria-label="Close Call Map" onClick={onClose}><X aria-hidden="true"/></button></header>
      <div className="environment-compare-controls">
        <label>Find task<input type="search" value={query} onChange={event => setQuery(event.target.value)}/></label>
      </div>
      <main>
        {!visible.length ? <p>{map.rows.length ? "No matching tasks." : "This project has no tasks."}</p>
          : <table><thead><tr><th scope="col">Task</th><th scope="col">Called by activity</th><th scope="col">Note</th></tr></thead>
              <tbody>{visible.map(({ row, index }, position) => <Fragment key={row.key}>
                {index >= map.firstUnreached && (position === 0 || visible[position - 1].index < map.firstUnreached) &&
                  <tr><th scope="colgroup" colSpan={3}>Not reached from any Starter</th></tr>}
                <tr data-note={row.note}>
                  <td style={{ paddingLeft: 8 + Math.min(row.depth, 12) * 20 }}>{row.task
                    ? <button type="button" className="call-map-link" title={callMapPath(row.task)} onClick={() => onOpen(row.task!.id)}>{row.task.name}</button>
                    : row.detail || "Not set"}</td>
                  <td>{row.caller && <button type="button" className="call-map-link" onClick={() => onOpen(row.caller!.taskId, row.caller!.activityId)}>{row.caller.name}</button>}</td>
                  <td>{row.note ? notes[row.note] : row.depth === 0 ? row.task?.kind === "subtask" ? "Subtask" : "Starter" : ""}</td>
                </tr></Fragment>)}</tbody></table>}
      </main>
      <footer>
        <small role="status">{tasks.length} tasks · {map.unreached} not reached from a Starter · {map.missing} missing · {map.recursion} recursive</small>
        <button type="button" onClick={onClose}>Close</button>
      </footer>
    </section>
  </ModalLayer>;
}
