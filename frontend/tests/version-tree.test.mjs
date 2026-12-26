import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const read=name=>readFile(new URL('../src/'+name,import.meta.url),'utf8');
const load=async name=>import('data:text/javascript;base64,'+Buffer.from(ts.transpileModule(await read(name),{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText).toString('base64'));
const {diffProjects,changeTexts}=await load('projectVersions.ts');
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
    'Properties','  local.properties','    url [changed]','      - Value: “x” → “y”','    pw [changed]','      - Value changed',
    'Project','  MYPYUnit tests [changed]','    - Test suite Smoke added']);
  assert.equal(tree[0].children[0].children[0].detail,'MAPPER');
  assert.equal(countChanges(tree),9);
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

test('a changed password is listed, and no secret is shown in the exact differences',()=>{
  const after=project();
  after.properties.local[1].value='s2';after.resources[0].config.password='two';
  after.tasks[0].activities[1].config.inputMappings.apiKey='typed-key';after.tasks[0].activities[2].config.token='${properties.pw}';
  const changes=diffProjects(project(),after),texts=changes.map(change=>changeTexts(change).join('\n')).join('\n');
  assert.deepEqual(changes.map(change=>change.kind).sort(),['Activity','Activity','Connection','Property']);
  assert.deepEqual(outline(buildVersionTree(changes)).filter(line=>/pw|Value/.test(line)).map(line=>line.trim()),['pw [changed]','- Value changed']);
  for(const secret of ['"one"','"two"','"s1"','"s2"','typed-key'])assert.ok(!texts.includes(secret),secret);
  assert.equal(texts.match(/\(new value\)/g).length,2);
  assert.ok(texts.includes('${properties.pw}'));
  // A property that becomes a password hides the text it had before.
  const typed=project();typed.properties.local[0].data_type='password';
  assert.ok(!changeTexts(diffProjects(project(),typed)[0]).join().includes('"x"'));
});

test('the End that Studio adds to a task keeps the same transition id on every load',async()=>{
  const main=(await read('main.tsx')).replace(/\r\n/g,'\n'),start=main.indexOf('function freeTransitionId('),end=main.indexOf('\nconst xmlEscape',start);
  const code=ts.transpileModule(main.slice(start,end),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
  const ensure=new Function('isTaskTerminal','uniqueActivityName','advancedDefaults',code+';return ensureTaskEnd;')(item=>item.type==='end',name=>name,()=>({}));
  const task={id:'t',activities:[node('A',0),node('B',0)],transitions:[{id:'t-end-edge-B',source:'A',target:'A'}]};
  assert.deepEqual(ensure(task).transitions.map(item=>[item.id,item.source,item.target]),[['t-end-edge-B','A','A'],['t-end-edge-B-2','B','End']]);
  assert.deepEqual(ensure(task),ensure(task));
});
