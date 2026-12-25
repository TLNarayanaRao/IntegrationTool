import fs from 'node:fs';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const source=await readFile(new URL('../src/taskEditors.ts',import.meta.url),'utf8');
const code=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText;
const {closeTaskEditors,rememberClosedTaskEditors,unsavedTaskIds,trackTaskChanges,discardedActivityNames,discardTaskChanges,projectContent}=await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);

test('closing the only editor leaves no active editor and does not reopen a task',()=>{
 assert.deepEqual(closeTaskEditors(['a'],'a','a','one'),{openIds:[],activeTaskId:null});
 assert.deepEqual(closeTaskEditors([],'a','a','one'),{openIds:[],activeTaskId:null});
});
test('Close All empties every editor, including when the active task was already closed',()=>{
 assert.deepEqual(closeTaskEditors(['a','b','c'],'b','b','all'),{openIds:[],activeTaskId:null});
 assert.deepEqual(closeTaskEditors(['b'],'a','a','all'),{openIds:[],activeTaskId:null});
});
test('closing active and background tabs selects only an already open neighbour',()=>{
 const ids=['a','b','c'];
 assert.deepEqual(closeTaskEditors(ids,'b','b','one'),{openIds:['a','c'],activeTaskId:'c'});
 assert.deepEqual(closeTaskEditors(ids,'c','a','one'),{openIds:['b','c'],activeTaskId:'c'});
 assert.deepEqual(ids,['a','b','c']);
});
test('close left, right and others preserve their intended editors',()=>{
 const ids=['a','b','c'];
 assert.deepEqual(closeTaskEditors(ids,'a','b','left'),{openIds:['b','c'],activeTaskId:'b'});
 assert.deepEqual(closeTaskEditors(ids,'b','b','right'),{openIds:['a','b'],activeTaskId:'b'});
 assert.deepEqual(closeTaskEditors(ids,'a','b','others'),{openIds:['b'],activeTaskId:'b'});
});
test('recently closed tabs favor the active tab on bulk close and keep a bounded history',()=>{
 const previous=Array.from({length:15},(_,i)=>`older-${i}`);
 const history=rememberClosedTaskEditors(previous,['a','b','c'],[],'b');
 assert.deepEqual(history.slice(0,4),['b','c','a','older-0']);
 assert.equal(history.length,15);
 assert.deepEqual(rememberClosedTaskEditors(['b','a'],['b','c'],['b'],'c'),['c','a']);
});

test('closing a task tab detects any change, including a moved icon and a new task',()=>{
  const saved=[{id:'a',activities:[{id:'s',x:1,y:2}]},{id:'b',activities:[]}];
  const moved=[{id:'a',activities:[{id:'s',x:9,y:2}]},{id:'b',activities:[]},{id:'n',activities:[]}];
  assert.deepEqual(unsavedTaskIds(['a','b','n','gone'],moved,saved),['a','n']);
  assert.deepEqual(unsavedTaskIds(['a'],[{activities:[{y:2,x:1,id:'s'}],id:'a'}],saved),[],'key order is not a change');
});

test('discarding restores only the closed tasks and never leaves a project without tasks',()=>{
  const saved=[{id:'a',v:1},{id:'b',v:1}];
  const project={name:'p',active_task_id:'n',tasks:[{id:'a',v:2},{id:'b',v:2},{id:'n',v:1}]};
  assert.deepEqual(discardTaskChanges(project,['a','n'],saved),{name:'p',active_task_id:'a',tasks:[{id:'a',v:1},{id:'b',v:2}]});
  assert.equal(discardTaskChanges({active_task_id:'n',tasks:[{id:'n'}]},['n'],saved).tasks.length,1);
});

test('switching tasks or the runtime copy of a task does not count as an unsaved change',()=>{
  const saved={name:'p',tasks:[{id:'a',x:1}],active_task_id:'a',process:{id:'a'}};
  assert.equal(projectContent({name:'p',tasks:[{id:'a',x:1}],active_task_id:'b',process:undefined}),projectContent(saved));
  assert.notEqual(projectContent({...saved,tasks:[{id:'a',x:2}]}),projectContent(saved));
});

test('the unsaved dot follows edits, undo and saving, and matches the close prompt',()=>{
  const changed=trackTaskChanges();
  const saved=[{id:'a',activities:[{id:'s',x:1}]},{id:'b',activities:[]}];
  const ids=(tasks,source)=>[...changed(tasks,source)];
  const opened=structuredClone(saved),snapshot=JSON.stringify({tasks:saved});
  assert.deepEqual(ids(opened,snapshot),[],'nothing changed when opened');
  const moved=[{...opened[0],activities:[{id:'s',x:9}]},opened[1],{id:'n',activities:[]}];
  assert.deepEqual(ids(moved,snapshot),['a','n'],'an edited and a new task');
  assert.deepEqual(ids(moved,snapshot),unsavedTaskIds(['a','b','n'],moved,saved));
  assert.deepEqual(ids([opened[0],opened[1]],snapshot),[],'undo clears the dot');
  assert.deepEqual(ids(moved,JSON.stringify({tasks:moved})),[],'saving clears the dot without another edit');
  assert.deepEqual(ids(moved,saved),['a','n'],'a project that was never saved compares with how it was opened');
});

test('task tabs and Project Explorer both show the dot',async()=>{
  const main=fs.readFileSync(new URL('../src/main.tsx',import.meta.url),'utf8');
  assert.match(main,/<span>\{openTask\.name\}<\/span>\{taskChangeDot\(taskId\)\}/);
  assert.match(main,/title=\{t\.name\}>\{t\.name\}<\/span>\{taskChangeDot\(t\.id\)\}/);
  assert.match(main,/aria-label="Unsaved changes" title="Unsaved changes">●/);
});

test('discarding a task also gives project tests the saved activity names back',()=>{
  const names=(ids,...log)=>[...discardedActivityNames(ids,log.map(([task,from,to])=>({task,from,to})))].map(([id,map])=>[id,Object.fromEntries(map)]);
  assert.deepEqual(names(['a'],['a','Map','Order'],['b','Log','Audit']),[['a',{Order:'Map'}]],'only discarded tasks');
  assert.equal(names(['a'],['a','Map','Two'],['a','Two','Three'])[0][1].Three,'Map','renamed twice');
  const swapped=names(['a'],['a','Map','Tmp'],['a','Send','Map'],['a','Tmp','Send'])[0][1];
  assert.deepEqual([swapped.Send,swapped.Map],['Map','Send'],'swapped names');
  assert.deepEqual(names(['a'],['a','Map','Two'],['a','Two','Map'])[0][1],{Two:'Map'},'renamed back');
  assert.deepEqual(names(['a']),[]);
  const main=fs.readFileSync(new URL('../src/main.tsx',import.meta.url),'utf8');
  assert.match(main,/remapSuiteActivities\(current\.test_suites, discardedActivityNames\(unsaved, renames\)\)/);
  assert.match(main,/activityRenames\.current\.log\.push\(/);
});
