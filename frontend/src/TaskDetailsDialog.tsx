import { useState } from "react";
import { X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { callMapPath } from "./callMap";
import { taskCallers, taskCalls, type LinkedTask } from "./taskCalls";
import { starterMode } from "./taskEntry";
import { receivedPropertyNames } from "./callProperties";
import "./environment-compare.css";

type Task = LinkedTask & { description?: string; tracked_fields?: unknown[]; task_variables?: unknown[] };

export default function TaskDetailsDialog({ tasks, taskId, onOpen, onSave, onClose }: {
  tasks: Task[]; taskId: string; onOpen: (taskId: string, activityId?: string) => void; onSave: (description: string) => void; onClose: () => void;
}) {
  const task = tasks.find(item => item.id === taskId);
  const [description, setDescription] = useState(task?.description || "");
  if (!task) return null;
  const changed = description !== (task.description || "");
  const close = () => { if (!changed || confirm("Discard your changes to the description?")) onClose(); };
  const open = (id: string, activityId?: string) => { if (changed) onSave(description); onOpen(id, activityId); };
  const callers = taskCallers(tasks, taskId), calls = taskCalls(tasks, task);
  const sent = task.kind === "subtask" ? receivedPropertyNames(task, tasks) : [];
  const event = task.activities.find(activity => activity.type !== "start" && starterMode(activity));
  return <ModalLayer onEscape={close}>
    <form className="environment-compare task-details" role="dialog" aria-modal="true" aria-labelledby="task-details-title" style={{ width: "min(40rem, 100%)" }}
      onSubmit={submit => { submit.preventDefault(); if (changed) onSave(description); onClose(); }}>
      <header><h2 id="task-details-title">{task.name}</h2>
        <button type="button" aria-label="Close task details" onClick={close}><X aria-hidden="true"/></button></header>
      <main>
        <dl>
          <dt>Type</dt><dd>{task.kind === "subtask" ? "Sub Task" : `Starter Task${event ? ` · starts with ${event.name}` : ""}`}</dd>
          <dt>Package</dt><dd>{task.package_path || "Default"}</dd>
          <dt>Task ID</dt><dd>{task.id}</dd>
          <dt>Contents</dt><dd>{task.activities.length} activities · {task.task_variables?.length || 0} task variables · {task.tracked_fields?.length || 0} tracked fields</dd>
          {sent.length > 0 && <><dt>Properties</dt><dd>{sent.join(", ")} (sent by callers)</dd></>}
        </dl>
        <label>Description<textarea autoFocus value={description} maxLength={2000} placeholder="What this task does, for the people who open it next"
          onChange={change => setDescription(change.target.value)}/></label>
        <section><b>Called by</b>{callers.length ? <ul>{callers.map(call => <li key={`${call.task.id}:${call.activityId}`}>
          <button type="button" className="call-map-link" disabled={!!call.task.library_origin} onClick={() => open(call.task.id, call.activityId)}>{callMapPath(call.task)} · {call.activity}</button></li>)}</ul>
          : <p>{task.kind === "subtask" ? "No activity calls this Sub Task." : "A Starter Task is started by its event, not by other tasks."}</p>}</section>
        <section><b>Calls</b>{calls.length ? <ul>{calls.map((call, index) => {
          const target = tasks.find(item => item.id === call.target)!;
          return <li key={index}><button type="button" className="call-map-link" disabled={!!target.library_origin} onClick={() => open(target.id)}>{callMapPath(target)} · {call.activity}</button></li>;
        })}</ul> : <p>This task calls no Sub Task.</p>}</section>
      </main>
      <footer><button type="button" onClick={close}>Cancel</button><button type="submit" disabled={!changed}>Save description</button></footer>
    </form>
  </ModalLayer>;
}
