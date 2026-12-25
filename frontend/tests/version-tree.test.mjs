import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const read=name=>readFile(new URL('../src/'+name,import.meta.url),'utf8');
const load=async name=>import('data:text/javascript;base64,'+Buffer.from(ts.transpileModule(await read(name),{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText).toString('base64'));
const {diffProjects}=await load('projectVersions.ts');
const {buildVersionTree,countChanges,versionHeadline,readable}=await load('versionTree.ts');
const node=(id,x,config={},type='mapper')=>({id,name:id,type,position:{x,y:0},config});
const project=()=>({name:'Orders',active_task_id:'main',process:{id:'main'},test_suites:{},resources:[{id:'r',name:'EMS',type:'ems',config:{host:'a',password:'one'}}],schemas:[],
  properties:{local:[{key:'url',value:'x'},{key:'pw',value:'s1',data_type:'password'}]},
  tasks:[{id:'main',name:'Main',kind:'starter',activities:[node('Start',0,{},'start'),node('Map',100,{inputMappings:{id:'1',old:'2'},maxRetry:3}),node('Log',200,{message:'hi'},'log')],
    transitions:[{id:'e1',source:'Start',target:'Map',type:'success'}],groups:[]},{id:'sub',name:'Audit',kind:'subtask',activities:[node('Begin',0)],transitions:[]}]});
const outline=(nodes,depth=0)=>nodes.flatMap(item=>[`${'  '.repeat(depth)}${item.label}${item.change?` [${item.change}]`:''}`,...item.actions.map(action=>`${'  '.repeat(depth+1)}- ${action}`),...outline(item.children,depth+1)]);

test('the internal copy of a task is never listed as a change',()=>{
  const after=project();after.process={id:'sub',name:'other'};after.active_task_id='sub';
  assert.deepEqual(diffProjects(project(),after),[]);
  assert.equal(versionHeadline(buildVersionTree([])),'No changes');
});

test('changes are a tree of tasks, activities and what was done to them',()=>{
  const after=project(),main=after.tasks[0];
  main.activities[1]=node('Map',140,{inputMappings:{id:'9',total:'3'},maxRetry:5});
  main.activities[2]={...node('Write-Audit',200,{message:'hi'},'log')};
  main.activities.push(node('End',300,{},'end'));
  main.transitions.push({id:'e2',source:'Map',target:'Write-Audit',type:'success'});
  after.tasks.splice(1,1);
  after.resources[0].config={host:'b',password:'two'};
  after.properties.local=[{key:'url',value:'y'},{key:'pw',value:'s2',data_type:'password'}];
  after.test_suites={Smoke:{cases:[]}};
  const tree=buildVersionTree(diffProjects(project(),after),activity=>activity.type.toUpperCase());
  assert.deepEqual(outline(tree),['Tasks',
    '  Main [changed]','    Map [changed]','      - Changed the mapping of id','      - Removed the mapping of old','      - Mapped total','      - Max retry: “3” → “5”','      - Moved on the canvas',
    '    Write-Audit [renamed]','      - Renamed from Log','    End [added]','    Transitions and loops [changed]','      - Transition Map → Write-Audit added',
    '  Audit [removed]','    Begin [removed]',
    'Connections','  EMS [changed]','    - Host: “a” → “b”','    - Password changed',
    'Properties','  local.properties','    url [changed]','      - Value: “x” → “y”',
    'Project','  MYPYUnit tests [changed]','    - Test suite Smoke added']);
  assert.equal(tree[0].children[0].children[0].detail,'MAPPER');
  assert.equal(countChanges(tree),8);
  assert.equal(versionHeadline(tree),'Main, Audit, EMS and 2 more');
  assert.doesNotMatch(JSON.stringify(outline(tree)),/s1|s2|one|two/,'secret values are not shown');
});

test('a rename alone does not report its own transitions, and rewiring does',()=>{
  const after=project(),main=after.tasks[0];
  main.activities[1]={...main.activities[1],id:'Compose',name:'Compose'};main.transitions[0].target='Compose';
  const tree=buildVersionTree(diffProjects(project(),after));
  assert.deepEqual(outline(tree),['Tasks','  Main [changed]','    Compose [renamed]','      - Renamed from Map']);
  assert.equal(countChanges(tree),1);
  main.transitions[0].target='Log';
  assert.ok(outline(buildVersionTree(diffProjects(project(),after))).includes('      - Transition Start → Compose now goes Start → Log'));
  assert.equal(readable('max_retryCount'),'Max retry count');
});

test('Version History compares a version with the one before it and with now',async()=>{
  const dialog=await read('ProjectVersionsDialog.tsx');
  assert.match(dialog,/previous \? load\(previous\.id\) : null/);
  assert.match(dialog,/Changed in this version/);assert.match(dialog,/Changed since, until now/);
  assert.match(dialog,/disabled=\{!detail \|\| !changes\.length \|\| readOnly\}/);
});
