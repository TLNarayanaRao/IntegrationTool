const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

test('deployment editor respects permissions, sends typed overrides and clears edit state', () => {
  const model = {names:['Codes','Regions'], environment:'qa', packageId:'demo:1', revision:4,
    tables:{Codes:{CA:'Canada'}}};
  const fields = {content:{addEventListener(){}}, lookupTable:{value:'Codes'}, lookupRows:{}, lookupKey:{}, lookupType:{}, lookupValue:{focus(){}},
    lookupForm:{reset(){this.onreset()},querySelector(){return {}}}};
  const requests = [];
  const c = vm.createContext({
    state:{session:{teamKind:'delivery',roles:['Viewer']}},
    document:{addEventListener(){}}, q:id=>fields[id.slice(1)], esc:String, confirm:()=>true, toast(){},
    api:(path,options)=>requests.push({path,body:JSON.parse(options.body)})
  });
  vm.runInContext(fs.readFileSync(__dirname+'/../web/control-desk.js','utf8'), c);
  assert.doesNotMatch(c.deskLookupEditor({},model),/lookupForm/);
  c.state.session.roles=['Application Manager'];
  assert.match(c.deskLookupEditor({},model),/lookupForm/);
  c.deskBindLookups('app',model);
  const submit=()=>fields.lookupForm.onsubmit({preventDefault(){}});
  fields.lookupRows.onclick({target:{closest:()=>({dataset:{edit:'0'},hasAttribute:()=>false})}});
  assert.equal(fields.lookupValue.value,'Canada');
  fields.lookupType.value='Boolean';
  fields.lookupValue.value='false';
  submit();
  assert.deepEqual(requests[0],{path:'/api/deployments/app/lookup-tables',
    body:{environment:'qa', packageId:'demo:1',revision:4,table:'Codes',key:'CA',value:false,action:'update'}});
  fields.lookupTable.value='Regions';
  fields.lookupTable.onchange();
  assert.equal(fields.lookupKey.readOnly,false);
  fields.lookupKey.value='US';
  fields.lookupType.value='Number';
  fields.lookupValue.value='bad';
  submit();
  assert.equal(requests.length,1);
  fields.lookupValue.value='0';
  submit();
  assert.equal(requests[1].body.value,0);
  assert.equal(requests[1].body.action,'add');
  assert.equal(requests[1].body.table,'Regions');
});
