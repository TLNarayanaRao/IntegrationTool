import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const read = name => readFile(new URL(name, import.meta.url), "utf8");
const source = ts.transpileModule(await read("../src/routerSample.ts"), {compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText;
const {configureRouterSample, isRouterSample, routerTemplateFile} = await import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);
const sample = JSON.parse(await read("../public/samples/router-main-template.json"));
const registry = JSON.parse(await read("../src/starterOperations.json"));
const configure = (type, operation, label = type) => configureRouterSample(sample, {type,operation,label}, () => ({}));

test("the gallery recognizes the Router template even under a different catalog ID", () => {
  assert.equal(isRouterSample({id:"renamed-template",file:routerTemplateFile + "?version=2"}),true);
  assert.equal(isRouterSample({id:"router-main-template",file:"/samples/moved.json"}),true);
  assert.equal(isRouterSample({id:"unrelated",file:"/samples/variable-scopes.json"}),false);
});

test("every continuous and web starter replaces only the Router entry flow", () => {
  const original = structuredClone(sample);
  for (const [type, operations] of Object.entries({...registry.continuous,...registry.http})) {
    for (const operation of operations) {
      const prepared = configure(type,operation);
      const router = prepared.tasks.find(task=>task.id==="router");
      assert.equal(router.kind,"starter");
      assert.equal(router.activities[0].type,type);
      assert.equal(router.activities[0].config.operation,operation);
      assert.deepEqual(router.transitions.map(({source,target})=>[source,target]),router.activities.slice(1).map((node,i)=>[router.activities[i].id,node.id]));
      assert.deepEqual(prepared.tasks.filter(task=>task.id!=="router"), original.tasks.filter(task=>task.id!=="router"));
      assert.equal(prepared.active_task_id,"router");
    }
  }
  assert.deepEqual(sample, original);
});

test("broker confirmations use the selected starter handle after Main", () => {
  const project = configure("kafka","receive","Kafka Receive Message");
  const router = project.tasks.find(task=>task.id==="router");
  assert.equal(router.activities[0].config.enableAutoCommit,false);
  assert.equal(router.activities[1].config.inputMappings.jsonString,"${activities.Kafka-Receive-Message.output.messages.0.data}");
  assert.equal(router.activities[3].config.inputMappings.ackId,"${activities.Kafka-Receive-Message.output.ackId}");
  assert.equal(router.activities[2].id,"Call-Main");
  const sqs=configure("basic","sqs_receive","SQS Receive Message").process;
  assert.equal(sqs.activities[0].config.queueUrl,sqs.activities[3].config.queueUrl);
});

test("web starters reply to the caller and the scheduler remains local and finite", () => {
  const http = configure("rest","receiver","REST API Receiver");
  assert.equal(http.resources.at(-1).config.host,"127.0.0.1");
  assert.equal(http.process.activities[0].config.methods,"POST");
  assert.equal(http.process.activities.at(-1).type,"http_response");
  assert.equal(http.process.activities.at(-1).config.inputMappings.body,"${activities.Call-Main.output}");
  const timer = configure("timer","schedule","Scheduler").process;
  assert.equal(timer.activities[0].config.repeatEnabled,false);
  assert.equal(timer.activities[0].config.runOnceOnLocalStart,true);
  assert.equal(timer.activities.some(activity=>activity.type==="confirm"),false);
});
