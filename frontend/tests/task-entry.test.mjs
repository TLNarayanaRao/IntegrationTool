import assert from "node:assert/strict";
import test from "node:test";
import ts from "typescript";
import { entrySource } from "./starter-source.mjs";

const code = ts.transpileModule(entrySource, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { starterMode, taskEntryMode } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

const start = { id: "start", type: "start" };
const end = { id: "end", type: "end" };
const receiver = { id: "receiver", type: "kafka", config: { operation: "get" } };

test("a legacy starter with a plain Start is displayed as a subtask", () => {
  assert.equal(taskEntryMode({ kind: "starter", activities: [start, end], transitions: [{ target: "end" }] }), "subtask");
});

test("only a receiver at the task entry point makes it an event starter", () => {
  assert.equal(taskEntryMode({
    kind: "starter", activities: [start, receiver, end], transitions: [{ target: "receiver" }, { target: "end" }],
  }), "subtask");
  assert.equal(taskEntryMode({ kind: "starter", activities: [receiver, end], transitions: [{ target: "end" }] }), "starter");
});

test("a callable task with Start is still a subtask", () => {
  assert.equal(taskEntryMode({ kind: "subtask", activities: [start, end], transitions: [{ target: "end" }] }), "subtask");
});

test("an AI Build draft starter keeps its starter tab and explorer identity", () => {
  const placeholder = { ...start, config: { aiTransportPlaceholder: { role: "source", protocol: "AcmeBus" } } };
  assert.equal(taskEntryMode({ kind: "starter", activities: [placeholder, end], transitions: [{ target: "end" }] }), "starter");
});

test("the starter contract distinguishes one-shot receives from listeners", () => {
  assert.equal(starterMode({ type: "pubsub", config: { operation: "pull" } }), undefined);
  assert.equal(starterMode({ type: "jms", config: { operation: "wait_request" } }), undefined);
  assert.equal(starterMode({ type: "amqp", config: { operation: "receive" } }), "listener");
  assert.equal(starterMode({ type: "basic", config: { operation: "sqs_receive" } }), "listener");
  assert.equal(starterMode({ type: "timer", config: { operation: "schedule" } }), "schedule");
});
