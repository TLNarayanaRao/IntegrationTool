"""Run generated archives outside Studio to verify DataCompose/Input execution parity."""
import asyncio
import errno
import json
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import contextmanager
from pathlib import Path


# Exercise external XML contracts with neutral fixture namespaces.
BW = '{https://legacy.example.test/bpel/2007/extensions}'
BW_ACTIVITY = '{https://legacy.example.test/bw/model/core/bwext}BWActivity'
JNDI = '{https://legacy.example.test/amf/models/sharedresource/jndi}'
HTTP_CLIENT_NS = 'https://legacy.example.test/bw/models/sharedresource/httpclient'
HTTP_SERVER_NS = 'https://legacy.example.test/bw/models/sharedresource/httpconnector'
JDBC_NS = 'https://legacy.example.test/amf/models/sharedresource/jdbc'


from app.raw_python import engine_python_files


@contextmanager
def archive_slot():
    """Bound simultaneous Windows cold starts across independent test shards."""
    if sys.platform != 'win32':
        yield
        return
    import msvcrt
    directory = Path(__file__).parent / '__pycache__'
    directory.mkdir(exist_ok=True)
    # Byte-range locks are released by the OS even if a test worker is killed.
    with (directory / 'mapper-archive-slots.lock').open('a+b') as slots:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            for offset in range(2):
                slots.seek(offset)
                try:
                    msvcrt.locking(slots.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    continue
                try:
                    yield
                finally:
                    slots.seek(offset)
                    msvcrt.locking(slots.fileno(), msvcrt.LK_UNLCK, 1)
                return
            time.sleep(0.05)
    raise TimeoutError('No free archive test slot within 90 seconds')


def run_archive(command, directory, payload):
    # Keep queue time separate from the hard per-process limit. Disposable
    # checkouts never reuse bytecode, so skip writing hundreds of cache files.
    with archive_slot():
        return subprocess.run([command[0], '-B', *command[1:], '--task', 'main', '--input', json.dumps(payload)],
                              cwd=directory, capture_output=True, text=True, timeout=30)


class PythonMapperParityTests(unittest.TestCase):
    def test_filtered_nested_loops_preserve_dragged_paths_and_fallbacks(self):
        from app.main import mapper_test
        sample = {'orders': [
            {'id':'A','lines':[{'sku':'x','qty':0},{'sku':'y','qty':2}]},
            {'id':'B','lines':[{'sku':'z','qty':3}]},
            {'id':'C','lines':[]}]}
        rules = [
            dict(target='out',operator='for-each',source='sortBy(${input.orders},"id","desc")'),
            dict(target='out.id',source='${input.orders.id}'),
            dict(target='out.rows',operator='for-each',source='filterBy(current()/lines,"qty","gt",0)'),
            dict(target='out.rows.sku',source='${input.orders.lines.sku}'),
            dict(target='out.rows.n',source='position()'),
            dict(target='out.rows.parent',source='parent-item()/id'),
            dict(target='out.rows.label',source='default(${input.orders.lines.label}, "none")',omitMissing=True),
            dict(target='out.rows.absent',source='${input.orders.lines.label}',omitMissing=True)]
        expected = {'out': [{'id':'C','rows':[]},
            {'id':'B','rows':[{'sku':'z','parent':'B','n':1,'label':'none'}]},
            {'id':'A','rows':[{'sku':'y','parent':'A','n':1,'label':'none'}]}]}
        self.assertEqual(mapper_test({'input':sample,'mappings':rules})['output'],expected)
        fields = {'result.'+r['target']:{'$rule':r.get('operator','direct'),'source':r['source'],
                                        'omitMissing':r.get('omitMissing',False)} for r in rules}
        for project in (self.project(rules),self.project(input_mappings=fields)):
            self.assert_studio(project,sample,expected)
            self.assert_exports(project,sample,expected,test_zip=True)

    def test_structured_collection_identity_in_mapping_and_end(self):
        from app.main import mapper_test
        sample = {'values':[True, 1, 1.0, False, 0, '1', None, None],
                  'rows':[{'id':1,'tags':['x', False]}, {'tags':['x', False],'id':1.0},
                          {'id':1,'tags':['x', 0]}],
                  'left':[{'id':True},{'id':1},{'id':None}],
                  'right':[{'ref':1.0,'name':'one'},{'ref':None,'name':'none'}]}
        expressions = {
            'unique':'distinctValues(${input.rows})',
            'groups':'group(${input.values})',
            'offset':'indexOf(${input.values}, 1)',
            'equalFlags':'deepEqual(${input.rows[1]}, ${input.rows[3]})',
            'joined':'joinBy(${input.left}, ${input.right}, "id", "ref")',
        }
        expected = {'unique':[sample['rows'][0],sample['rows'][2]],
                    'groups':[[True],[1,1.0],[False],[0],['1'],[None,None]],
                    'offset':1, 'equalFlags':False, 'joined':[{'id':1,'ref':1.0,'name':'one'}]}
        mappings = [dict(target=k,source=v) for k,v in expressions.items()]
        preview = mapper_test({'input':sample, 'mappings':mappings})
        self.assertEqual(json.dumps(preview['output'],sort_keys=True),json.dumps(expected,sort_keys=True))
        project = self.project(mappings, {'result.composed':'${last}',
            **{'result.fields.'+k:v for k,v in expressions.items()}})
        result = {'composed':expected,'fields':expected}
        self.assert_studio(project,sample,result)
        self.assert_exports(project,sample,result,test_zip=True)

    @staticmethod
    def function_matrix():
        catalog = Path(__file__).parents[2] / 'frontend/src/mapper-function-examples.json'
        examples = json.loads(catalog.read_text(encoding='utf-8'))
        sample, expressions, expected, tables = {}, {}, {}, {}
        for name, case in examples.items():
            for table, entries in case.get('lookupTables', {}).items():
                tables.setdefault(table, {}).update(entries)
            sample[name] = {'v' + str(i): value for i, value in enumerate(case['args'])}
            args = ', '.join('${input.' + name + '.' + key + '}' for key in sample[name])
            call = f'{name}({args})'
            expressions[name] = f'exists({call})' if case.get('variable') else call
            expected[name] = True if case.get('variable') else case['result']
        for name, args in [('ifThenElse', 'true, "ok"'), ('default', '"ok"'), ('coalesce', 'null, "ok"')]:
            expressions[name+'Lazy'] = f'{name}({args}, requireLookup("missing", "countries"))'
            expected[name+'Lazy'] = 'ok'
        return sample, expressions, expected, tables

    def test_catalog_across_activity_input_resolvers(self):
        from typing import get_args
        from app.models import Activity, ActivityKind
        from app.runtime import WorkflowRuntime
        sample, expressions, expected, tables = self.function_matrix()
        ctx = dict(input=sample, last=sample, properties={}, vars={}, activities={})
        runtime = WorkflowRuntime()
        for kind in get_args(ActivityKind):
            with self.subTest(activity=kind):
                activity = Activity(id=kind, name=kind, type=kind, config={
                    'inputMappings': {**expressions, 'draft': {'$rule':'direct', 'pending':True, 'source':'divide(1,0)'},
                                      'testLabel':'item-${input.testId}-${input.testId}'}, 'lookupTables': tables})
                ctx['input']['testId'] = 0
                cfg = runtime.resolve_activity_config(activity, ctx)
                self.assertEqual(cfg['testLabel'], 'item-0-0')
                self.assertNotIn('draft', cfg)
                self.assertEqual({key:cfg[key] for key in expressions}, expected)
        with self.assertRaisesRegex(RuntimeError, 'countries.*not found'):
            runtime.resolve('lookupTable("US", "countries")', ctx)

    def test_catalog_in_datacompose_and_end_in_engine_python(self):
        sample, expressions, expected, tables = self.function_matrix()
        project = self.project([dict(target=k, source=v) for k,v in expressions.items()],
            {'result.composed':'${last}', **{'result.input.'+k:v for k,v in expressions.items()}})
        for activity in project['tasks'][0]['activities'][1:]:
            activity['config']['lookupTables'] = tables
        result = {'composed':expected, 'input':expected}
        self.assert_studio(project, sample, result)
        self.assert_exports(project, sample, result, test_zip=True)

    def project(self, mappings=None, input_mappings=None):
        activities = [dict(id='Start', name='Start', type='start', config={})]
        if mappings is not None:
            activities.append(dict(id='DataCompose', name='DataCompose', type='mapper', config={'mappings': mappings}))
        activities.append(dict(id='End', name='End', type='end', config={'inputMappings': input_mappings or {}}))
        return dict(id='parity', name='Parity', resources=[], tasks=[dict(
            id='main', name='Main', kind='starter', groups=[], activities=activities,
            transitions=[dict(id=f't{i}', source=a['id'], target=b['id'])
                         for i, (a, b) in enumerate(zip(activities, activities[1:]))])])

    def test_named_xpath_properties_survive_profile_filtering(self):
        from app.raw_python import _profile_closure
        project = self.project([{'target':'one', 'source': """xpath1("project:getModuleProperty('region')")"""}],
            {'result.first':'${last.one}', 'result.second':r'xpath2("project:getModuleProperty(\"region\")")'})
        profile = [{'key':'region', 'value':'us-east', 'data_type':'string'},
                   {'key':'unused', 'value':'unrelated', 'data_type':'string'}]
        self.assertEqual(_profile_closure(project, {'local':profile})['local'], profile[:1])
        compiler = engine_python_files
        result = self.exported_result(compiler, project, {'xmlString':'<orders/>'},
                                      profiles={'local':profile}, test_zip=True)
        self.assertEqual(result, {'first':'us-east', 'second':['us-east']})

    def exported_result(self, compiler, project, payload, *, error=None, test_zip=True, profiles=None, raw_output=False):
        files = compiler(project, profiles or {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            command = [sys.executable, '-m', 'application.main']
            if raw_output: command.append('--raw-output')
            run = run_archive(command, directory, payload)
            if error:
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(error, run.stderr + run.stdout)
                return
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            if test_zip:
                archive = Path(directory) / 'application.pympkg'
                with zipfile.ZipFile(archive, 'w') as output:
                    for name, body in files.items(): output.writestr(name, body)
                isolated = Path(directory) / 'zip-run'
                isolated.mkdir()
                zipped = run_archive([sys.executable, str(archive)] + (['--raw-output'] if raw_output else []), isolated, payload)
                self.assertEqual(zipped.returncode, 0, zipped.stderr)
                self.assertEqual(json.loads(zipped.stdout), result)
            return result

    def assert_exports(self, project, payload, expected, *, test_zip=False):
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__):
            self.assertEqual(self.exported_result(compiler, project, payload, test_zip=test_zip), expected)

    def assert_studio(self, project, payload, expected, starter_event=False, *, debug_output=..., pause_on_error=True):
        from app.debugger import DebugManager
        from app.models import Project
        from app.runtime import WorkflowRuntime

        async def run():
            expected_debug = expected if debug_output is ... else debug_output
            studio_project = Project.model_validate(project)
            resources = {resource.id: resource for resource in studio_project.resources}
            runtime = WorkflowRuntime()
            result = await runtime.run(studio_project.tasks[0], payload, resources=resources, project=studio_project)
            self.assertEqual((result.status, result.output), ('completed', expected), result.logs if result.status == 'failed' else None)
            debugger = DebugManager(runtime)
            session = debugger.start(studio_project, 'main', payload, resources, {}, [], pause_on_error=pause_on_error)['sessionId']
            if starter_event:
                entry = studio_project.tasks[0].activities[0].id
                view = await debugger.trigger_event(session, result.activity_outputs[entry]['output'])
                self.assertEqual((view['status'], view['output']), ('listening', expected_debug))
            else:
                view = await debugger.action(session, 'continue')
                self.assertEqual((view['status'], view['output']), ('completed', expected_debug))

        asyncio.run(run())

    def test_concurrent_nested_parent_collections_in_all_modes(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.runtime import WorkflowRuntime
        # Build requests inside each host, avoiding platform command-line limits.
        fixtures = """
def fixture(job, size):
    orders, expected = [], []
    for i in range(size):
        value = f'{job}/{i}/' + 'x' * 512
        notes = [] if i % 5 == 0 else [{'text':value}, {'text':str(job)}]
        orders.append({'lines':[{'id':i}], 'notes':notes})
        expected.append({'lines':[{'id':i, 'notes':[
            {'value':n['text'], 'position':j} for j,n in enumerate(notes,1)]}]})
    return {'orders':orders}, {'composed':expected, 'mapped':expected}
"""
        fields = {'mapped':{'$rule':'for-each','source':'${input.orders}'},
                  'mapped.lines':{'$rule':'for-each','source':'./lines'},
                  'mapped.lines.id':'current()/id',
                  'mapped.lines.notes':{'$rule':'for-each','source':'../notes'},
                  'mapped.lines.notes.value':'${input.orders.notes.text}',
                  'mapped.lines.notes.position':'position()'}
        rules = [dict(target=path, operator=v['$rule'], source=v['source']) if isinstance(v,dict)
                 else dict(target=path, source=v) for path,v in fields.items()]
        rules[3]['source'] = 'parent-item()/notes'
        project = self.project(rules, {'result.composed':'${last.mapped}',
                                      **{'result.'+path:v for path,v in fields.items()}})
        jobs = [256, 0, 177, 321]
        scope = {}
        exec(fixtures, scope)
        fixture = scope['fixture']
        async def check():
            runtime = WorkflowRuntime()
            debug = DebugManager(runtime)
            model = Project.model_validate(project)
            async def run(job, size, debugging):
                payload, expected = fixture(job, size)
                if debugging:
                    sid = debug.start(model, 'main', payload, {}, {}, [])['sessionId']
                    view = await debug.action(sid, 'continue')
                    self.assertEqual(view['status'], 'completed')
                    output = view['output']
                else:
                    result = await runtime.run(model.tasks[0], payload, project=model)
                    self.assertEqual(result.status, 'completed', result.logs)
                    output = result.output
                self.assertEqual(output, expected)
                self.assertEqual(payload, fixture(job,size)[0])
            for mode in (False, True):
                await asyncio.gather(*(run(i,n,mode) for i,n in enumerate(jobs)))
        asyncio.run(check())
        script = fixtures + """
from application.main import run_task
import asyncio
async def job(i,n):
    payload, expected = fixture(i,n)
    output = await run_task('main', payload)
    if output != expected or payload != fixture(i,n)[0]:
        raise AssertionError(f'Unexpected output or input mutation in job {i}')
async def main(sizes):
    await asyncio.gather(*(job(i,n) for i,n in enumerate(sizes)))
""" + f'\nasyncio.run(main({jobs!r}))'
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__), tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'application.pympkg'
            with zipfile.ZipFile(archive, 'w') as bundle:
                for name, body in compiler(project, {'local':[]}).items():
                    bundle.writestr(name, body)
            command = [sys.executable, '-I', '-c', f'import sys; sys.path.insert(0, {str(archive)!r})\n{script}']
            with archive_slot():
                result = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_relative_nested_loop_keeps_dragged_field_paths_in_scope(self):
        from app.main import mapper_test

        sample = {'batch': {'id': 'B1', 'orders': [
            {'id': 'A', 'lines': [{'sku': 'a'}, {'sku': 'b'}]},
            {'id': 'B', 'lines': [{'sku': 'c'}]},
        ]}}
        expected = {'orders': [
            {'batch': 'B1', 'lines': [{'sku': 'a', 'order': 'A', 'position': 1},
                                     {'sku': 'b', 'order': 'A', 'position': 2}]},
            {'batch': 'B1', 'lines': [{'sku': 'c', 'order': 'B', 'position': 1}]},
        ]}
        rules = [
            dict(target='orders', operator='for-each', source='input.batch.orders'),
            dict(target='orders.batch', source='../id'),
            dict(target='orders.lines', operator='for-each', source='current()/lines'),
            dict(target='orders.lines.sku', source='${input.batch.orders.lines.sku}'),
            dict(target='orders.lines.order', source='${input.batch.orders.id}'),
            dict(target='orders.lines.position', source='position()'),
        ]
        self.assertEqual(mapper_test({'input': sample, 'mappings': rules})['output'], expected)
        project = self.project(rules)
        self.assert_studio(project, sample, expected)
        self.assert_exports(project, sample, expected, test_zip=True)

        mappings = {rule['target']: {'$rule': 'for-each', 'source': rule['source']}
                    if rule.get('operator') else rule['source'] for rule in rules}
        mappings['orders']['source'] = '${input.batch.orders}'
        mappings['orders.lines']['source'] = './lines'
        end_project = self.project(input_mappings=mappings)
        self.assert_studio(end_project, sample, expected)
        self.assert_exports(end_project, sample, expected, test_zip=True)

    def test_datacompose_reads_canonical_and_legacy_sap_idoc_paths(self):
        project = self.project([
            {'target': 'selectedRoot', 'source': '${last.ARTMAS05.IDOC.EDI_DC40.DOCNUM}'},
            {'target': 'legacyPath', 'source': '${last.SAPIDoc.IDOC.EDI_DC40.DOCNUM}'},
            {'target': 'canonicalPath', 'source': '${last.SAPIDoc.ARTMAS05.IDOC.EDI_DC40.DOCNUM}'},
        ])
        project['resources'] = [dict(id='sap', name='SAP', type='sap', config={'mode': 'mock'})]
        task = project['tasks'][0]
        task['activities'].insert(1, dict(id='ParseIDoc', name='ParseIDoc', type='sap', config={
            'operation': 'idoc_parser', 'idocType': 'ARTMAS05', 'resourceId': 'sap',
        }))
        task['transitions'][0]['target'] = 'ParseIDoc'
        task['transitions'].append(dict(id='parse-next', source='ParseIDoc', target='DataCompose'))
        sample = {'payload': '<ARTMAS05><IDOC><EDI_DC40><IDOCTYP>ARTMAS05</IDOCTYP>'
                             '<DOCNUM>000123</DOCNUM></EDI_DC40></IDOC></ARTMAS05>'}
        expected = dict.fromkeys(('selectedRoot', 'legacyPath', 'canonicalPath'), '000123')
        self.assert_studio(project, sample, expected)
        self.assert_exports(project, sample, expected, test_zip=True)

    def test_input_conversion_sort_children_and_variables(self):
        from app.main import mapper_test

        sample = {'records': [{'label':'b', 'rank':2}, {'label':'A', 'rank':1},
                              {'label':'C', 'rank':2}, {'label':'last', 'rank':None}]}
        loop = {'operator':'for-each', 'source':'${input.records}', 'sortBy':'current()/rank', 'sortOrder':'descending',
                'loopVariables':[{'name':'normalized', 'expression':'upper-case(./label)'},
                                 {'name':'formatted', 'expression':'concat(${vars.normalized}, "-", position())'}]}
        children = {'rows.label':'${vars.formatted}', 'rows.rank':'current-element()/rank'}
        expected = {'rows':[{'label':'B-1','rank':2}, {'label':'C-2','rank':2},
                            {'label':'A-3','rank':1}, {'label':'LAST-4','rank':None}]}
        rules = [dict(target='rows', **loop), *[dict(target=key, source=source, customChild=True) for key, source in children.items()]]
        rules[-1]['nullPolicy'] = 'keep'
        self.assertEqual(mapper_test({'input':sample, 'mappings':rules})['output'], expected)
        for project in (self.project(rules), self.project(input_mappings={
                'rows': {'$rule':'for-each', **loop}, **{key:{'$rule':'direct', 'source':value, 'customChild':True}
                                                        for key,value in children.items()}})):
            self.assert_studio(project, sample, expected)
            self.assert_exports(project, sample, expected, test_zip=True)

    def test_group_focus_is_available_without_a_target_loop(self):
        for operation in ('mapper', 'basic'):
            values = {'value': './name', 'current': 'current-element()/name', 'position': 'position()'}
            if operation == 'mapper':
                project = self.project([dict(target=key, source=source) for key, source in values.items()])
            else:
                project = self.project([])
                project['tasks'][0]['activities'][1].update(type='basic', config={
                    'operation':'assign', 'variable':'lastItem',
                    'inputMappings':{'value.' + key:source for key, source in values.items()}})
            task = project['tasks'][0]
            task['groups'] = [dict(id='items', name='Items', type='for_each', member_activity_ids=['DataCompose'],
                                   config={'source':'${input.items}', 'currentElementName':'item',
                                           'accumulateOutput':True, 'accumulatorVariable':'results'})]
            task['activities'][-1]['config']['inputMappings'] = {'items':'${vars.results}'}
            sample = {'items':[{'name':'A'}, {'name':'B'}]}
            items = [{'value':'A', 'current':'A', 'position':1}, {'value':'B', 'current':'B', 'position':2}]
            if operation == 'basic':
                items = [{'name':'lastItem', 'value':item} for item in items]
            self.assert_studio(project, sample, {'items':items})
            self.assert_exports(project, sample, {'items':items})

    def test_nested_task_groups_with_shared_boundaries_resume_and_restore_focus(self):
        project = self.project(input_mappings={'items':'${vars.results}', 'current':'${vars.currentElement}'})
        task = project['tasks'][0]
        task['activities'][1:1] = [
            dict(id='seed',name='Seed',type='basic',config={'operation':'assign', 'variable':'currentElement', 'value':'root'}),
            dict(id='probe',name='Probe',type='basic',config={'operation':'assign', 'variable':'probe', 'inputMappings':{
                'value.id':'current-element()/id', 'value.position':'position()', 'value.group':'${vars.outer.name}'}}),
        ]
        task['transitions'] = [dict(id=f'edge-{index}',source=source,target=target) for index,(source,target) in
                               enumerate(zip(('Start','seed','probe'), ('seed','probe','End')))]
        task['groups'] = [
            dict(id='outer',name='Outer',type='for_each',member_activity_ids=[],config={
                'source':'${input.groups}', 'currentElementName':'outer', 'accumulateOutput':True, 'accumulatorVariable':'results'}),
            dict(id='inner',name='Inner',type='for_each',parent_group_id='outer',member_activity_ids=['probe'],
                 config={'source':'${vars.outer.items}'}),
        ]
        sample = {'groups':[{'name':'A', 'items':[{'id':1}, {'id':2}]}, {'name':'B', 'items':[{'id':3}]}]}
        expected = {'items':[{'name':'probe','value':{'id':2,'position':2,'group':'A'}},
                             {'name':'probe','value':{'id':3,'position':1,'group':'B'}}], 'current':'root'}
        self.assert_studio(project, sample, expected)
        self.assert_exports(project, sample, expected, test_zip=True)

    def test_group_input_can_index_the_current_item_without_a_target_loop(self):
        project = self.project(input_mappings={'outputs':'${vars.results}'})
        task = project['tasks'][0]
        task['activities'].insert(1, dict(id='probe',name='Probe',type='basic',config={
            'operation':'assign', 'variable':'first', 'inputMappings':{'value':'  .[1]  '}}))
        task['transitions'] = [dict(id='one', source='Start', target='probe'), dict(id='two', source='probe', target='End')]
        task['groups'] = [dict(id='rows',name='Rows',type='for_each',member_activity_ids=['probe'],config={
            'source':'${input.rows}', 'accumulateOutput':True, 'accumulatorVariable':'results'})]
        sample = {'rows':[['A','B'], ['C','D']]}
        expected = {'outputs':[{'name':'first','value':'A'}, {'name':'first','value':'C'}]}
        self.assert_studio(project, sample, expected)
        self.assert_exports(project, sample, expected, test_zip=True)

    def test_scope_variables_shadow_process_values_and_restore_after_nested_scope(self):
        project = self.project(input_mappings={'inner':'${Inner.value}', 'outer':'${Outer.value}',
                                                'process':'${vars.token}', 'initial':'${Initial.value}'})
        task = project['tasks'][0]
        operations = [
            ('Seed', {'operation':'assign','variable':'token','value':'process'}),
            ('Anchor', {'operation':'empty'}),
            ('Inner', {'operation':'get_process_variable','variable':'token'}),
            ('Initial', {'operation':'get_process_variable','variable':'outerValue'}),
            ('Outer', {'operation':'get_process_variable','variable':'token'}),
        ]
        task['activities'][1:1] = [dict(id=name,name=name,type='basic',config=config) for name,config in operations]
        task['transitions'] = [dict(id=f'edge-{i}',source=a['id'],target=b['id']) for i,(a,b) in
                               enumerate(zip(task['activities'], task['activities'][1:]))]
        task['groups'] = [
            dict(id='outer',name='Outer-Scope',type='scope',member_activity_ids=['Anchor','Outer'],config={
                'localVariables':[{'name':'token','value':'outer'}]}),
            dict(id='inner',name='Inner-Scope',type='scope',parent_group_id='outer',member_activity_ids=['Inner','Initial'],config={
                'localVariables':[{'name':'token','value':'inner'},{'name':'outerValue','value':'${vars.token}'}]}),
        ]
        expected = {'inner':'inner', 'outer':'outer', 'process':'process', 'initial':'outer'}
        self.assert_studio(project, {}, expected)
        self.assert_exports(project, {}, expected, test_zip=True)

    def test_resetting_a_retry_preserves_the_enclosing_loop_state(self):
        project = self.project(input_mappings={'outputs':'${vars.results}'})
        task = project['tasks'][0]
        task['activities'][1:1] = [
            dict(id='Retry',name='Retry',type='basic',config={'operation':'assign','variable':'attempt',
                 'inputMappings':{'value':'integer(substring("x1", position(), 1))'}}),
            dict(id='Attach',name='Attach',type='basic',config={'operation':'assign','variable':'item',
                 'inputMappings':{'value.id':'./id', 'value.position':'position()', 'value.retry':'${vars.attempt}'}}),
        ]
        task['transitions'] = [dict(id=f'edge-{i}',source=a['id'],target=b['id']) for i,(a,b) in
                               enumerate(zip(task['activities'], task['activities'][1:]))]
        task['groups'] = [
            dict(id='outer',name='Outer',type='for_each',member_activity_ids=['Attach'],config={
                'source':'${input.rows}', 'accumulateOutput':True, 'accumulatorVariable':'results'}),
            dict(id='retry',name='Retry-Scope',type='repeat_on_error',parent_group_id='outer',member_activity_ids=['Retry'],config={
                'retryCount':1, 'resetOnRetry':True}),
        ]
        sample = {'rows':[{'id':'A'}, {'id':'B'}]}
        expected = {'outputs':[{'name':'item','value':{'id':'A','position':1,'retry':1}},
                               {'name':'item','value':{'id':'B','position':2,'retry':1}}]}
        self.assert_studio(project, sample, expected, pause_on_error=False)
        self.assert_exports(project, sample, expected, test_zip=True)

    def test_group_sort_and_members_keep_focus_through_an_intervening_loop(self):
        sample = {'rows':[{'kind':'B','code':'b1','parts':[{'id':2}]}, {'kind':'A','code':'a1','parts':[{'id':1}]},
                          {'kind':'B','code':'b2','parts':[]}]}
        rules = [
            dict(target='groups', operator='for-each-group', source='${input.rows}', groupBy='./kind', sortBy='current-grouping-key()'),
            dict(target='groups.kind', source='current-grouping-key()'),
            dict(target='groups.position', source='position()'),
            dict(target='groups.parts', operator='for-each', source='./parts'),
            dict(target='groups.parts.id', source='current()/id'),
            dict(target='groups.parts.members', operator='for-each', source='current-group()'),
            dict(target='groups.parts.members.code', source='${input.rows.code}'),
        ]
        expected = {'groups':[{'kind':'A','position':1,'parts':[{'id':1,'members':[{'code':'a1'}]}]},
                              {'kind':'B','position':2,'parts':[{'id':2,'members':[{'code':'b1'},{'code':'b2'}]}]}]}
        direct = self.project(rules)
        mappings = {rule['target']:{'$rule':rule['operator'],**rule} if 'operator' in rule else rule['source'] for rule in rules}
        for project in (direct, self.project(input_mappings=mappings)):
            self.assert_studio(project, sample, expected)
            self.assert_exports(project, sample, expected)

    def test_process_job_and_application_variable_scopes(self):
        from app.models import Project
        from app.runtime import WorkflowRuntime

        def basic(activity_id, operation, **config):
            return dict(id=activity_id, name=activity_id, type='basic', config=dict(operation=operation, **config))

        def task(task_id, kind, body, result):
            nodes = [dict(id=task_id+'-start', name='Start', type='start', config={}), *body,
                     dict(id=task_id+'-end', name='End', type='end', config={'inputMappings':result})]
            return dict(id=task_id, name=task_id, kind=kind, activities=nodes,
                        transitions=[dict(id=f'{task_id}-{i}', source=a['id'], target=b['id'])
                                     for i,(a,b) in enumerate(zip(nodes,nodes[1:]))])

        child = task('child', 'subtask', [basic('ReadLocal','get_process_variable', variable='code',
                    inputMappings={'default':'"absent"'}, inputMappingTypes={'default':'object'}),
                    basic('ReadJob','get_shared_variable', name='code', scope='job'),
                    basic('SetChildLocal','assign', variable='code', value='child'),
                    basic('SetChildJob','set_shared_variable', name='code', scope='job', value='updated')],
                    {'local':'${ReadLocal.value}', 'job':'${ReadJob.value}'})
        read = basic('ReadApplication','get_shared_variable', name='code', default='unset')
        read_job = basic('ReadPreviousJob', 'get_shared_variable', name='code', scope='job', default='unset')
        main = task('main', 'starter', [read, read_job, basic('SetLocal','assign', variable='code',
                    inputMappings={'value':'"caller"'}, inputMappingTypes={'value':'object'}),
                    basic('SetJob','set_shared_variable', name='code', scope='job', value='sent'),
                    basic('SetApplication','set_shared_variable', name='code',
                          inputMappings={'value':'"stored"'}, inputMappingTypes={'value':'object'}),
                    dict(id='Call', name='Call', type='call_task', config={'taskId':'child'}),
                    basic('ReadUpdated','get_shared_variable', name='code', scope='job')],
                    {'child':'${Call}', 'local':'${vars.code}', 'job':'${ReadUpdated.value}',
                     'prior':'${ReadApplication.value}', 'priorJob':'${ReadPreviousJob.value}'})
        project = dict(id='variables', name='Variables', resources=[], tasks=[main, child])
        result = {'child':{'local':'absent','job':'sent'}, 'local':'caller','job':'updated','prior':'unset','priorJob':'unset'}
        self.assert_studio(project, {}, result, debug_output={**result,'prior':'stored'})
        self.assert_exports(project, {}, result, test_zip=True)

        script = '''
import asyncio, json
from application.main import run_task

async def main():
    print(json.dumps([await run_task('main', {}, env) for env in ('dev', 'dev', 'qa')]))

asyncio.run(main())
'''
        compiler = engine_python_files
        with self.subTest(repeated_jobs=compiler.__name__), tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'application.pympkg'
            with zipfile.ZipFile(archive, 'w') as bundle:
                for name, body in compiler(project, {'dev': [], 'qa': []}).items():
                    bundle.writestr(name, body)
            command = [sys.executable, '-c', f'import sys; sys.path.insert(0, {str(archive)!r})\n{script}']
            with archive_slot():
                launched = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(launched.returncode, 0, launched.stderr)
            self.assertEqual(json.loads(launched.stdout), [result, {**result, 'prior':'stored'}, result])

        async def multiple_runs():
            runtime, model = WorkflowRuntime(), Project.model_validate(project)
            async def run(env):
                value = await runtime.run(model.tasks[0], {}, project=model, environment=env)
                self.assertEqual(value.status, 'completed', value.logs)
                return value.output
            self.assertEqual(await run('dev'), result)
            self.assertEqual(await run('dev'), {**result, 'prior':'stored'})
            self.assertEqual(await run('qa'), result)
            runtime.shared_variables.clear_application(model.id)
            self.assertEqual(await run('dev'), result)
        asyncio.run(multiple_runs())

    def test_task_variable_declarations_validate_initial_types(self):
        from pydantic import ValidationError
        from app.models import TaskVariable

        self.assertIs(TaskVariable(name='flag', data_type='boolean', value=False).value, False)
        self.assertEqual(TaskVariable(name='legacy', value={'count': 1}).data_type, 'any')
        for data_type, value in [('integer', False), ('integer', 1.5), ('number', '3'), ('object', []), ('array', None)]:
            with self.subTest(data_type=data_type, value=value), self.assertRaisesRegex(ValidationError, 'initial value'):
                TaskVariable(name='invalid', data_type=data_type, value=value)

    def test_typed_assign_rejects_wrong_types_and_keeps_previous_value(self):
        project = self.project()
        task = project['tasks'][0]
        task['task_variables'] = [{'name': 'count', 'data_type': 'integer', 'value': 11}]
        task['activities'] = [
            dict(id='Start', name='Start', type='start', config={}),
            dict(id='Assign', name='Assign', type='basic', config={'operation': 'assign', 'variable': 'count',
                 'inputMappings': {'value': '${input.value}'}, 'inputMappingTypes': {'value': 'integer'}}),
            dict(id='Read', name='Read', type='basic', config={'operation': 'get_process_variable', 'variable': 'count'}),
            dict(id='Read-After-Rejection', name='Read-After-Rejection', type='basic',
                 config={'operation': 'get_process_variable', 'variable': 'count'}),
            dict(id='Accepted', name='Accepted', type='end', config={'inputMappings': {'value': '${Read.value}'}}),
            dict(id='Rejected', name='Rejected', type='end', config={'inputMappings': {
                'value': '${Read-After-Rejection.value}', 'message': '${vars.error.message}'}}),
        ]
        task['transitions'] = [
            dict(id=f'e{index}', source=source, target=target, type=kind)
            for index, (source, target, kind) in enumerate([
                ('Start', 'Assign', 'success'), ('Assign', 'Read', 'success'),
                ('Assign', 'Read-After-Rejection', 'error'), ('Read', 'Accepted', 'success'),
                ('Read-After-Rejection', 'Rejected', 'success'),
            ])
        ]
        for supplied, expected in [(7, {'value': 7}),
                                   ('7', {'value': 11, 'message': 'Task variable "count" expects integer but received string'}),
                                   (True, {'value': 11, 'message': 'Task variable "count" expects integer but received boolean'})]:
            with self.subTest(supplied=supplied):
                self.assert_studio(project, {'value': supplied}, expected, pause_on_error=False)
                self.assert_exports(project, {'value': supplied}, expected, test_zip=True)

    def test_group_local_can_shadow_typed_task_variable(self):
        project = self.project()
        task = project['tasks'][0]
        task['task_variables'] = [{'name': 'count', 'data_type': 'integer', 'value': 11}]
        task['activities'][1:1] = [
            dict(id='AssignLocal', name='AssignLocal', type='basic',
                 config={'operation': 'assign', 'variable': 'count', 'value': 'local'}),
            dict(id='ReadLocal', name='ReadLocal', type='basic',
                 config={'operation': 'get_process_variable', 'variable': 'count'}),
            dict(id='ReadTask', name='ReadTask', type='basic',
                 config={'operation': 'get_process_variable', 'variable': 'count'}),
        ]
        task['activities'][-1]['config']['inputMappings'] = {'local': '${ReadLocal.value}', 'task': '${ReadTask.value}'}
        task['transitions'] = [
            dict(id=f'e{index}', source=left['id'], target=right['id'])
            for index, (left, right) in enumerate(zip(task['activities'], task['activities'][1:]))
        ]
        task['groups'] = [dict(id='scope', name='Scope', type='scope', member_activity_ids=['AssignLocal', 'ReadLocal'],
                               config={'localVariables': [{'name': 'count', 'value': 'initial-local'}]})]
        expected = {'local': 'local', 'task': 11}
        self.assert_studio(project, {}, expected)
        self.assert_exports(project, {}, expected, test_zip=True)

    def test_loop_accumulator_restores_a_declared_task_variable(self):
        project = self.project()
        task = project['tasks'][0]
        task['task_variables'] = [dict(name='results', data_type='integer', value=5)]
        task['activities'][1:1] = [
            dict(id='Collect', name='Collect', type='basic',
                 config={'operation': 'get_process_variable', 'variable': 'results'}),
            dict(id='ReadTask', name='ReadTask', type='basic',
                 config={'operation': 'get_process_variable', 'variable': 'results'}),
        ]
        task['groups'] = [dict(id='loop', name='Loop', type='for_each', member_activity_ids=['Collect'],
                               config={'source': '${input.items}', 'accumulateOutput': True, 'accumulatorVariable': 'results'})]
        task['activities'][-1]['config']['inputMappings'] = {'restored': '${ReadTask.value}'}
        task['transitions'] = [
            dict(id=f'e{index}', source=left['id'], target=right['id'])
            for index, (left, right) in enumerate(zip(task['activities'], task['activities'][1:]))
        ]
        for items in ([], ['first', 'second']):
            self.assert_studio(project, {'items': items}, {'restored': 5})
            self.assert_exports(project, {'items': items}, {'restored': 5})

    def test_nested_iterations_clear_previous_outputs_and_restore_the_outer_accumulator(self):
        project = self.project(input_mappings={'items': '${vars.results}', 'declaredIndex': '${vars.currentIndex}',
                                               'outside': 'coalesce(position(), "outside")'})
        task = project['tasks'][0]
        task['task_variables'] = [dict(name='currentIndex', data_type='integer', value=99)]
        task['activities'][1:1] = [
            dict(id='Probe', name='Probe', type='basic', config={'operation': 'assign', 'variable': 'value',
                 'inputMappings': {'value.current': 'current()',
                                   'value.parent': '..', 'value.position': 'position()',
                                   'value.previous': 'coalesce(${activities.Finish.output.value}, "fresh")'}}),
            dict(id='Finish', name='Finish', type='basic', config={'operation': 'assign', 'variable': 'value',
                 'inputMappings': {'value': '${activities.Probe.output.value}'}}),
        ]
        task['transitions'] = [dict(id=f'nested-{i}', source=a['id'], target=b['id'])
                               for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]
        task['groups'] = [
            dict(id='outer', name='Outer', type='for_each', member_activity_ids=[], config={
                'source': '${input.groups}', 'currentElementName': 'outerItem', 'accumulateOutput': True,
                'accumulatorVariable': 'results'}),
            dict(id='inner', name='Inner', type='for_each', parent_group_id='outer',
                 member_activity_ids=['Probe', 'Finish'], config={
                     'source': '${vars.outerItem}', 'accumulateOutput': True, 'accumulatorVariable': 'results'}),
        ]
        payload = {'groups': [['a', 'b'], ['c', 'd']]}
        expected = {'items': [
            {'name': 'value', 'value': {'current': group[-1], 'parent': group, 'position': 2, 'previous': 'fresh'}}
            for group in payload['groups']
        ], 'declaredIndex': 99, 'outside': 'outside'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_activity_failure_keeps_a_task_variable_named_error(self):
        project = self.project(input_mappings={'declared': '${vars.error}', 'message': '${context.error.message}'})
        task = project['tasks'][0]
        task['task_variables'] = [dict(name='error', data_type='string', value='task value')]
        task['activities'].insert(1, dict(id='Assign', name='Assign', type='basic', config={
            'operation': 'assign', 'variable': 'error', 'value': 123,
            'errorPolicy': {'outputVariable': 'error', 'action': 'fail'},
        }))
        task['transitions'] = [dict(id='attempt', source='Start', target='Assign'),
                               dict(id='failure', source='Assign', target='End', type='error')]
        expected = {'declared': 'task value', 'message': 'Task variable "error" expects string but received integer'}
        self.assert_studio(project, {}, expected, pause_on_error=False)
        self.assert_exports(project, {}, expected, test_zip=True)

    def test_debugging_a_different_task_loads_its_initial_variables(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.runtime import WorkflowRuntime

        project = self.project()
        project['tasks'].append(dict(id='child', name='Child', kind='subtask',
            task_variables=[dict(name='enabled', data_type='boolean', value=False)],
            activities=[dict(id='Read', name='Read', type='basic',
                             config={'operation': 'get_process_variable', 'variable': 'enabled'})]))
        debugger = DebugManager(WorkflowRuntime())
        session = debugger.start(Project.model_validate(project), 'main', {}, {}, {}, [])['sessionId']

        snapshot = asyncio.run(debugger.action(session, 'test_activity', {'task_id': 'child', 'activity_id': 'Read'}))
        self.assertEqual(snapshot['lastActivityTest']['status'], 'passed')
        self.assertIs(snapshot['lastActivityTest']['output']['value'], False)

    def test_schema_bound_task_variables_in_run_debug_and_exports(self):
        project = self.project()
        project['schemas'] = [
            {'id': 'json', 'name': 'order.json', 'content': '{"quantity":1}', 'sample': True},
            {'id': 'xml', 'name': 'note.xml', 'content': '<note><title>Example</title></note>', 'sample': True},
            {'id': 'xsd', 'name': 'orders.xsd', 'content': '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
             'targetNamespace="urn:orders"><xs:element name="cancel" type="xs:string"/>'
             '<xs:element name="order" type="xs:string"/></xs:schema>'},
        ]
        task = project['tasks'][0]
        task['task_variables'] = [
            {'name': 'order', 'schema_id': 'json', 'value': {'quantity': 1}},
            {'name': 'note', 'schema_id': 'xml', 'value': '<note><title>Initial</title></note>'},
            {'name': 'document', 'schema_id': 'xsd', 'schema_root': '{urn:orders}order',
             'value': '<order xmlns="urn:orders">Initial</order>'},
        ]
        for index, name in enumerate(('order', 'note', 'document'), 1):
            task['activities'].insert(index, dict(id=f'Assign-{name}', name=f'Assign-{name}', type='basic',
                config={'operation': 'assign', 'variable': name, 'inputMappings': {'value': '${input.' + name + '}'}}))
        task['activities'][-1]['config']['inputMappings'] = {key: '${vars.' + key + '}' for key in ('order', 'note', 'document')}
        task['transitions'] = [dict(id=f'e{i}', source=a['id'], target=b['id'])
                               for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]
        sample = {'order': {'quantity': 2}, 'note': '<note><title>Updated</title></note>',
                  'document': '<order xmlns="urn:orders">Updated</order>'}
        self.assert_studio(project, sample, sample)
        self.assert_exports(project, sample, sample, test_zip=True)
        compiler = engine_python_files
        self.exported_result(compiler, project, {**sample, 'document': '<cancel xmlns="urn:orders">Wrong</cancel>'},
                             error='Expected selected XSD root')

    def test_linked_json_schemas_for_task_and_shared_variables(self):
        project = self.project()
        project['schemas'] = [
            dict(id='order', name='order.schema.json', source_path='orders/order.schema.json', content=json.dumps({
                'type': 'object', 'required': ['quantity', 'sku'], 'properties': {
                    'quantity': {'$ref': '../common/quantity%20type.schema.json'},
                    'sku': {'$ref': 'https://schemas.example.invalid/sku.schema.json'},
                },
            })),
            dict(id='quantity', name='quantity type.schema.json', source_path='common/quantity type.schema.json',
                 content='{"type":"integer","minimum":1}'),
            dict(id='sku', name='identifier.schema.json', source_path='common/identifier.schema.json',
                 content='{"$id":"https://schemas.example.invalid/sku.schema.json","type":"string","minLength":2}'),
        ]
        initial = dict(quantity=1, sku='initial')
        task = project['tasks'][0]
        task['task_variables'] = [dict(name='order', schema_id='order', data_type='object', value=initial)]
        project['shared_variables'] = [dict(id='shared-order', name='order', scope='job',
                                            schema_id='order', data_type='object', value=initial)]
        task['activities'][1:1] = [
            dict(id='Assign', name='Assign', type='basic', config=dict(
                operation='assign', variable='order',
                inputMappings={'value.quantity': '${input.quantity}', 'value.sku': '${input.sku}'})),
            dict(id='Share', name='Share', type='basic', config=dict(
                operation='set_shared_variable', sharedVariableId='shared-order', inputMappings={'value': '${vars.order}'})),
            dict(id='Read', name='Read', type='basic', config=dict(
                operation='get_shared_variable', sharedVariableId='shared-order')),
        ]
        task['activities'][-1]['config']['inputMappings'] = {'order': '${Read.value}'}
        task['transitions'] = [dict(id=f'e{i}', source=a['id'], target=b['id'])
                               for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]
        sample = dict(quantity=3, sku='stock')
        self.assert_studio(project, sample, {'order': sample})
        self.assert_exports(project, sample, {'order': sample}, test_zip=True)
        compiler = engine_python_files
        self.exported_result(compiler, project, {**sample, 'quantity': 0}, error='minimum of 1')

    def test_live_task_variables_are_read_only_and_disposed_after_debug_stops(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.runtime import WorkflowRuntime

        project = self.project()
        project['tasks'][0]['task_variables'] = [{'name': 'count', 'data_type': 'integer', 'value': 5}]
        manager = DebugManager(WorkflowRuntime())
        start = manager.start(Project.model_validate(project), 'main', {}, {}, {}, [])
        self.assertEqual(start['taskVariables'][0]['value'], 5)

        async def check():
            # Declared Task Variables can be edited while paused, but only with a value of their type.
            with self.assertRaisesRegex(ValueError, 'count'):
                await manager.action(start['sessionId'], 'set_value', {'path': 'vars.count', 'value': 'eight'})
            edited = await manager.action(start['sessionId'], 'set_value', {'path': 'vars.count', 'value': 8})
            self.assertEqual(edited['variables']['vars']['count'], 8)
            stopped = await manager.stop(start['sessionId'])
            self.assertFalse(stopped['taskVariables'])
            self.assertFalse(stopped['variables']['vars'])

        asyncio.run(check())

    def test_debug_listener_resets_values_and_activity_outputs_for_each_job(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.runtime import WorkflowRuntime

        project = self.project()
        task = project['tasks'][0]
        task['task_variables'] = [dict(name='count', data_type='integer', value=5)]
        task['activities'][0].update(type='timer', config={'operation': 'schedule'})
        task['activities'][1:1] = [
            dict(id='Read', name='Read', type='basic', config={'operation': 'get_process_variable', 'variable': 'count'}),
            dict(id='Optional', name='Optional', type='basic', config={'operation': 'empty'}),
            dict(id='Assign', name='Assign', type='basic', config={'operation': 'assign', 'variable': 'count',
                 'inputMappings': {'value': '${input.count}'}}),
        ]
        task['activities'][-1]['config']['inputMappings'] = {'before': '${Read.value}', 'after': '${vars.count}'}
        task['transitions'] = [
            dict(id='start', source='Start', target='Read'),
            dict(id='optional', source='Read', target='Optional', type='success_condition', condition='${input.count} = 12'),
            dict(id='skip', source='Read', target='Assign', type='success_no_match'),
            dict(id='join', source='Optional', target='Assign'),
            dict(id='finish', source='Assign', target='End'),
        ]
        manager = DebugManager(WorkflowRuntime())
        start = manager.start(Project.model_validate(project), 'main', {}, {}, {}, [])
        self.assertEqual(start['status'], 'listening')
        self.assertFalse(start['taskVariables'])

        async def check():
            for count in (12, 19):
                view = await manager.trigger_event(start['sessionId'], {'count': count})
                self.assertEqual(view['status'], 'listening')
                self.assertEqual(view['output'], {'before': 5, 'after': count})
                self.assertFalse(view['variables']['vars'])
                self.assertEqual('Optional' in view['activityOutputs'], count == 12)
                self.assertEqual('Optional' in view['taskOutputs']['main']['activities'], count == 12)
                self.assertEqual(view['taskOutputs']['main']['input'], {'count': count})
            stopped = await manager.stop(start['sessionId'])
            self.assertEqual(stopped['activityOutputs'], {})
            self.assertEqual(stopped['taskOutputs'], {})

        asyncio.run(check())

    def test_repeated_subtask_skipped_branch_does_not_read_previous_activity_output(self):
        project = self.project()
        main = project['tasks'][0]
        main['activities'][1:1] = [
            dict(id=name, name=name, type='call_task', config={'taskId': 'child',
                 'inputMappings': {'payload': '__mina_constant__:' + json.dumps({'include': include})}})
            for name, include in [('First', True), ('Second', False)]
        ]
        main['activities'][-1]['config']['inputMappings'] = {'first': '${First.value}', 'second': '${Second.value}'}
        main['transitions'] = [dict(id=f'main-{i}', source=a['id'], target=b['id'])
                               for i, (a, b) in enumerate(zip(main['activities'], main['activities'][1:]))]
        project['tasks'].append(dict(id='child', name='Child', kind='subtask', activities=[
            dict(id='ChildStart', name='ChildStart', type='start', config={}),
            dict(id='Optional', name='Optional', type='basic', config={'operation': 'assign', 'variable': 'local', 'value': 'prior'}),
            dict(id='ChildEnd', name='ChildEnd', type='end',
                 config={'inputMappings': {'value': 'coalesce(${activities.Optional.output.value}, "fresh")'}}),
        ], transitions=[
            dict(id='include', source='ChildStart', target='Optional', type='success_condition', condition='${input.include} = true'),
            dict(id='skip', source='ChildStart', target='ChildEnd', type='success_no_match'),
            dict(id='finish', source='Optional', target='ChildEnd'),
        ]))
        expected = {'first': 'prior', 'second': 'fresh'}
        self.assert_studio(project, {}, expected)
        self.assert_exports(project, {}, expected, test_zip=True)

    def test_whole_input_functions_and_nested_conditions_match_preview_and_runtime(self):
        from app.main import mapper_test
        from app.transformation import run_cases

        rules = [
            {'target': 'id', 'source': 'jsonPointer(${last}, "/order/id")'},
            {'target': 'approved', 'operator': 'if', 'condition': '${input.order.approved} = true', 'constant': True},
        ]
        payload = {'order': {'id': 9007199254740993, 'approved': True}}
        expected = {'id': 9007199254740993, 'approved': True}
        preview = mapper_test({'inputJson': json.dumps(payload), 'mappings': rules})
        self.assertEqual(preview['output'], expected)
        suite = run_cases({'mappings': rules}, [{'input': payload, 'expected': expected}])
        self.assertTrue(suite['passed'], suite)
        project = self.project(rules)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_scalar_arrays_copy_convert_and_iterate_in_all_runtimes(self):
        from app.main import mapper_test

        schema = {
            'type': 'object',
            'properties': {name: {'type': 'array', 'items': {'type': 'integer'}}
                           for name in ('copied', 'calculated', 'singleton', 'literal')},
        }
        rules = [
            dict(target='copied', targetType='integer[]', operator='copy-of', source='${input.ids}'),
            dict(target='copied', targetType='integer[]', operator='copy-of', source='${input.extra}',
                 occurrenceId='more', duplicateOf='primary'),
            dict(target='calculated', targetType='integer[]', operator='for-each', source='${input.ids}',
                 functions=[{'name': 'add', 'args': [1]}]),
            dict(target='singleton', targetType='integer[]', source='${input.single}'),
            dict(target='literal', targetType='integer[]', constant=[9, 10]),
        ]
        payload = {'ids': ['7', '9007199254740993'], 'extra': ['8'], 'single': '11'}
        expected = {'copied': [7, 9007199254740993, 8], 'calculated': [8, 9007199254740994],
                    'singleton': [11], 'literal': [9, 10]}
        self.assertEqual(mapper_test({'input': payload, 'mappings': rules, 'targetSchema': schema})['output'], expected)
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = schema
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_nested_parent_lookup_and_null_rows_match_all_runtimes(self):
        from app.main import mapper_test
        from app.mapper_binding import generate_binding

        with self.assertRaisesRegex(ValueError, 'requires visual mapping execution'):
            generate_binding([dict(target='result.owner', source='jsonPointer(parent-item(), "/id")')])

        rules = [
            dict(target='orders', operator='for-each', source='${input.orders}'),
            dict(target='orders.id', source='${input.orders.id}'),
            dict(target='orders.lines', operator='for-each', source='${input.orders.lines}'),
            dict(target='orders.lines.owner', source='jsonPointer(parent-item(), "/id")'),
            dict(target='orders.lines.sku', source='${input.orders.lines.sku}'),
            dict(target='exact.round', source='round(${input.integer}, 0)'),
            dict(target='exact.floor', source='floor(${input.integer})'),
            dict(target='exact.ceiling', source='ceiling(${input.integer})'),
            dict(target='exact.absolute', source='abs(${input.negative})'),
            dict(target='exact.halfEven', source='roundHalfToEven(${input.integer}, 0)'),
        ]
        integer = 9007199254740993
        payload = {'orders': [{'id': 'A', 'lines': [{'sku': 'a1'}, None]},
                              {'id': 'B', 'lines': [{'sku': 'b1'}]}],
                   'integer': str(integer), 'negative': -integer}
        expected = {'orders': [{'id': 'A', 'lines': [{'owner': 'A', 'sku': 'a1'}, {'owner': 'A'}]},
                               {'id': 'B', 'lines': [{'owner': 'B', 'sku': 'b1'}]}],
                    'exact': dict.fromkeys(('round', 'floor', 'ceiling', 'absolute', 'halfEven'), integer)}
        self.assertEqual(mapper_test({'input': payload, 'mappings': rules})['output'], expected)
        project = self.project(rules)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_mapping_overlays_and_literal_pipeline_arguments_match_all_runtimes(self):
        from app.main import mapper_test

        rules = [
            dict(target='profile', operator='copy-of', source='${input.profile}'),
            dict(target='profile.details.status', constant='updated'),
            dict(target='sourceStatus', source='${input.profile.details.status}'),
            dict(target='marker', source='${input.marker}', functions=[{'name': 'replace', 'args': ['old', '${last.tag}']}]),
        ]
        payload = {'profile': {'details': {'status': 'original'}}, 'marker': 'old', 'tag': 'live'}
        expected = {'profile': {'details': {'status': 'updated'}}, 'sourceStatus': 'original', 'marker': '${last.tag}'}
        preview = mapper_test({'input': payload, 'mappings': rules})
        self.assertEqual(preview['output'], expected)
        self.assertEqual(payload['profile']['details']['status'], 'original')
        project = self.project(rules)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_legacy_mapping_objects_resolve_literal_like_field_names(self):
        from app.main import mapper_test

        mappings = {'flag': '${true}', 'code': '${1}', 'missing': '${null}'}
        payload = {'true': 'label', '1': 'item', 'null': 'value'}
        expected = {'flag': 'label', 'code': 'item', 'missing': 'value'}
        self.assertEqual(mapper_test({'input': payload, 'mappings': mappings})['output'], expected)
        project = self.project(mappings)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_drafts_and_disabled_loop_children_stay_out_of_all_runtimes(self):
        from app.main import mapper_test

        rules = [
            dict(target='status', constant='approved'),
            dict(target='draft', source='unknownFunction()', pending=True, enabled=True),
            dict(target='rows', operator='for-each', source='${input.internal}', enabled=False),
            dict(target='rows.secret', source='unknownFunction()'),
            dict(target='rows', operator='for-each', source='${input.public}', occurrenceId='public', duplicateOf='primary'),
            dict(target='rows.name', source='${vars.current.name}', occurrenceId='public'),
            dict(target='rows.draftEntries', operator='for-each', source='${input.draft}', occurrenceId='draft',
                 duplicateOf='public', parentOccurrenceId='public', pending=True),
            dict(target='rows.draftEntries.secret', source='unknownFunction()', occurrenceId='draft'),
        ]
        payload = {'internal': [{'secret': 'hidden'}], 'public': [{'name': 'Ada'}], 'draft': [{'secret': 'draft'}]}
        expected = {'status': 'approved', 'rows': [{'name': 'Ada'}]}
        preview = mapper_test({'input': payload, 'mappings': rules})
        self.assertEqual(preview['output'], expected)
        self.assertEqual(preview['mappedTargets'], ['rows', 'rows.name', 'status'])
        project = self.project(rules)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_generated_xml_skips_inactive_subtrees_and_reopens_legacy_stylesheets(self):
        from app.main import mapper_test
        from app.mapper_binding import generate_binding, reopen_binding

        rules = [
            dict(target='report.public', constant='ok'),
            dict(target='report.rows', operator='for-each', source='order.rows', enabled=False),
            dict(target='report.rows.secret', source='order.secret'),
            dict(target='report.draft', source='jsonPointer(${input}, "/secret")', pending=True),
        ]
        legacy = generate_binding(rules, _legacy_active_rules=True)
        self.assertEqual(reopen_binding(legacy)['mappings'], rules)
        generated = generate_binding(rules)
        self.assertIn('version="2.0"', generated)
        self.assertEqual(reopen_binding(generated)['mappings'], rules)
        payload = {'xml': '<order><secret>hidden</secret></order>'}
        options = {'generatedXmlBinding': True, 'xmlSource': '${input.xml}'}
        output = mapper_test({'input': payload, 'mappings': rules, 'options': options})['output']
        self.assertEqual(output['xmlString'], '<report><public>ok</public></report>')
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(options)
        self.assert_studio(project, payload, output)
        self.assert_exports(project, payload, output, test_zip=True)

    def test_computed_grouping_and_exact_integer_fields_across_runtimes(self):
        from app.main import mapper_test

        rules = [
            dict(target='groups', operator='for-each-group', source='${input.rows}',
                 groupBy='ifThenElse(${vars.current.normalize}, lowerCase(trim(${vars.current.key})), ${vars.current.key})'),
            dict(target='groups.key', source='current-grouping-key()'),
            dict(target='groups.rows', operator='for-each', source='current-group()'),
            dict(target='groups.rows.key', source='${vars.groupKey}'),
            dict(target='groups.rows.id', source='add(toInteger(${vars.current.id}), 1)'),
            dict(target='groups.rows.checked', operator='if', condition='${vars.current.normalize}', source='"normalized"'),
            dict(target='groups.rows.failed', source='divide(1, 0)'),
            dict(target='literal', source='9007199254740993', targetType='integer'),
            dict(target='fallback', operator='when-otherwise', condition='false()', source='divide(1, 0)', otherwise='"ok"'),
            dict(target='ignored', operator='if', condition='false()', source='divide(1, 0)'),
            dict(target='first', source='coalesce("ready", divide(1, 0))'),
        ]
        payload = {'rows': [{'key': ' WESt ', 'normalize': True, 'id': '9007199254740993'},
                            {'key': '1', 'id': '5'}, {'key': 1, 'id': '6'},
                            {'key': 'west', 'normalize': True, 'id': '7'}]}
        expected = {'groups': [
            {'key': 'west', 'rows': [{'key': 'west', 'id': 9007199254740994, 'checked': 'normalized'},
                                    {'key': 'west', 'id': 8, 'checked': 'normalized'}]},
            {'key': '1', 'rows': [{'key': '1', 'id': 6}]},
            {'key': 1, 'rows': [{'key': 1, 'id': 7}]},
        ], 'literal': 9007199254740993, 'fallback': 'ok', 'first': 'ready'}
        options = {'onMappingError': 'skip-field'}
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(options)
        self.assertEqual(mapper_test({'input': payload, 'mappings': rules, 'options': options})['output'], expected)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_generated_xml_grouping_formula_and_key_across_runtimes(self):
        from app.main import mapper_test
        from app.mapper_binding import generate_binding, reopen_binding
        from xml.etree import ElementTree

        rules = [
            dict(target='report.region', operator='for-each-group', source='order.line',
                 groupBy='lowerCase(trim(${vars.current.region}))'),
            dict(target='report.region.name', source='${vars.groupKey}'),
        ]
        stylesheet = generate_binding(rules)
        self.assertEqual(reopen_binding(stylesheet)['mappings'], rules)
        old_rules = [dict(rules[0], groupBy='${input.order.line.region}'),
                     dict(target='report.region.name', source='order.line.region')]
        old_stylesheet = generate_binding(old_rules, _legacy_group_keys=True)
        self.assertEqual(reopen_binding(old_stylesheet)['mappings'], old_rules)
        payload = {'xml': '<order><line><region> West </region></line><line><region>west</region></line><line><region>East</region></line></order>'}
        options = {'generatedXmlBinding': True, 'xmlSource': '${input.xml}'}
        output = mapper_test({'input': payload, 'mappings': rules, 'options': options})['output']
        self.assertEqual([node.text for node in ElementTree.fromstring(output['xmlString']).findall('region/name')], ['west', 'east'])
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(options)
        self.assert_studio(project, payload, output)
        self.assert_exports(project, payload, output, test_zip=True)

    def test_saved_native_mapping_opens_as_datacompose_and_renders_xml(self):
        from app.main import mapper_test
        from app.mapper import execute
        from xml.etree import ElementTree

        payload = {'rows': [{'label': ' first '}, {'label': ' second '}]}
        rules = [
            dict(operator='for-each', source='${input.rows}', target='report.row'),
            dict(source='${input.rows.label}', target='report.row.label', functions=['trim', 'upperCase']),
        ]
        expected = {'report': {'row': [{'label': 'FIRST'}, {'label': 'SECOND'}]}}
        project = self.project(rules)
        activity = project['tasks'][0]['activities'][1]
        self.assertEqual(execute({'input': payload}, rules), expected)
        activity['type'] = 'native_map'
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

        xsd = ('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
               '<xs:element name="report"><xs:complexType><xs:sequence>'
               '<xs:element name="row" maxOccurs="unbounded"><xs:complexType><xs:sequence>'
               '<xs:element name="label" type="xs:string"/>'
               '</xs:sequence></xs:complexType></xs:element>'
               '</xs:sequence></xs:complexType></xs:element></xs:schema>')
        activity['config'].update(targetSchema=xsd, nativeXmlOutput=True)
        preview = mapper_test({'input': payload, 'mappings': rules, 'targetSchemaText': xsd,
                               'options': {'nativeOnly': True, 'nativeXmlOutput': True}})
        self.assertTrue(preview['valid'], preview)
        self.assertEqual(preview['outputFormat'], 'xml')
        self.assertEqual([node.text for node in ElementTree.fromstring(preview['outputText']).findall('row/label')],
                         ['FIRST', 'SECOND'])
        self.assert_studio(project, payload, preview['output'])
        self.assert_exports(project, payload, preview['output'])
        from app.models import Activity
        self.assertEqual(Activity.model_validate(activity).model_dump(), {**activity, 'type': 'mapper',
                                                                         'position': {'x': 100, 'y': 100}})
        compiler = engine_python_files
        files = compiler(project, {'local': []})
        self.assertNotIn(b'saxonche', files['application/requirements.py'])
        with self.assertRaisesRegex(ValueError, 'Remove the stylesheet binding'):
            execute({'input': payload}, rules, {'nativeOnly': True, 'generatedXmlBinding': True})

        activity['type'] = 'mapper'
        compose_preview = mapper_test({'input': payload, 'mappings': rules, 'targetSchemaText': xsd,
                                       'options': {'nativeXmlOutput': True}})
        self.assertEqual(compose_preview['outputText'], preview['outputText'])
        self.assert_studio(project, payload, compose_preview['output'])
        self.assert_exports(project, payload, compose_preview['output'])

    def test_grouped_conditions_preserve_literals_in_archives(self):
        expressions = ['${input.text} = "A and B > C"',
                       'not (${input.n} < 3 or ${input.n} >= 9)',
                       'contains(${input.text}, "and B >") and ${input.n} = 5']
        rules = [dict(target=f'value{i}', operator='if', condition=expression, source='"passed"')
                 for i, expression in enumerate(expressions)]
        self.assert_exports(self.project(rules), {'text': 'A and B > C', 'n': 5},
                            {f'value{i}': 'passed' for i in range(len(expressions))})

    def test_repeating_complex_copy_and_for_each_across_runtimes(self):
        payload = {'rows': [{'Name': 'Ada', 'Marks': 9}]}
        copy = [dict(target='report.Record', operator='copy-of', source='${input.rows}', targetType='object[]')]
        loop = [dict(target='report.Record', operator='for-each', source='${input.rows}'),
                dict(target='report.Record.Name', source='${input.rows.Name}', targetType='string')]
        for rules, expected in ((copy, {'report': {'Record': payload['rows']}}),
                                (loop, {'report': {'Record': [{'Name': 'Ada'}]}})):
            with self.subTest(operator=rules[0]['operator']):
                project = self.project(rules)
                self.assert_studio(project, payload, expected)
                self.assert_exports(project, payload, expected)

    def test_repeating_copy_round_trips_as_an_xml_binding(self):
        from app.mapper_binding import generate_binding, reopen_binding
        rules = [dict(target='report.Record', operator='copy-of', source='${input.notes.note}')]
        binding = generate_binding(rules)
        restored = reopen_binding(binding)
        self.assertEqual(restored['mappings'], rules)
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(restored, xmlSource='${input.xmlString}')
        payload = {'xmlString': '<notes><note><name>Ada</name></note><note><name>Lin</name></note></notes>'}
        xml = '<report><Record><name>Ada</name></Record><Record><name>Lin</name></Record></report>'
        result = {'Record': [{'name': 'Ada'}, {'name': 'Lin'}]}
        expected = {'report': result, 'value': result, 'xml': xml, 'xmlString': xml, 'root': 'report'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_repeating_duplicates_append_only_their_own_source(self):
        payload = {'first': [{'name': 'Ada', 'marks': 9}], 'second': [{'name': 'Lin', 'marks': 8}]}
        for operator in ('copy-of', 'for-each'):
            with self.subTest(operator=operator):
                primary = dict(target='report.Record', operator=operator, source='${input.first}', targetType='object[]')
                blank = dict(target='report.Record', operator='for-each', source='', occurrenceId='empty', duplicateOf='primary')
                duplicate = dict(target='report.Record', operator=operator, source='${input.second}', targetType='object[]',
                                 occurrenceId='second', duplicateOf='primary')
                rules = [primary, blank, duplicate]
                if operator == 'for-each':
                    rules.extend([dict(target='report.Record.name', source='${input.first.name}'),
                                  dict(target='report.Record.name', source='${input.second.name}', occurrenceId='second')])
                rows = payload['first'] + payload['second']
                expected = {'report': {'Record': rows if operator == 'copy-of' else [{'name': row['name']} for row in rows]}}
                project = self.project(rules)
                self.assert_studio(project, payload, expected)
                self.assert_exports(project, payload, expected)

    def test_xml_binding_keeps_duplicate_order_and_ignores_blank_occurrences(self):
        from app.mapper_binding import generate_binding, reopen_binding
        rules = [dict(target='report.Record', operator='for-each', source='${input.notes.first}'),
                 dict(target='report.Record.name', source='name'),
                 dict(target='report.Record', operator='for-each', source='', occurrenceId='empty', duplicateOf='primary'),
                 dict(target='report.Record', operator='copy-of', source='${input.notes.second}', occurrenceId='second', duplicateOf='primary'),
                 dict(target='report.Record', operator='for-each', source='${input.notes.third}', occurrenceId='third', duplicateOf='primary'),
                 dict(target='report.Record.name', source='name', occurrenceId='third')]
        restored = reopen_binding(generate_binding(rules))
        self.assertEqual(restored['mappings'], rules)
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(restored, xmlSource='${input.xmlString}')
        payload = {'xmlString': '<notes><first><name>Ada</name></first><second><name>Lin</name></second><third><name>Jo</name></third></notes>'}
        xml = '<report><Record><name>Ada</name></Record><Record><name>Lin</name></Record><Record><name>Jo</name></Record></report>'
        result = {'Record': [{'name': 'Ada'}, {'name': 'Lin'}, {'name': 'Jo'}]}
        expected = {'report': result, 'value': result, 'xml': xml, 'xmlString': xml, 'root': 'report'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_xpath_versions_and_namespace_predicates(self):
        payload = {'minimum': 2, 'xmlString': '<o:orders xmlns:o="urn:orders"><o:order id="1">skip</o:order><o:order id="2">west</o:order></o:orders>'}
        for version, formula, expected in [('1.0', 'string(/p:orders/p:order[@id=$minimum])', 'west'),
                                           ('2.0', 'upper-case(string(/p:orders/p:order[@id=$minimum]))', 'WEST')]:
            project = self.project([dict(target='region', source=f'xpath("{formula}")')])
            project['tasks'][0]['activities'][1]['config'].update(xpathVersion=version, xmlNamespaces={'p': 'urn:orders'}, xmlVariables={'minimum': '${input.minimum}'})
            self.assert_studio(project, payload, {'region': expected})
            self.assert_exports(project, payload, {'region': expected})
            compiler = engine_python_files
            manifest = compiler(project, {'local': []})['application/requirements.py'].decode()
            self.assertIn('lxml', manifest)
            self.assertEqual('elementpath' in manifest, version == '2.0')

    def test_xslt_binding_validates_project_schema_imports_and_preserves_nil(self):
        project = self.project([])
        project['schemas'] = [
            dict(id='contract', name='target.xsd', content='''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
                xmlns:t="urn:target" targetNamespace="urn:target"><xs:include schemaLocation="type.xsd"/>
                <xs:element name="result" type="t:Result" nillable="true"/></xs:schema>'''),
            dict(id='type', name='type.xsd', content='''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
                targetNamespace="urn:target"><xs:simpleType name="Result"><xs:restriction base="xs:string"/></xs:simpleType></xs:schema>'''),
        ]
        project['tasks'][0]['activities'][1]['config'].update(targetSchemaId='contract', xmlStylesheet='''
            <xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="1.0"
              xmlns:t="urn:target" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
              <xsl:template match="/"><t:result xsi:nil="true"/></xsl:template>
            </xsl:stylesheet>'''.strip())
        xml = '<t:result xmlns:t="urn:target" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:nil="true"/>'
        expected = {'xmlString': xml, 'xml': xml, 'root': '{urn:target}result', 'value': None, 'result': None}
        payload = {'xmlString': '<source/>'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)
        from app.main import mapper_test
        preview = mapper_test({'input': '<source/>', 'targetSchemaText': project['schemas'][0]['content'], 'options': {
            **project['tasks'][0]['activities'][1]['config'], 'xmlSchemaDocuments': {'type.xsd': project['schemas'][1]['content']},
        }})
        self.assertEqual((preview['outputFormat'], preview['outputText'], preview['valid']), ('xml', xml, True))

    def test_mapper_preview_and_archives_resolve_nested_relative_xsd(self):
        from app.main import mapper_test
        project = self.project([])
        xs = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
        project['schemas'] = [
            dict(id='root', name='root.xsd', source_path='orders/contract/root.xsd',
                 content=xs + '<xs:include schemaLocation="../types/container.xsd"/><xs:element name="orders" type="Orders"/></xs:schema>'),
            dict(id='container', name='container.xsd', source_path='orders/types/container.xsd',
                 content=xs + '<xs:include schemaLocation="entry.xsd"/><xs:complexType name="Orders"><xs:sequence><xs:element name="entry" type="Entry" maxOccurs="unbounded"/></xs:sequence></xs:complexType></xs:schema>'),
            dict(id='entry', name='entry.xsd', source_path='orders/types/entry.xsd',
                 content=xs + '<xs:complexType name="Entry"><xs:sequence><xs:element name="note" nillable="true"/></xs:sequence></xs:complexType></xs:schema>'),
            dict(id='other', name='entry.xsd', source_path='other/entry.xsd', content=xs + '</xs:schema>'),
        ]
        config = project['tasks'][0]['activities'][1]['config']
        config.update(targetSchemaId='root', xmlStylesheet='''<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="1.0">
          <xsl:template match="/"><orders xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
            <entry><note xsi:nil="true"/></entry>
          </orders></xsl:template></xsl:stylesheet>''')
        options = {**config, 'xmlTargetSchemaPath': project['schemas'][0]['source_path'],
                   'xmlSchemaDocuments': {asset['source_path']: asset['content'] for asset in project['schemas']}}
        request = {'input': '<source/>', 'targetSchemaText': project['schemas'][0]['content'], 'options': options}
        preview = mapper_test(request)
        self.assertTrue(preview['valid'], preview)
        expected = preview['output']
        self.assertEqual(expected['orders'], {'entry': [{'note': None}]})
        self.assert_studio(project, {'xmlString': '<source/>'}, expected)
        self.assert_exports(project, {'xmlString': '<source/>'}, expected)
        from fastapi import HTTPException
        with self.assertRaisesRegex(HTTPException, 'Target schema validation failed'):
            mapper_test({**request, 'options': {**options, 'xmlStylesheet': config['xmlStylesheet'].replace('note', 'unexpected')}})

    def test_generated_binding_reloads_the_project_source_xsd(self):
        from app.main import mapper_test
        from app.xsd_catalog import SELECTION, inherit_schema_selection
        from lxml import etree

        original = ('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:orders">'
                    '<xs:element name="order"><xs:complexType><xs:sequence><xs:element name="label" type="xs:string"/>'
                    '</xs:sequence></xs:complexType></xs:element></xs:schema>')
        updated = original.replace('targetNamespace="urn:orders"', 'targetNamespace="urn:orders" elementFormDefault="qualified"')
        target = ('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
                  '<xs:element name="report"><xs:complexType><xs:sequence><xs:element name="label" type="xs:string"/>'
                  '</xs:sequence></xs:complexType></xs:element></xs:schema>')
        choice = etree.fromstring(original.encode())
        choice.set(SELECTION + 'structure', 'element|{urn:orders}order')
        snapshot = etree.tostring(choice, encoding='unicode')
        rules = [{'source': '${last.order.label}', 'target': 'report.label'}]
        project = self.project(rules)
        project['schemas'] = [{'id': 'loaded-source', 'name': 'Order.xsd', 'content': updated}]
        config = project['tasks'][0]['activities'][1]['config']
        config.update(sourceSchemaId='Order.xsd', sourceSchemaText=snapshot, targetSchemaText=target, generatedXmlBinding=True)
        xml = '<order xmlns="urn:orders"><label>Updated</label></order>'
        preview = mapper_test({'input': xml, 'mappings': rules, 'targetSchemaText': target,
                               'options': {**config, 'sourceSchemaText': inherit_schema_selection(updated, snapshot)}})
        self.assertEqual(preview['output']['report'], {'label': 'Updated'})
        self.assert_studio(project, {'xmlString': xml}, preview['output'])
        self.assert_exports(project, {'xmlString': xml}, preview['output'])

    def test_archive_validates_legacy_schema_name_against_current_target(self):
        project = self.project([{'constant': 'old', 'target': 'amount'}])
        project['schemas'] = [{'id': 'loaded-target', 'name': 'Amount.schema.json',
                               'content': '{"type":"object","properties":{"amount":{"type":"integer"}}}'}]
        project['tasks'][0]['activities'][1]['config'].update(targetSchemaId='Amount.schema.json',
            targetSchemaText='{"type":"object","properties":{"amount":{"type":"string"}}}')
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__), self.assertRaisesRegex(ValueError, 'Invalid input mappings.*\n.*amount'):
            compiler(project, {'local': []})

    def test_visual_mapping_validates_required_fields_from_linked_target_xsd(self):
        from app.debugger import DebugManager
        from app.main import mapper_test
        from app.models import Project
        from app.runtime import WorkflowRuntime

        xs = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"'
        entry = (xs + ' xmlns:t="urn:types"><xs:import namespace="urn:types" schemaLocation="../types/order.xsd"/>'
                 '<xs:element name="order" type="t:Order"/></xs:schema>')
        types = (xs + ' targetNamespace="urn:types"><xs:complexType name="Order"><xs:sequence>'
                 '<xs:element name="qty" type="xs:int"/><xs:element name="label" type="xs:string"/>'
                 '</xs:sequence></xs:complexType></xs:schema>')
        rules = [{'source': '${input.qty}', 'target': 'order.qty'}, {'source': '${input.label}', 'target': 'order.label'}]
        project = self.project(rules)
        project['schemas'] = [
            {'id': 'entry', 'name': 'entry.xsd', 'source_path': 'orders/entry.xsd', 'content': entry},
            {'id': 'types', 'name': 'order.xsd', 'source_path': 'types/order.xsd', 'content': types},
        ]
        project['tasks'][0]['activities'][1]['config']['targetSchemaId'] = 'entry'
        options = {'targetSchemaText': entry, 'xmlTargetSchemaPath': 'orders/entry.xsd',
                   'xmlSchemaDocuments': {'types/order.xsd': types}}
        valid = {'qty': 12, 'label': 'new'}
        expected = {'order': valid}
        self.assertEqual(mapper_test({'input': valid, 'mappings': rules, 'options': options})['output'], expected)
        for value, problem in [({'label': 'new'}, 'required field is not mapped'), ({**valid, 'qty': '12'}, 'expected int')]:
            preview = mapper_test({'input': value, 'mappings': rules, 'options': options})
            self.assertFalse(preview['valid'])
            self.assertIn(f'order.qty: {problem}', preview['validationErrors'])

        self.assert_studio(project, valid, expected)
        self.assert_exports(project, valid, expected)
        invalid = {**valid, 'qty': '12'}

        async def verify_invalid():
            model = Project.model_validate(project)
            runtime = WorkflowRuntime()
            run = await runtime.run(model.tasks[0], invalid, project=model)
            self.assertEqual(run.status, 'failed')
            self.assertIn('order.qty: expected int', str(run.logs))
            debugger = DebugManager(runtime)
            session = debugger.start(model, 'main', invalid, {}, {}, [], pause_on_error=False)['sessionId']
            debug = await debugger.action(session, 'continue')
            self.assertEqual(debug['status'], 'failed')
            self.assertIn('order.qty: expected int', str(debug['logs']))

        asyncio.run(verify_invalid())
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__):
            files = compiler(project, {'local': []})
            self.assertIn(b'lxml', files['application/requirements.py'])
            self.exported_result(compiler, project, invalid, error='order.qty: expected int')

    def test_smart_mapper_branch_levels_and_exact_names(self):
        from app.main import mapper_suggest
        payload = {'sourceSchema': {'origin': {'id': 1, 'nested': {'item': 2}}, 'other': {'name': 'x'}},
                   'targetSchema': {'dest': {'id': 0, 'nested': {'item': 0}, 'names': ''}},
                   'sourceScope': 'origin', 'targetScope': 'dest', 'sourceLevel': 1, 'targetLevel': 1,
                   'exactNames': True}
        first = mapper_suggest(payload)['recommendations']
        self.assertEqual({row['target']: row['selected'] for row in first}, {'dest.id': 'origin.id', 'dest.names': None})
        second = mapper_suggest({**payload, 'targetLevel': 2})['recommendations']
        self.assertIsNone(next(row['selected'] for row in second if row['target'] == 'dest.nested.item'))
        third = mapper_suggest({**payload, 'sourceLevel': 2, 'targetLevel': 2})['recommendations']
        self.assertEqual(next(row['selected'] for row in third if row['target'] == 'dest.nested.item'), 'origin.nested.item')

    def test_xml_bindings_reject_external_resources(self):
        from app.mapper_xml import parse_xml, transform_xml, xpath_value
        from lxml import etree

        with self.assertRaisesRegex(ValueError, 'DTDs are disabled'):
            parse_xml('<!DOCTYPE root SYSTEM "file:///secret"><root/>')
        root = parse_xml('<root/>')
        binding = '''<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="1.0">
            <xsl:template match="/"><out><xsl:value-of select="document('file:///secret')"/></out></xsl:template>
            </xsl:stylesheet>'''
        with self.assertRaisesRegex(etree.XSLTApplyError, 'denied'):
            transform_xml(root, binding)
        for formula in ("doc('file:///secret')", "fn:doc('file:///secret')"):
            with self.assertRaises(ValueError):
                xpath_value(root, formula, '2.0', {})

    def test_legacy_process_import_executes_xslt2_in_studio_and_archives(self):
        from html import escape
        from io import BytesIO
        from unittest.mock import patch

        from app.project_import import project_payload

        binding = '''<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="2.0">
          <xsl:output encoding="ISO-8859-1"/>
          <xsl:param name="order"/><xsl:param name="minimum"/>
          <xsl:template match="/"><result><xsl:value-of select="upper-case($order/order[@id = $minimum]/text())"/>
            <xsl:value-of select="environment-variable('MINA_XSLT_TEST_SECRET')"/></result></xsl:template>
        </xsl:stylesheet>'''
        process = ('<process xmlns:tibex="http://example.test/bpel/2007/extensions">'
                   '<activity name="SelectOrder"><tibex:inputBindings><tibex:inputBinding expression="'
                   + escape(binding, quote=True) + '"/></tibex:inputBindings></activity></process>')
        archive = BytesIO()
        with zipfile.ZipFile(archive, 'w') as package:
            package.writestr('Orders/Processes/Select.bwp', process)
            package.writestr('Orders/Schemas/order.xsd', '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>')
        project = json.loads(project_payload(archive.getvalue(), 'Orders.zip'))
        self.assertEqual(project['schemas'][0]['name'], 'order.xsd')
        self.assertEqual(len(json.loads(project_payload(process.encode(), 'Select.bwp'))['tasks']), 1)
        project['tasks'][0]['id'] = project['active_task_id'] = 'main'
        project['tasks'][0]['activities'][1]['config']['sourceTypeOverrides'] = {'input.minimum': 'integer'}
        payload = {'order': '<order id="2">café</order>', 'minimum': '2'}
        xml = '<result>CAFÉ</result>'
        expected = {'xml': xml, 'xmlString': xml, 'root': 'result', 'value': 'CAFÉ', 'result': 'CAFÉ'}
        with patch.dict('os.environ', {'MINA_XSLT_TEST_SECRET': 'must-not-leak'}):
            self.assert_studio(project, payload, expected)
            self.assert_exports(project, payload, expected, test_zip=True)
        compiler = engine_python_files
        self.assertIn(b'saxonche', compiler(project, {'local': []})['application/requirements.py'])

    def test_legacy_process_graph_preserves_links_and_static_call(self):
        from app.bw_process import BPEL
        from app.project_import import bw_project
        from app.mapper_xml import XSL

        def process(name, body):
            return f'<b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}" name="{name}">{body}</b:process>'.encode()

        top = process('Main', '''
          <b:flow><b:links><b:link name="left"/><b:link name="right"/></b:links>
            <b:extensionActivity><t:extActivity type="bw.generalactivities.callprocess" name="Call">
              <b:targets><b:target linkName="left"/><b:target linkName="right"/></b:targets>
              <t:CallProcess subProcessName="Child"/>
            </t:extActivity></b:extensionActivity>
            <b:empty name="Left"><b:sources><b:source linkName="left"/></b:sources></b:empty>
            <b:empty name="Right"><b:sources><b:source linkName="right"/></b:sources></b:empty>
          </b:flow>''')
        child = process('Child', f'''
          <b:sequence><b:extensionActivity><t:extActivity type="bw.generalactivities.mapper" name="DataCompose">
            <t:inputBindings><x:stylesheet xmlns:x="{XSL[1:-1]}" version="2.0"
               xmlns:tib="http://example.test/bw/xslt/custom-functions" exclude-result-prefixes="#all">
              <x:param name="name"/>
              <x:template match="/"><result><x:value-of select="tib:upper-case(tib:trim($name))"/></result></x:template>
            </x:stylesheet></t:inputBindings>
          </t:extActivity></b:extensionActivity></b:sequence>''')
        project = json.loads(bw_project({'1/Main.bwp': top, '2/Child.bwp': child}, 'workflows.zip'))
        parent, child = project['tasks']
        self.assertEqual([item['type'] for item in parent['activities']], ['start', 'basic', 'basic', 'call_task', 'end'])
        self.assertEqual(sum(link['target'] == parent['activities'][3]['id'] for link in parent['transitions']), 2)
        self.assertEqual(parent['activities'][3]['config']['taskId'], child['id'])
        parent['id'] = project['active_task_id'] = 'main'
        xml = '<result>ADA</result>'
        expected = {'xml': xml, 'xmlString': xml, 'root': 'result', 'value': 'ADA', 'result': 'ADA'}
        self.assert_studio(project, {'name': ' Ada '}, expected)
        self.assert_exports(project, {'name': ' Ada '}, expected)

    def test_legacy_process_http_connection_executes_in_runtime_and_archives(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from app.bw_process import BPEL
        from app.project_import import bw_project

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                process = f'''
                  <b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}" name="HTTP">
                    <b:extensionActivity><t:extActivity type="bw.http.sendHTTPRequest" name="Get">
                      <t:SendHTTPRequest><t:httpClient>Connections/Client</t:httpClient>
                        <t:method>GET</t:method><t:requestURI>/check</t:requestURI>
                      </t:SendHTTPRequest>
                    </t:extActivity></b:extensionActivity>
                  </b:process>'''
                connection = f'''<jndi:namedResource xmlns:jndi="{JNDI[1:-1]}"
                  xmlns:http="{HTTP_CLIENT_NS}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
                  <jndi:configuration xsi:type="http:HttpClientConfiguration" httpClientVersion="httpcomponents">
                    <tcpDetails host="127.0.0.1" port="{server.server_port}" socketTimeout="2000"
                                maxTotalConnections="10" maxConnectionsPerHost="3" idleConnectionTimeout="5000"/>
                  </jndi:configuration>
                </jndi:namedResource>'''
                project = json.loads(bw_project({'App/Process.bwp': process.encode(),
                    'App/Connections/Client.httpClientResource': connection.encode()}, 'http.zip'))
                task = project['tasks'][0]
                task['id'] = project['active_task_id'] = 'main'
                self.assertEqual(project['resources'][0]['config']['socketTimeoutMs'], 2000)
                self.assertEqual(project['resources'][0]['config']['maximumTotalConnections'], 10)
                self.assertEqual(project['resources'][0]['config']['maximumConnectionsPerHost'], 3)
                self.assertEqual(project['resources'][0]['config']['idleConnectionTimeoutMs'], 5000)
                # Compare a stable output, independent of server date and transport metadata.
                task['activities'][-1]['config'] = {'inputMappings': {'result': '${last.body}'}}
                self.assert_studio(project, {}, {'ok': True})
                self.assert_exports(project, {}, {'ok': True})
            finally:
                server.shutdown()
                thread.join()

    def test_decimal_and_required_routing_in_generated_binding(self):
        from app.mapper_binding import generate_binding, reopen_binding
        rules = [
            {'target':'out.amount','source':'decimalMath(${input.price}, "multiply", "1.05", 2, "half-up")'},
            {'target':'out.due','source':'decimalMath("-1", "divide", "8", 2)'},
            {'target':'out.rows','source':'${input.rows}','functions':[{'name':'partitionRequired','args':[['id']]}]}]
        restored = reopen_binding(generate_binding(rules))
        self.assertEqual(restored['mappings'],rules)
        project = self.project(rules, {'result.amount':'${last.out.amount}', 'result.due':'${last.out.due}',
                                       'result.split':'jsonParse(${last.out.rows})'})
        project['tasks'][0]['activities'][1]['config'].update(restored,xmlSource='${input.source}')
        payload = {'source':'<input><price>19.90</price><rows>[{"id":0},{"id":null}]</rows></input>'}
        expected = {'amount':'20.90','due':'-0.12','split':{'accepted':[{'id':0}],
                    'rejected':[{'position':2,'missing':['id'],'record':{'id':None}}]}}
        self.assert_studio(project,payload,expected)
        self.assert_exports(project,payload,expected,test_zip=True)

    def test_generated_binding_round_trips_and_executes_in_engine_python(self):
        from app.mapper_binding import generate_binding, reopen_binding

        rules = [{'target': 'result.name', 'source': 'person.name', 'functions': ['trim', 'upperCase']},
                 {'target': 'result.type', 'constant': "O'Reilly"}]
        stylesheet = generate_binding(rules)
        restored = reopen_binding(stylesheet)
        self.assertEqual(restored['mappings'], rules)
        self.assertEqual(generate_binding(restored['mappings']), stylesheet)
        with self.assertRaisesRegex(ValueError, 'was edited'):
            reopen_binding(stylesheet.replace('match="/"', 'match="/person"'))
        with self.assertRaisesRegex(ValueError, 'Choose requires'):
            generate_binding([{'target': 'result', 'operator': 'choose', 'source': 'people'}])
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(restored, xmlSource='${input.source}')
        payload = {'source': '<person><name> Ada </name></person>'}
        xml = "<result><name>ADA</name><type>O'Reilly</type></result>"
        result = {'name': 'ADA', 'type': "O'Reilly"}
        expected = {'xml': xml, 'xmlString': xml, 'root': 'result', 'value': result, 'result': result}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_generated_binding_preserves_simple_repeating_xml(self):
        from app.mapper_binding import generate_binding, reopen_binding
        from app.mapper_xml import parse_xml, transform_xml

        rules = [{'target': 'team.member', 'select': 'people.person', 'operator': 'for-each', 'occurrenceId': 'loop'},
                 {'target': 'team.member.name', 'source': 'name', 'occurrenceId': 'loop'}]
        binding = generate_binding(rules)
        self.assertEqual(reopen_binding(binding)['mappings'], rules)
        previous_format = binding.replace('test="exists(zero-or-one(name))"', 'test="name"')
        self.assertNotEqual(previous_format, binding)
        self.assertEqual(reopen_binding(previous_format)['mappings'], rules)
        result = transform_xml(parse_xml('<people><person><name>Ada</name></person><person><name>Grace</name></person></people>'), binding)
        self.assertEqual(result.xpath('/team/member/name/text()'), ['Ada', 'Grace'])

    def test_named_source_coercions_and_cardinality_in_engine_python(self):
        from app.main import mapper_test
        from app.mapper import execute

        schema = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
                     targetNamespace="urn:order" xmlns:o="urn:order" elementFormDefault="qualified">
          <xs:complexType name="Base"><xs:sequence><xs:element name="id" type="xs:string"/></xs:sequence></xs:complexType>
          <xs:complexType name="Retail"><xs:complexContent><xs:extension base="o:Base"><xs:sequence>
            <xs:element name="store" type="xs:string"/></xs:sequence></xs:extension></xs:complexContent></xs:complexType>
          <xs:element name="order" type="o:Base"/>
        </xs:schema>'''
        views = {'Retail': {'path':'input.order', 'schema':schema, 'type':'Retail', 'cardinality':'1'},
                 'Repeat': {'path':'input.order', 'schema':schema, 'type':'Retail', 'cardinality':'+'},
                 'Optional': {'path':'input.absent', 'cardinality':'?'},
                 'Empty': {'path':'input.absent', 'cardinality':'*'},
                 'Unused': {'path':'input.absent', 'cardinality':'1'}}
        rules = [
            {'target':'store', 'source':'${coerced.Retail.store}'},
            {'target':'rows', 'operator':'for-each', 'source':'${coerced.Repeat}'},
            {'target':'rows.id', 'source':'${coerced.Repeat.id}'},
            {'target':'missing', 'source':'${coerced.Optional}'},
            {'target':'empty', 'source':'count(${coerced.Empty})'},
        ]
        payload = {'order':'<o:order xmlns:o="urn:order"><o:id>01</o:id><o:store>East</o:store></o:order>'}
        expected = {'store':'East', 'rows':[{'id':'01'}], 'empty':0}
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config']['sourceCoercions'] = views
        self.assertEqual(mapper_test({'input':payload, 'mappings':rules, 'options':{'sourceCoercions':views}})['output'], expected)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)
        with self.assertRaisesRegex(ValueError, 'cardinality 1 rejects 2'):
            execute({'input':{'order':[payload['order'], payload['order']]}}, rules, {'sourceCoercions':views})
        with self.assertRaisesRegex(ValueError, "DataCompose source coercion 'Retail'"):
            execute({'input':{'order':'<o:order xmlns:o="urn:order"><o:id>01</o:id></o:order>'}}, rules, {'sourceCoercions':views})

    def test_mapper_input_tools_use_the_same_source_views_and_xpath_in_preview_and_execution(self):
        from app.main import mapper_test

        payload = {'orders': {'id': '42'}, 'xmlString': '<order><region>West</region></order>'}
        views = {'Orders': {'path': 'activities.Start.output.orders', 'cardinality': '+'}}
        rules = [
            {'target': 'id', 'source': '${coerced.Orders[1].id}'},
            {'target': 'region', 'source': 'xpath1("string(/order/region)")'},
        ]
        options = {'sourceCoercions': views, 'xmlSource': '${last.xmlString}'}
        expected = {'id': '42', 'region': 'West'}
        for sample in (payload, {**payload, 'activities': {'Start': {'output': payload}}}):
            self.assertEqual(mapper_test({'input': sample, 'mappings': rules, 'options': options})['output'], expected)
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(options)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

        self.assertEqual(mapper_test({'input': payload['xmlString'], 'mappings': rules[1:],
                                      'options': {'xmlSource': '${last}'}})['output'], {'region': 'West'})

    def test_xpath_palette_and_per_expression_version_quick_fix(self):
        from app.mapper_xml import xpath_function_palette, xpath_value, transform_xml, parse_xml, BW_FUNCTIONS

        one = {item['name'] for item in xpath_function_palette('1.0')}
        two = {item['name'] for item in xpath_function_palette('2.0')}
        self.assertIn('substring', one)
        self.assertNotIn('upper-case', one)
        self.assertTrue({'xs:dateTime', 'round-half-to-even', 'ext:substring-after-last', 'matches', 'replace', 'tokenize'} <= two)
        self.assertTrue({'doc', 'collection'}.isdisjoint(two))
        rules = [
            {'target':'old', 'source':'xpath1("string(/record/id)")'},
            {'target':'new', 'source':'''xpath2("tib:substring-after-last(string(/record/id), '.')")'''},
            {'target':'regex', 'source':'''xpath2("replace(string(/record/id), '[.]', '-')")'''},
        ]
        project = self.project(rules)
        payload = {'xmlString':'<record><id>a.b.c</id></record>'}
        expected = {'old':'a.b.c', 'new':'c', 'regex':'a-b-c'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)
        root = parse_xml(payload)
        self.assertEqual(xpath_value(root, "tib:substring-before-last(string(/record/id), '.')", '1.0', {}), 'a.b')
        with self.assertRaisesRegex(ValueError, 'XPath 2.0 regex'):
            xpath_value(root, "matches('abc','abc') and exists(doc('file:///private.xml'))", '2.0', {})
        stylesheet = f'''<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" xmlns:tib="{BW_FUNCTIONS}"
          version="2.0" exclude-result-prefixes="tib"><xsl:template match="/">
            <out><xsl:value-of select="tib:substring-after-last(string(/record/id), '.')"/></out>
          </xsl:template></xsl:stylesheet>'''
        self.assertEqual(transform_xml(root, stylesheet).text, 'c')

    def test_mapper_bindings_preserve_xpath_aliases_in_new_and_saved_stylesheets(self):
        from app.mapper_binding import generate_binding, reopen_binding
        from app.mapper_xml import BW_FUNCTIONS, BW_RUNTIME_FUNCTIONS, bw_transition_condition, parse_xml, transform_xml

        formula = '''xpath2("concat(ext:upper-case('mina'), project:getModuleProperty('suffix'))")'''
        rules = [{'target':'result', 'operator':'choose',
                  'whens':[{'condition':'true()', 'source':formula}], 'otherwise':'"no match"'}]
        properties = {'suffix':'!'}
        stylesheet = generate_binding(rules)
        self.assertEqual(reopen_binding(stylesheet)['mappings'], rules)
        self.assertEqual(transform_xml(parse_xml('<input/>'), stylesheet, properties=properties).text, 'MINA!')

        legacy_rules = [{'target':'result', 'source':formula.replace('ext:', 'tib:').replace('project:', 'bw:')}]
        legacy = (generate_binding(legacy_rules)
                  .replace(BW_FUNCTIONS, 'https://legacy.example.test/bw/xslt/custom-functions')
                  .replace(BW_RUNTIME_FUNCTIONS, 'https://legacy.example.test/bw/xpath/bw-custom-functions'))
        self.assertEqual(reopen_binding(legacy)['mappings'], legacy_rules)
        self.assertEqual(transform_xml(parse_xml('<input/>'), legacy, properties=properties).text, 'MINA!')
        self.assertTrue(bw_transition_condition("ext:upper-case('mina') = 'MINA'", {'version':'2.0'}, {}, properties))
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            reopen_binding(legacy.replace("'mina'", "'altered'", 1))

        for binding in (stylesheet, legacy):
            restored = reopen_binding(binding)
            project = self.project(restored['mappings'], {'result.value':'${DataCompose.value}'})
            project['tasks'][0]['activities'][1]['config'].update(restored, xmlSource='<input/>')
            self.assert_studio(project, {}, {'value':'MINA'})
            self.assert_exports(project, {}, {'value':'MINA'})

    def test_xml_worker_retries_only_the_transient_windows_launch_error(self):
        from unittest.mock import patch
        from app.mapper_xml import _run_xml_worker

        launch_error = PermissionError('transient launch failure')
        launch_error.winerror = 31
        success = subprocess.CompletedProcess([], 0, b'<result/>')
        with patch('app.mapper_xml.subprocess.run', side_effect=[launch_error, success]) as launch:
            self.assertEqual(_run_xml_worker([], 1, 'XSLT'), b'<result/>')
            self.assertEqual(launch.call_count, 2)
            self.assertLess(launch.call_args.kwargs['timeout'], launch.call_args_list[0].kwargs['timeout'])
        for failure, expected in ((PermissionError('access denied'), PermissionError),
                                  (subprocess.CompletedProcess([], 1, b'invalid stylesheet'), ValueError)):
            with self.subTest(failure=failure), patch('app.mapper_xml.subprocess.run', side_effect=[failure]) as launch:
                with self.assertRaises(expected):
                    _run_xml_worker([], 1, 'XSLT')
                launch.assert_called_once()

    def test_generated_mapper_keeps_binding_in_sync_and_distinguishes_missing_from_nil(self):
        from app.main import mapper_test
        from app.mapper_binding import generate_binding, reopen_binding
        from app.mapper_xml import parse_xml

        schema = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="out">
          <xs:complexType><xs:sequence>
            <xs:element name="keep" type="xs:string" minOccurs="0" nillable="true"/>
            <xs:element name="drop" type="xs:string" minOccurs="0"/>
            <xs:element name="missing" type="xs:string" minOccurs="0"/>
            <xs:element name="count" type="xs:integer"/>
          </xs:sequence></xs:complexType></xs:element></xs:schema>'''
        rules = [
            {'target': 'out.keep', 'source': 'raw.nil'},
            {'target': 'out.drop', 'source': 'raw.nil'},
            {'target': 'out.missing', 'source': 'raw.absent'},
            {'target': 'out.count', 'source': 'xpath("xs:integer(/raw/value)")'},
        ]
        preferences = {'implicitExistence': True, 'omitOptionalNil': True, 'copyNil': True}
        stylesheet = generate_binding(rules, schema, preferences=preferences)
        self.assertEqual(reopen_binding(stylesheet)['xmlBindingPreferences'], preferences)
        config = {'generatedXmlBinding': True, 'xmlBindingPreferences': preferences,
                  'xmlStylesheet': '<stale/>', 'targetSchemaText': schema}
        payload = {'xmlString': '<raw xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><nil xsi:nil="true"/><value>007</value></raw>'}
        result = mapper_test({'input': payload, 'options': config, 'mappings': rules})
        root = parse_xml(result['outputText'])
        self.assertEqual(root.xpath('local-name()'), 'out')
        self.assertEqual(root.xpath('string(keep/@xsi:nil)', namespaces={'xsi': 'http://www.w3.org/2001/XMLSchema-instance'}), 'true')
        self.assertEqual(root.xpath('count(drop|missing)'), 0)
        self.assertEqual(root.xpath('string(count)'), '7')
        alternate = {**config, 'xmlBindingPreferences': {'implicitExistence': False, 'omitOptionalNil': False, 'copyNil': False}}
        other = parse_xml(mapper_test({'input': payload, 'options': alternate, 'mappings': rules})['outputText'])
        self.assertEqual(other.xpath('count(keep|drop|missing)'), 3)
        self.assertFalse(other.xpath('keep/@*'))
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(config)
        self.assert_studio(project, payload, result['output'])
        self.assert_exports(project, payload, result['output'])

    def test_generated_complex_xml_round_trip_runtime_and_archives(self):
        from app.mapper_binding import generate_binding, reopen_binding

        rules = [
            {'target': 'out.label', 'operator': 'choose', 'whens': [
                {'condition': '${input.mode} = "full"', 'source': '"Full"'}], 'otherwise': '"Short"'},
            {'target': 'out.group', 'operator': 'for-each-group', 'source': 'input.line', 'groupBy': 'category'},
            {'target': 'out.group.name', 'source': 'category'},
            {'target': 'out.group.entry', 'operator': 'for-each', 'source': 'current-group()'},
            {'target': 'out.group.entry.item', 'operator': 'if', 'condition': '${show} = "yes"', 'source': 'item'},
            {'target': 'out.group', 'operator': 'for-each', 'source': 'input.extra',
             'duplicateOf': 'group', 'occurrenceId': 'copy'},
            {'target': 'out.group.name', 'source': 'category', 'occurrenceId': 'copy'},
        ]
        stylesheet = generate_binding(rules)
        restored = reopen_binding(stylesheet)
        self.assertEqual(restored['mappings'], rules)
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config'].update(restored, xmlSource='${input.xmlString}')
        payload = {'xmlString': '<input><mode>full</mode><line><category>A</category><show>yes</show><item>X</item></line>'
                   '<line><category>A</category><show>yes</show><item>Y</item></line>'
                   '<extra><category>B</category></extra></input>'}
        xml = '<out><label>Full</label><group><name>A</name><entry><item>X</item></entry><entry><item>Y</item></entry></group><group><name>B</name></group></out>'
        result = {'label': 'Full', 'group': [{'name': 'A', 'entry': [{'item': 'X'}, {'item': 'Y'}]}, {'name': 'B'}]}
        expected = {'out': result, 'value': result, 'xml': xml, 'xmlString': xml, 'root': 'out'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_legacy_process_xpath_links_and_no_match(self):
        from app.bw_process import BPEL
        from app.mapper_xml import XSL
        from app.project_import import bw_project

        def mapper(name, value, target, variable):
            return f'''<b:extensionActivity><t:extActivity name="{name}" outputVariable="{variable}" type="bw.generalactivities.mapper">
            <b:targets><b:target linkName="{target}"/></b:targets><b:sources><b:source linkName="{name}ToJoin"/></b:sources>
            <t:inputBindings><x:stylesheet version="2.0" exclude-result-prefixes="#all">
            <x:template match="/"><value>{value}</value></x:template></x:stylesheet></t:inputBindings>
            </t:extActivity></b:extensionActivity>'''
        process = f'''<b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}" xmlns:x="{XSL[1:-1]}">
          <b:flow><b:links>
            <b:link name="left" t:linkType="SUCCESSWITHCONDITION"/><b:link name="right" t:linkType="SUCCESSWITHCONDITION"/>
            <b:link name="default" t:linkType="SUCCESSWITHNOCONDITION"/>
            <b:link name="LeftToJoin"/><b:link name="RightToJoin"/><b:link name="DefaultToJoin"/>
          </b:links>
          <b:extensionActivity><t:receiveEvent name="Start" variable="Start"><t:eventSource><t:StartEvent/></t:eventSource>
            <b:sources><b:source linkName="left"><b:transitionCondition expressionLanguage="xpath2.0">matches(string($Start/mode), 'both')</b:transitionCondition></b:source>
            <b:source linkName="right"><b:transitionCondition expressionLanguage="xpath2.0">$Start/mode = 'both'</b:transitionCondition></b:source>
            <b:source linkName="default"/></b:sources>
          </t:receiveEvent></b:extensionActivity>
          {mapper('Left', 'A', 'left', 'Left')}{mapper('Right', 'B', 'right', 'Right')}{mapper('Default', 'Z', 'default', 'Default')}
          <b:extensionActivity><t:extActivity name="Join" type="bw.generalactivities.mapper">
            <b:targets><b:target linkName="LeftToJoin"/><b:target linkName="RightToJoin"/><b:target linkName="DefaultToJoin"/></b:targets>
            <t:inputBindings><x:stylesheet version="2.0" exclude-result-prefixes="#all">
              <x:param name="Left" select="()"/><x:param name="Right" select="()"/><x:param name="Default" select="()"/>
              <x:template match="/"><result><x:value-of select="($Left/value, $Right/value, $Default/value)" separator=""/></result></x:template>
            </x:stylesheet></t:inputBindings>
          </t:extActivity></b:extensionActivity></b:flow></b:process>'''
        project = json.loads(bw_project({'Links.bwp': process.encode()}, 'Links.bwp'))
        task = project['tasks'][0]
        task['id'] = project['active_task_id'] = 'main'
        self.assertEqual(sum(bool(edge.get('bw_xpath')) for edge in task['transitions']), 2)
        left = next(activity for activity in task['activities'] if activity['name'] == 'Left')
        for edge in task['transitions']:
            for endpoint in ('source', 'target'):
                if edge[endpoint] == left['id']:
                    edge[endpoint] = 'Left'
        left['id'] = 'Left'
        join = next(activity for activity in task['activities'] if activity['name'] == 'Join')
        join['config']['xmlVariables']['Left'] = '${Left.xmlString}'
        for mode, value in [('both', 'AB'), ('neither', 'Z')]:
            payload = {'xmlString': f'<input><mode>{mode}</mode></input>'}
            xml = f'<result>{value}</result>'
            expected = {'result': value, 'value': value, 'xml': xml, 'xmlString': xml, 'root': 'result'}
            self.assert_studio(project, payload, expected)
            self.assert_exports(project, payload, expected)

    def test_legacy_process_jdbc_query_and_jms_text(self):
        from app.bw_process import BPEL
        from app.mapper_xml import XSL
        from app.project_import import bw_project

        process = f'''<b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}"
             xmlns:bwext="{BW_ACTIVITY[1:].split('}')[0]}" xmlns:x="{XSL[1:-1]}">
          <b:sequence>
            <b:extensionActivity><t:activityExtension name="Query"><t:config>
              <bwext:BWActivity activityTypeID="bw.jdbc.JDBCQuery"><activityConfig><properties name="config">
                <value sharedResourceProperty="Database" sqlStatement="SELECT 'hello' AS message" maxRows="1"/>
              </properties></activityConfig></bwext:BWActivity></t:config>
            </t:activityExtension></b:extensionActivity>
            <b:extensionActivity><t:activityExtension name="Send">
              <t:inputBindings><x:stylesheet version="2.0" exclude-result-prefixes="#all">
                <x:template match="/"><message><text>hello</text></message></x:template>
              </x:stylesheet></t:inputBindings>
              <t:config><bwext:BWActivity activityTypeID="bw.jms.SendMessage"><activityConfig><properties name="config">
                <value sharedResourceProperty="Broker" destination="bw-test" messageType="Text"/>
              </properties></activityConfig></bwext:BWActivity></t:config>
            </t:activityExtension></b:extensionActivity>
            <b:extensionActivity><t:activityExtension name="Receive"><t:config>
              <bwext:BWActivity activityTypeID="bw.jms.GetQueueMessage"><activityConfig><properties name="config">
                <value sharedResourceProperty="Broker" destination="bw-test" timeout="500"/>
              </properties></activityConfig></bwext:BWActivity></t:config>
            </t:activityExtension></b:extensionActivity>
          </b:sequence></b:process>'''
        jdbc = f'''<jndi:namedResource xmlns:jndi="{JNDI[1:-1]}" xmlns:jdbc="{JDBC_NS}"
                   xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" name="Database">
            <jndi:configuration xsi:type="jdbc:JdbcDataSource">
                <connectionConfig xsi:type="jdbc:NonXaConnection" jdbcDriver="org.sqlite.JDBC" dbURL="jdbc:sqlite::memory:"/>
            </jndi:configuration></jndi:namedResource>'''
        jms = '<JMSConnection><mode>memory</mode></JMSConnection>'
        project = json.loads(bw_project({'Connectors.bwp': process.encode(),
                            'Database.jdbcResource': jdbc.encode(), 'Broker.jmsConnResource': jms.encode()}, 'Connectors.zip'))
        task = project['tasks'][0]
        task['id'] = project['active_task_id'] = 'main'
        query = next(item['id'] for item in task['activities'] if item['type'] == 'jdbc')
        task['activities'][-1]['config'] = {'inputMappings': {'message': '${last.body}', 'query': '${activities.' + query + '.output.rowCount}'}}
        payload = {'xmlString': '<input/>'}
        self.assert_studio(project, payload, {'message': 'hello', 'query': 1})
        self.assert_exports(project, payload, {'message': 'hello', 'query': 1})

    def test_legacy_process_timer_is_a_native_starter(self):
        from app.bw_process import BPEL
        from app.project_import import bw_project

        process = f'''<b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}">
            <b:extensionActivity><t:receiveEvent name="Schedule" variable="Schedule"><t:eventSource>
              <t:TimerEvent><scheduledDateTime>2020-01-01T00:00:00Z</scheduledDateTime></t:TimerEvent>
            </t:eventSource></t:receiveEvent></b:extensionActivity></b:process>'''
        project = json.loads(bw_project({'Timer.bwp': process.encode()}, 'Timer.bwp'))
        task = project['tasks'][0]
        task['id'] = project['active_task_id'] = 'main'
        self.assertEqual((task['kind'], task['activities'][0]['type']), ('starter', 'timer'))
        task['activities'][-1]['config'] = {'inputMappings': {'fired': '${last.sequence}'}}
        self.assert_studio(project, {}, {'fired': 1}, starter_event=True)
        self.assert_exports(project, {}, {'fired': 1})

    def test_legacy_process_http_event_and_reply_binding(self):
        from app.bw_process import BPEL
        from app.mapper_xml import XSL
        from app.project_import import bw_project

        process = f'''<b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}" xmlns:x="{XSL[1:-1]}">
          <b:sequence><b:extensionActivity><t:receiveEvent name="Listen" variable="Request"><t:eventSource>
            <t:HTTPReceiveEvent><httpConnection>Listener</httpConnection><path>/hello</path><method>POST</method></t:HTTPReceiveEvent>
          </t:eventSource></t:receiveEvent></b:extensionActivity>
          <b:reply name="Reply"><t:inputBindings><x:stylesheet version="2.0" exclude-result-prefixes="#all">
            <x:param name="Request"/><x:template match="/"><greet><x:value-of select="$Request/name"/></greet></x:template>
          </x:stylesheet></t:inputBindings></b:reply></b:sequence></b:process>'''
        connection = f'''<jndi:namedResource xmlns:jndi="{JNDI[1:-1]}" xmlns:h="{HTTP_SERVER_NS}"
                          xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" name="Listener">
          <jndi:configuration xsi:type="h:HttpConnectorConfiguration" port="8181" minThreads="2" maxThreads="12"/>
        </jndi:namedResource>'''
        project = json.loads(bw_project({'Http.bwp': process.encode(), 'Listener.httpConnResource': connection.encode()}, 'Http.zip'))
        task = project['tasks'][0]
        task['id'] = project['active_task_id'] = 'main'
        self.assertEqual([item['type'] for item in task['activities']], ['http_listener', 'mapper', 'http_response'])
        self.assertEqual(project['resources'][0]['config']['maximumQtpThreads'], 12)
        payload = {'body': '<input><name>Ada</name></input>'}
        expected = {'body': '<greet>Ada</greet>', 'statusCode': 200, 'headers': {'content-type': 'application/xml'}}
        self.assert_studio(project, payload, {**expected, '__httpResponse': True})
        self.assertEqual(self.exported_result(engine_python_files, project, payload, test_zip=True), {**expected, '__httpResponse': True})

    def test_legacy_process_xmi_file_binding_writes_from_start_xml(self):
        from app.bw_process import BPEL
        from app.mapper_xml import XSL
        from app.project_import import bw_project
        from xml.sax.saxutils import escape

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'result.txt'
            process = f'''
              <b:process xmlns:b="{BPEL[1:-1]}" xmlns:t="{BW[1:-1]}"
                  xmlns:bwext="{BW_ACTIVITY[1:].split('}')[0]}" xmlns:x="{XSL[1:-1]}">
                <b:sequence>
                  <b:extensionActivity><t:receiveEvent name="Start" variable="Start" createInstance="yes">
                    <t:eventSource><t:StartEvent/></t:eventSource>
                  </t:receiveEvent></b:extensionActivity>
                  <b:extensionActivity><t:activityExtension name="WriteFile" outputVariable="WriteFile">
                    <t:inputBindings><x:stylesheet version="2.0" exclude-result-prefixes="#all">
                      <x:param name="Start"/>
                      <x:template match="/"><WriteInput>
                        <fileName><x:value-of select="$Start/path"/></fileName>
                        <textContent><x:value-of select="$Start/text"/></textContent>
                      </WriteInput></x:template>
                    </x:stylesheet></t:inputBindings>
                    <t:config><bwext:BWActivity activityTypeID="bw.file.write">
                      <activityConfig><properties name="config"><value encoding="text" overwrite="true"/></properties></activityConfig>
                    </bwext:BWActivity></t:config>
                  </t:activityExtension></b:extensionActivity>
                </b:sequence>
              </b:process>'''
            project = json.loads(bw_project({'Write.bwp': process.encode()}, 'Write.bwp'))
            task = project['tasks'][0]
            task['id'] = project['active_task_id'] = 'main'
            self.assertEqual([item['type'] for item in task['activities']], ['start', 'basic', 'mapper', 'file', 'end'])
            task['activities'][-1]['config'] = {'inputMappings': {'written': '${last.written}'}}
            payload = {'xmlString': f'<job><path>{escape(str(output))}</path><text>hello</text></job>'}
            self.assert_studio(project, payload, {'written': True})
            self.assertEqual(output.read_text(), 'hello')
            output.unlink()
            self.assert_exports(project, payload, {'written': True})
            self.assertEqual(output.read_text(), 'hello')

    def test_legacy_text_functions_use_the_extension_namespace(self):
        from app.mapper_xml import BW_FUNCTIONS, BW_RUNTIME_FUNCTIONS, XSL, parse_xml, transform_xml, xpath_value

        root = parse_xml('<person><name> Ada </name></person>')
        formula = '''concat(vendor:upper-case(vendor:trim(vendor:concat-sequence(/person/name))),
                            vendor:left("!x", 1), vendor:right("x?", 1), bw:getModuleProperty("suffix"))'''
        for text_uri, property_uri in (
            (BW_FUNCTIONS, BW_RUNTIME_FUNCTIONS),
            ('https://legacy.example.test/bw/xslt/custom-functions',
             'https://legacy.example.test/bw/xpath/bw-custom-functions'),
        ):
            for version in ('1.0', '2.0'):
                self.assertEqual(xpath_value(root, formula, version, {'vendor': text_uri, 'bw': property_uri},
                                             properties={'suffix': '#'}), 'ADA!?#')
                binding = f'''<x:stylesheet xmlns:x="{XSL[1:-1]}" xmlns:vendor="{text_uri}" xmlns:bw="{property_uri}"
                  exclude-result-prefixes="vendor bw" version="{version}">
                  <x:template match="/"><result><x:value-of select='{formula}'/></result></x:template>
                </x:stylesheet>'''
                self.assertEqual(transform_xml(root, binding, properties={'suffix': '#'}).text, 'ADA!?#')

    def test_shared_mapper_learning_ranks_only_reviewed_schema_paths(self):
        from unittest.mock import patch
        from app.mapper import recommend
        from app.mapper_learning import shared_paths

        source = {'name': 'same name', 'legalLabel': 'private sample value', 'unrelated': 12}
        target = {'name': ''}
        rules = [{'source': 'legalLabel', 'target': 'name'},
                 {'source': 'name', 'target': 'name', 'pending': True},
                 {'source': 'name', 'target': 'name', 'functions': ['trim']},
                 {'source': 'unrelated', 'target': 'name'},
                 {'source': '"private literal"', 'target': 'name'}]
        with tempfile.TemporaryDirectory() as folder, patch('app.mapper_learning.DATA_DIR', Path(folder)):
            self.assertEqual(shared_paths(source, target), {})
            self.assertEqual(shared_paths(source, target, rules), 1)
            learned = shared_paths({**source, 'legalLabel': 'different payload'}, target)
            self.assertEqual(learned, {'name': 'legalLabel'})
            chosen = recommend(source, target, 1.0, learned=learned)[0]
            self.assertEqual(chosen['selected'], 'legalLabel')
            self.assertTrue(chosen['alternatives'][0]['learned'])
            self.assertEqual(shared_paths({**source, 'legalLabel': 14}, target), {})
            database = (Path(folder) / 'mapper-learning.sqlite3').read_bytes()
            self.assertNotIn(b'private', database)

    def test_xslt2_worker_rejects_external_files(self):
        from app.mapper_xml import parse_xml, transform_xml

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'private.xml'
            path.write_text('<secret/>', encoding='utf-8')
            sheet = f'''<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="2.0">
                <xsl:template match="/"><out><xsl:copy-of select="doc('{path.as_uri()}')"/></out></xsl:template>
            </xsl:stylesheet>'''
            with self.assertRaisesRegex(ValueError, 'prohibited'):
                transform_xml(parse_xml('<input/>'), sheet)
            output = Path(directory) / 'secondary.xml'
            sheet = f'''<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="2.0">
                <xsl:template match="/"><xsl:result-document href="{output.as_uri()}"><out/></xsl:result-document><main/></xsl:template>
            </xsl:stylesheet>'''
            with self.assertRaisesRegex(ValueError, 'result-document|external'):
                transform_xml(parse_xml('<input/>'), sheet)
            self.assertFalse(output.exists())

    def test_conditional_routing_supports_functions_and_grouping(self):
        project = self.project()
        task = project['tasks'][0]
        task['activities'][-1]['config']['inputMappings'] = {'result.route': '"match"'}
        task['activities'].append(dict(id='Fallback', name='Fallback', type='end', config={'inputMappings': {'result.route': '"fallback"'}}))
        task['transitions'] = [dict(id='match', source='Start', target='End', type='success_condition',
                                    condition='(${input.n} > 3 and contains(${input.text}, "and >")) or false'),
                               dict(id='fallback', source='Start', target='Fallback', type='success_no_match')]
        for n, expected in ((5, 'match'), (1, 'fallback')):
            self.assert_exports(project, {'n': n, 'text': 'and >'}, {'route': expected})

    def test_inline_activity_schema_enforces_literal_types(self):
        project = self.project(input_mappings={'result.name': 'unquoted'})
        project['tasks'][0]['activities'][-1]['config']['interfaceSchemaText'] = {
            'type': 'object', 'properties': {'result': {'type': 'object', 'properties': {'name': {'type': 'string'}}}}}
        compiler = engine_python_files
        with self.subTest(compiler=compiler.__name__), self.assertRaisesRegex(ValueError, 'string literals require'):
            compiler(project, {'local': []})

    def test_schema_ids_win_over_filename_collisions_in_both_orders(self):
        from app.data_formats import DataFormats
        from app.models import Project
        from app.raw_python import _project_artifact_closure
        from app.subtask_testing import configured_start_schema
        valid = dict(id='contract.json', name='selected.json', content='{"type":"object","required":["name"]}')
        other = dict(id='decoy', name='contract.json', content='{"type":"object","required":["wrong"]}')
        for schemas in ([valid, other], [other, valid]):
            project = self.project([dict(target='name', source='"current"')])
            project['schemas'] = schemas
            activities = project['tasks'][0]['activities']
            activities[1]['config']['targetSchemaId'] = valid['id']
            model = Project.model_validate(project)
            start = model.tasks[0].activities[0]
            start.config['interfaceSchemaId'] = valid['id']
            self.assertEqual(configured_start_schema(model, model.tasks[0], start)[1], valid['name'])
            self.assertEqual(DataFormats.schema_content(valid['id'], {'project':model}), valid['content'])
            self.assertEqual([s['id'] for s in _project_artifact_closure(project)[1]], [valid['id']])
            self.assert_studio(project, {}, {'name':'current'})
            self.assert_exports(project, {}, {'name':'current'}, test_zip=True)

    def test_selected_schema_replaces_stale_cached_contract(self):
        project = self.project([dict(target='name', source='"current"')])
        project['schemas'] = [dict(id='contract', name='contract.json', content=json.dumps({'type': 'object', 'required': ['name'], 'additionalProperties': False, 'properties': {'name': {'type': 'string'}}}))]
        project['tasks'][0]['activities'][1]['config'].update(targetSchemaId='contract', targetSchema={'type': 'object', 'required': ['obsolete']}, targetSchemaText='{"type":"object","required":["obsolete"]}')
        self.assert_exports(project, {}, {'name': 'current'})

    def test_schema_literal_references_are_preserved_in_archives(self):
        project = self.project([dict(target='literal', constant='${input.missing}')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = {'type': 'object', 'properties': {'literal': {'enum': ['${input.missing}']}}}
        self.assert_studio(project, {}, {'literal': '${input.missing}'})
        self.assert_exports(project, {}, {'literal': '${input.missing}'}, test_zip=True)

    def test_json_parse_and_render_match_studio_shapes_and_policies(self):
        project = self.project()
        task = project['tasks'][0]
        task['activities'].insert(1, dict(id='Parse',name='Parse',type='json',config={'operation':'parse','jsonString':'{"name":"old","name":"new","count":2}', 'duplicateKeyPolicy':'First wins'}))
        task['transitions'] = [dict(id='a',source='Start',target='Parse'),dict(id='b',source='Parse',target='End')]
        self.assert_exports(project, {}, {'name':'old','count':2})
        task['activities'][1] = dict(id='Render',name='Render',type='json',config={'operation':'render','prettyPrint':False,'inputMappings':{'name':'"mapped"','count':'2'}})
        task['transitions'] = [dict(id='a',source='Start',target='Render'),dict(id='b',source='Render',target='End')]
        self.assert_exports(project, {'unmapped':'ignored'}, {'content':'{"name":"mapped","count":2}','jsonString':'{"name":"mapped","count":2}'})

    def test_contract_failure_is_enforced_by_standalone_archives(self):
        project = self.project([dict(target='rows', source='${input.rows}')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = {'type': 'object', 'properties': {'rows': {'type': 'array', 'minItems': 1, 'items': {'type': 'integer', 'minimum': 1}}}}
        compiler = engine_python_files
        files = compiler(project, {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            command = [sys.executable, '-m', 'application.main']
            run = run_archive(command, directory, {'rows':[]})
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('minItems', run.stderr)

    def test_project_custom_functions_in_mapper_and_all_activity_inputs(self):
        definitions = [dict(id='normalize', name='normalize', parameters=['value'], expression='upperCase(trim($value))'),
                       dict(id='label', name='label', parameters=['value'], expression='concat(custom:normalize($value), "!")')]
        rules = [dict(target='rows', operator='for-each', source='${input.rows}'),
                 dict(target='rows.name', source='custom:label(${input.rows.name})'),
                 dict(target='literal', operator='if', condition='${input.text} = "${input.missing}"', source='"kept"')]
        project = self.project(rules)
        project['custom_functions'] = definitions
        self.assert_exports(project, {'rows': [{'name': '  ada  '}], 'text': '${input.missing}'},
                            {'rows': [{'name': 'ADA!'}], 'literal': 'kept'})
        project = self.project(input_mappings={'result.name': 'custom:label(${input.name})'})
        project['custom_functions'] = definitions
        self.assert_exports(project, {'name': '  ada  '}, {'name': 'ADA!'})

    def test_loops_nested_children_independent_copies_and_blank_duplicate(self):
        rules = [dict(target='rows', operator='for-each', source='${input.rows}'),
                 dict(target='rows.name', source='${input.rows.name}', targetType='string'),
                 dict(target='rows.items', operator='for-each', source='${input.rows.items}'),
                 dict(target='rows.items.value', source='${input.rows.items.value}'),
                 dict(target='rows', operator='for-each', source='${input.other}', occurrenceId='copy'),
                 dict(target='rows.name', source='${input.other.name}', occurrenceId='copy'),
                 dict(target='rows', operator='for-each', source='', occurrenceId='empty')]
        payload = {'rows': [{'name': 'A', 'items': [{'value': 1}, {'value': 2}]}], 'other': [{'name': 'B'}]}
        self.assert_exports(self.project(rules), payload, {'rows': [payload['rows'][0], {'name': 'B'}]})

    def test_nested_for_each_uses_the_group_members_and_keeps_the_group_context(self):
        rules = [dict(target='groups', operator='for-each-group', source='${input.rows}', groupBy='region'),
                 dict(target='groups.region', source='${input.rows.region}'),
                 dict(target='groups.members', operator='for-each', source='current-group()'),
                 dict(target='groups.members.code', source='${input.rows.code}'),
                 dict(target='groups.members.groupSize', source='count(current-group())')]
        payload = {'rows': [{'region': 'West', 'code': 'PHX'}, {'region': 'East', 'code': 'JFK'}, {'region': 'West', 'code': 'LAX'}]}
        expected = {'groups': [
            {'region': 'West', 'members': [{'code': 'PHX', 'groupSize': 2}, {'code': 'LAX', 'groupSize': 2}]},
            {'region': 'East', 'members': [{'code': 'JFK', 'groupSize': 1}]},
        ]}
        project = self.project(rules)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_empty_and_configured_copies_preserve_direct_and_nested_mappings(self):
        rules = [dict(target='airports', source='${input.primary}'),
                 dict(target='airports', operator='for-each', source='', occurrenceId='empty', duplicateOf='primary'),
                 dict(target='airports', operator='for-each', source='${input.extra}', occurrenceId='extra', duplicateOf='primary'),
                 dict(target='airports.terminals', operator='for-each', source='${input.extra.terminals}', occurrenceId='terminals',
                      duplicateOf='extra', parentOccurrenceId='extra'),
                 dict(target='airports.code', source='${input.extra.code}', occurrenceId='extra')]
        payload = {'primary': {'code': 'PHX'}, 'extra': [{'code': 'LAX', 'terminals': ['A', 'B']}]}
        self.assert_exports(self.project(rules[:2]), payload, {'airports': payload['primary']})
        self.assert_exports(self.project(rules), payload, {'airports': [payload['primary'], *payload['extra']]})

    def test_new_functions_conditions_grouping_and_activity_references(self):
        rules = [dict(target=target, source=source) for target, source in [
            ('add', 'add(${input.n}, 2)'), ('subtract', 'subtract(${input.n}, 2)'),
            ('multiply', 'multiply(${input.n}, 2)'), ('divide', 'divide(${input.n}, 2)'),
            ('mod', 'mod(${input.n}, 3)'), ('floor', 'floor(1.9)'),
            ('eq', 'equal(${input.n}, 8)'), ('ne', 'notEqual(${input.n}, 3)'),
            ('gt', 'greaterThan(${input.n}, 3)'), ('lt', 'lessThan(3, ${input.n})'),
            ('ge', 'greaterOrEqual(${input.n}, 8)'), ('le', 'lessOrEqual(${input.n}, 8)'),
            ('group', 'group(${input.rows}, "name")'), ('top', 'top(${input.numbers}, 2)'),
            ('escaped', "'can\\'t'"), ('alias', '${Start.n}'), ('legacy', '${activities.Start.output.n}'), ('scientific', 'add(1e2, .5)')]]
        rules.extend([dict(target='conditional', operator='if', condition='greaterThan(${input.n}, 3)', source='"yes"'),
                      dict(target='choice', operator='choose', whens=[dict(condition='${input.n} > 3', source='add(${input.n}, 2)')], otherwise='"low"'),
                      dict(target='fallback', operator='when-otherwise', condition='false', source='"unused"', otherwise='add(${input.n}, 2)'),
                      dict(target='groups', operator='for-each-group', source='${input.rows}', groupBy='name'),
                      dict(target='groups.name', source='${input.rows.name}')])
        payload = {'n': 8, 'rows': [{'name': 'A'}, {'name': 'A'}, {'name': 'B'}], 'numbers': [2, 9, 4]}
        expected = {'add': 10, 'subtract': 6, 'multiply': 16, 'divide': 4, 'mod': 2, 'floor': 1,
                    'eq': True, 'ne': True, 'gt': True, 'lt': True, 'ge': True, 'le': True,
                    'group': [[{'name': 'A'}, {'name': 'A'}], [{'name': 'B'}]], 'top': [9, 4],
                    'escaped': "can't", 'alias': 8, 'legacy': 8, 'conditional': 'yes', 'choice': 10,
                    'fallback': 10, 'groups': [{'name': 'A'}, {'name': 'B'}], 'scientific': 100.5}
        self.assert_exports(self.project(rules), payload, expected)

    def test_all_activity_input_conditions_and_loop_children(self):
        entries = {'result.rows': {'$rule': 'for-each', 'source': '${input.rows}'},
                   'result.rows.name': '${input.rows.name}',
                   'result.rows.tag': {'$rule': 'if', 'condition': 'equal(${input.rows.name}, "A")', 'source': '"matched"'},
                   'result.rows.items': {'$rule': 'for-each', 'source': '${input.rows.items}'},
                   'result.rows.items.value': '${input.rows.items.value}',
                   'result.choice': {'$rule': 'choose', 'whens': [{'condition': '${input.n} > 3', 'source': 'add(${input.n}, 2)'}], 'otherwise': '"low"'},
                   'result.literal': "'test'"}
        payload = {'n': 8, 'rows': [{'name': 'A', 'items': [{'value': 1}]}, {'name': 'B', 'items': []}]}
        self.assert_exports(self.project(input_mappings=entries), payload,
                            {'rows': [{'name': 'A', 'tag': 'matched', 'items': [{'value': 1}]}, {'name': 'B', 'items': []}], 'choice': 10, 'literal': 'test'})

    def test_activity_and_task_returns_support_copy_and_generated_child_bindings(self):
        payload = {'records': [{'first_name': 'Ada', 'extra': 9}], 'single': {'first_name': 'Lin'}}
        entries = {
            'result.copied': {'$rule': 'copy-of', 'source': '${input.records}'},
            'result.single': {'$rule': 'copy-of', 'source': '${input.single}'},
            'result.mapped': {'$rule': 'for-each', 'source': '${input.records}', 'mapChildren': True},
            'result.mapped.firstName': {'$rule': 'direct', 'source': '${input.records.first_name}', 'autoGenerated': True},
            'result.noMatches': {'$rule': 'for-each', 'source': '${input.records}', 'mapChildren': True},
        }
        expected = {'copied': payload['records'], 'single': [payload['single']], 'mapped': [{'firstName': 'Ada'}], 'noMatches': [{}]}
        project = self.project(input_mappings=entries)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_activity_templates_in_nested_loops_and_literal_constants(self):
        project = self.project(input_mappings={
            'result.title':'${input.id}:${input.id}',
            'result.quoted':'"sku-${input.id}"',
            'result.enabled':{'$rule':'direct','constant':False},
            'result.count':{'$rule':'direct','constant':0},
            'result.orders':{'$rule':'for-each','source':'${input.orders}'},
            'result.orders.lines':{'$rule':'for-each','source':'${input.orders.lines}'},
            'result.orders.lines.key':'sku-${input.orders.id}-${input.orders.lines.id}',
            'result.orders.lines.name':'upper-case(${input.orders.lines.id})'})
        sample = {'id':'R','orders':[{'id':1,'lines':[{'id':'a'},{'id':'b'}]},{'id':2,'lines':[]}]}
        expected = {'title':'R:R','quoted':'sku-${input.id}','enabled':False,'count':0,
                    'orders':[{'lines':[{'key':'sku-1-a','name':'A'},{'key':'sku-1-b','name':'B'}]},{'lines':[]}]}
        self.assert_studio(project, sample, expected)
        self.assert_exports(project, sample, expected, test_zip=True)

    def test_plain_input_template_with_missing_optional_reference(self):
        project = self.project(input_mappings={'result.label':'ID-${input.id}-${input.extra}'})
        self.assert_studio(project, {'id':0}, {'label':'ID-0-'})
        self.assert_exports(project, {'id':0}, {'label':'ID-0-'}, test_zip=True)

    def test_missing_optional_input_does_not_depend_on_sibling_function(self):
        for sibling in ({}, {'result.upper':'upper-case("a")'}):
            project = self.project(input_mappings={
                'result.missing':'${input.absent}', 'result.nil':'${input.nil}',
                'result.zero':'${input.zero}', **sibling})
            expected = {'missing':None,'nil':None,'zero':0}  # missing is null, not '' stored as data
            if sibling: expected['upper'] = 'A'
            payload = {'nil':None,'zero':0}
            self.assert_studio(project, payload, expected)
            self.assert_exports(project, payload, expected, test_zip=True)

    def test_simple_indexed_fields_and_overlay_preserve_source(self):
        project = self.project(input_mappings={
            'result.first':'${input.rows[1].id}', 'result.missing':'${input.rows[9].id}',
            'result.profile':'${input.profile}', 'result.profile.id':'"changed"',
            'result.original':'${input.profile.id}'})
        payload = {'rows':[{'id':1},{'id':2}], 'profile':{'id':'original','region':'west'}}
        expected = {'first':1,'missing':None,'profile':{'id':'changed','region':'west'},'original':'original'}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_inactive_branches_and_explicit_null(self):
        project = self.project(input_mappings={
            'result.inactive':{'$rule':'for-each','enabled':False,'source':'${input.rows}'},
            'result.inactive.bad':'divide(1,0)',
            'result.draft':{'$rule':'direct','pending':True,'source':'divide(1,0)'},
            'result.absent':{'$rule':'choose','whens':[{'condition':'false','source':'"bad"'}]},
            'result.nullable':{'$rule':'choose','whens':[{'condition':'false','source':'"bad"'}],'otherwise':None},
            'result.keep':'false'})
        payload, expected = {'rows':[1,2]}, {'keep':False,'nullable':None}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_empty_projection_does_not_forward_request(self):
        payload = {'private':'do not pass through'}
        for mappings, expected in [({},payload), ({'result.hidden':{'$rule':'if','condition':'false','source':'${input.private}'}},{})]:
            project = self.project(input_mappings=mappings)
            self.assert_studio(project, payload, expected)
            self.assert_exports(project, payload, expected, test_zip=True)

    def test_empty_duplicate_projection_at_call_boundary(self):
        project = self.project()
        task = project['tasks'][0]
        child = self.project()['tasks'][0]
        child.update(id='child', name='Child', kind='subtask')
        project['tasks'].append(child)
        occurrence = dict(target='payload.rows',operator='for-each',occurrenceId='extra',duplicateOf='primary')
        task['activities'].insert(1, dict(id='Call',name='Call',type='call_task',config={
            'taskId':'child','inputMappings':{'$occurrences':[occurrence]}}))
        task['transitions'] = [dict(id='call',source='Start',target='Call'),dict(id='return',source='Call',target='End')]
        payload = {'rows':[],'private':'original'}
        for source, expected in [('', payload), ('${input.rows}', {})]:
            occurrence['source'] = source
            self.assert_studio(project, payload, expected)
            self.assert_exports(project, payload, expected, test_zip=True)

    def test_call_subtask_input_uses_structural_mappings(self):
        project = self.project()
        task = project['tasks'][0]
        child = self.project()['tasks'][0]
        child.update(id='child', name='Child', kind='subtask')
        project['tasks'].append(child)
        task['activities'].insert(1, dict(id='Call',name='Call',type='call_task',config={
            'taskId': 'child', 'inputMappings': {'rows': {'$rule': 'for-each', 'source': '${input.rows}', 'mapChildren': True},
                'rows.value': {'$rule': 'direct', 'source': '${input.rows.name}'},
                'rows.index': 'position()', 'rows.source': './name', 'rows.batch': '../batch'}}))
        task['transitions'] = [dict(id='call',source='Start',target='Call'), dict(id='return',source='Call',target='End')]
        payload = {'batch': 'orders', 'rows': [{'name': 'Ada', 'extra': 1}, {'name': 'Jo'}]}
        expected = {'rows': [{'value': row['name'], 'index': index, 'source': row['name'], 'batch': 'orders'}
                             for index, row in enumerate(payload['rows'], 1)]}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_auto_mapped_nested_subtask_and_end_omit_missing_fields(self):
        project = self.project()
        task = project['tasks'][0]
        child = self.project()['tasks'][0]
        child.update(id='child', name='Child', kind='subtask')
        project['tasks'].append(child)

        def binding(path, loop=False):
            rule = {'$rule': 'for-each' if loop else 'direct', 'source': '${' + path + '}', 'autoGenerated': True}
            rule.update({'mapChildren': True, 'select': rule['source']} if loop else {'omitMissing': True})
            return rule

        def bindings(target, source):
            return {
                target + '.groups': binding(source + '.groups', loop=True),
                target + '.groups.items': binding(source + '.groups.items', loop=True),
                **{target + '.groups.items.' + field: binding(source + '.groups.items.' + field)
                   for field in ('id', 'label', 'tags')},
            }

        task['activities'].insert(1, dict(id='Call', name='Call', type='call_task', config={
            'taskId': 'child', 'inputMappings': {**bindings('Delivery', 'Start.Bundle'), 'Delivery.memo': '"manual"'},
        }))
        task['activities'][-1]['config']['inputMappings'] = {
            **bindings('Response', 'Call.Delivery'), 'Response.memo': binding('Call.Delivery.memo'),
        }
        task['transitions'] = [dict(id='call', source='Start', target='Call'), dict(id='return', source='Call', target='End')]
        groups = [
            {'items': [{'id': 1, 'tags': ['red']}, {'id': 2, 'label': '', 'tags': []}]},
            {'items': [{'id': 3, 'label': None, 'tags': ['green', 'blue']}]},
        ]
        payload = {'Bundle': {'groups': groups, 'memo': 'source'}}
        expected = {'Response': {'groups': groups, 'memo': 'manual'}}
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_namespaced_nested_choice_mappings_preserve_repeat_shape_across_boundaries(self):
        from app.data_formats import DataFormats, json_from_xml, render_xsd_value, xsd_shape
        from app.mapper import validate_output
        from app.xml_names import xml_mapping_key

        ns = 'http://www.w3.org/2001/XMLSchema'
        a, b = 'https://example.test/v1.a', 'https://example.test/v1.b'
        schema = f'''<xs:schema xmlns:xs="{ns}" xmlns:a="{a}" xmlns:b="{b}">
          <xs:import namespace="{a}" schemaLocation="a.xsd"/><xs:import namespace="{b}" schemaLocation="b.xsd"/>
          <xs:element name="Batch"><xs:complexType><xs:sequence>
            <xs:element name="record" maxOccurs="unbounded"><xs:complexType><xs:sequence>
              <xs:choice>
                <xs:sequence><xs:element name="email" type="xs:string"/><xs:element name="zip" type="xs:int"/></xs:sequence>
                <xs:choice><xs:element ref="a:code"/><xs:element ref="b:code"/></xs:choice>
              </xs:choice>
              <xs:choice minOccurs="0" maxOccurs="unbounded"><xs:choice>
                <xs:element name="note"><xs:complexType><xs:sequence><xs:element name="text" type="xs:string"/></xs:sequence></xs:complexType></xs:element>
                <xs:element name="tag" type="xs:string"/>
              </xs:choice></xs:choice>
            </xs:sequence></xs:complexType></xs:element>
          </xs:sequence></xs:complexType></xs:element>
        </xs:schema>'''
        def declaration(uri, kind):
            return f'<xs:schema xmlns:xs="{ns}" targetNamespace="{uri}"><xs:element name="code" type="xs:{kind}"/></xs:schema>'

        assets = (('contracts/a.xsd', declaration(a, 'int')), ('contracts/b.xsd', declaration(b, 'string')))
        bundle = ('contracts/Batch.xsd', assets)
        shape = xsd_shape(schema, bundle=bundle)
        a_key, b_key = (xml_mapping_key('code', uri) for uri in (a, b))
        xml = f'''<Batch xmlns:p="{a}" xmlns:q="{b}"><record><p:code>3</p:code><tag>first</tag><note><text>A</text></note><tag>last</tag></record>
          <record><q:code>three</q:code><tag>T</tag></record><record><email>a@test</email><zip>33</zip></record></Batch>'''
        validated = DataFormats.validate_xml_document(xml, schema, bundle)
        expected = {'Batch': {'record': [{a_key: 3, 'note': [{'text': 'A'}], 'tag': ['first', 'last'],
                                          '#xmlOrder': [a_key, 'tag', 'note', 'tag']}, {b_key: 'three', 'tag': ['T']},
                                        {'email': 'a@test', 'zip': 33}]}}
        parsed = {'Batch': json_from_xml(validated, shape, tree_input=True)}
        self.assertEqual(parsed, expected)
        options = {'xmlTargetSchemaPath': bundle[0], 'xmlSchemaDocuments': dict(assets)}
        self.assertEqual(validate_output(parsed, schema, xsd_options=options), [])
        wrong = {'Batch': {'record': [{a_key: 3, b_key: 'invalid pair'}]}}
        self.assertTrue(validate_output(wrong, schema, xsd_options=options))
        rendered = render_xsd_value(shape, parsed['Batch'])
        rendered_document = DataFormats.validate_xml_document(rendered, schema, bundle)
        self.assertEqual(json_from_xml(rendered_document, shape, tree_input=True), expected['Batch'])
        self.assertEqual([node.tag for node in rendered_document[0]], [f'{{{a}}}code', 'tag', 'note', 'tag'])

        def mappings(source):
            out = {}
            for field in ('record', 'record.note', 'record.note.text', 'record.tag', 'record.email', 'record.zip',
                          'record.' + a_key, 'record.' + b_key):
                expression = '${' + source + '.Batch.' + field + '}'
                loop = field in ('record', 'record.note')
                out['Batch.'+field] = {'$rule': 'for-each' if loop else 'direct', 'source': expression,
                                      'omitMissing': True, **({'select': expression, 'mapChildren': True} if loop else {})}
            aliases = {key: key for key in ('note', 'tag', 'email', 'zip', a_key, b_key)}
            out['Batch.record.#xmlOrder'] = {'$rule': 'direct', 'omitMissing': True,
                'source': '${' + source + '.Batch.record.#xmlOrder}', 'xmlOrderAliases': aliases}
            return out

        project = self.project(input_mappings=mappings('Call'))
        task = project['tasks'][0]
        child = self.project()['tasks'][0]
        child.update(id='child', name='Child', kind='subtask')
        project['tasks'].append(child)
        task['activities'].insert(1, dict(id='Call',name='Call',type='call_task',config={'taskId':'child','inputMappings':mappings('Start')}))
        task['transitions'] = [dict(id='call',source='Start',target='Call'), dict(id='return',source='Call',target='End')]
        self.assert_studio(project, parsed, expected)
        self.assert_exports(project, parsed, expected, test_zip=True)

    def test_visual_validation_packages_inline_repeating_choice_support(self):
        schema = """<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="Batch"><xs:complexType><xs:choice maxOccurs="unbounded">
            <xs:sequence><xs:element name="item" type="xs:string"/><xs:element name="qty" type="xs:int"/></xs:sequence>
            <xs:element name="skip" type="xs:string"/>
          </xs:choice></xs:complexType></xs:element>
        </xs:schema>"""
        payload = {'Batch': {'item': ['A', 'C'], 'qty': [1, 3], 'skip': ['B'],
                             '#xmlOrder': ['item', 'qty', 'skip', 'item', 'qty']}}
        project = self.project([{'target': 'Batch', 'source': '${input.Batch}'}])
        project['tasks'][0]['activities'][1]['config']['targetSchemaText'] = schema
        self.assert_studio(project, payload, payload)
        self.assert_exports(project, payload, payload, test_zip=True)

    def test_repeating_input_focus_expressions_match_run_debug_and_archives(self):
        data = {'batch': 'batch-7', 'rows': [{'kind': 'A', 'value': 2}, {'kind': 'B', 'value': 4}, {'kind': 'A', 'value': 3}]}
        bindings = {
            'groups': {'$rule': 'for-each-group', 'source': '${input.rows}', 'groupBy': 'current()/kind'},
            'groups.kind': 'current-grouping-key()',
            'groups.batch': '../batch',
            'groups.index': 'position()',
            'groups.values': 'current-group()/value',
            'groups.total': 'sum(current-group()/value)',
            'groups.items': {'$rule': 'for-each', 'source': 'current-group()'},
            'groups.items.value': './value',
            'groups.items.same': '.',
            'groups.items.first': 'current-group()[1]/value',
            'groups.items.outer': 'current()/../kind',
            'groups.items.index': 'position()',
            'groups.items.second': {'$rule': 'if', 'condition': 'position() = 2', 'source': 'current()/value'},
        }
        expected = {'groups': [
            {'kind': 'A', 'index': 1, 'batch': 'batch-7', 'values': [2, 3], 'total': 5, 'items': [
                {'value': 2, 'same': data['rows'][0], 'first': 2, 'outer': 'A', 'index': 1},
                {'value': 3, 'same': data['rows'][2], 'first': 2, 'outer': 'A', 'index': 2, 'second': 3},
            ]},
            {'kind': 'B', 'index': 2, 'batch': 'batch-7', 'values': [4], 'total': 4, 'items': [
                {'value': 4, 'same': data['rows'][1], 'first': 4, 'outer': 'B', 'index': 1},
            ]},
        ]}
        ordinary = self.project(input_mappings=bindings)
        self.assert_studio(ordinary, data, expected)
        self.assert_exports(ordinary, data, expected, test_zip=True)

        visual_rules = [{'target': path, **({'operator': binding['$rule'], **binding}
                         if isinstance(binding, dict) else {'source': binding})} for path, binding in bindings.items()]
        visual = self.project(visual_rules)
        self.assert_studio(visual, data, expected)
        self.assert_exports(visual, data, expected, test_zip=True)

    def test_omitted_boundary_fields_do_not_return_unmapped_source(self):
        binding = {'$rule': 'direct', 'source': '${Start.optional}', 'omitMissing': True}
        project = self.project(input_mappings={'result.optional': binding})
        payload = {'private': 'keep internal'}
        self.assert_studio(project, payload, {})
        self.assert_exports(project, payload, {}, test_zip=True)

    def test_activity_input_repeat_focus_in_render_json_and_http_send_response(self):
        rows = [{'value': 4}, {'value': 7}]
        data = {'batches': [{'label': 'batch-a', 'rows': rows}, {'label': 'skip', 'rows': []}]}
        source = '${input.batches[1].rows}'
        # Compare parsed output because JSON rendering can choose different whitespace across builds.
        project = self.project()
        task = project['tasks'][0]
        task['activities'].pop()  # The HTTP response terminates the flow.
        task['activities'].insert(1, dict(id='RenderJSON', name='RenderJSON', type='json', config={
            'operation': 'render',
            'inputMappings': {
                'payload.groups': {'$rule': 'for-each-group', 'source': source, 'groupBy': 'position()'},
                'payload.numbered': {'$rule': 'for-each', 'source': source},
                'payload.numbered.value': 'current()/value',
                'payload.numbered.label': '../label',
                'payload.numbered.index': 'position()',
            },
        }))
        headers = 'DynamicHTTPHeaders.Headers'
        task['activities'].insert(2, dict(id='Reply', name='Reply', type='http_response', config={
            'inputMappings': {
                headers: {'$rule': 'for-each', 'source': source},
                headers + '.headerName': 'concat("X-Row-", position())',
                headers + '.headerValue': './value',
                'body': 'jsonParse(${RenderJSON.jsonString})',
            },
        }))
        task['transitions'] = [dict(id='t0', source='Start', target='RenderJSON'),
                               dict(id='t1', source='RenderJSON', target='Reply')]
        expected = {'groups': [{'key': str(index), 'items': [row]} for index, row in enumerate(rows, 1)],
                    'numbered': [{**row, 'label': 'batch-a', 'index': index} for index, row in enumerate(rows, 1)]}
        response = {'statusCode': 200, 'body': {'payload': expected}, 'headers': {'x-row-1': '4', 'x-row-2': '7'}}
        self.assert_studio(project, data, {'__httpResponse': True, **response})
        (compiler, marker) = (engine_python_files, '__httpResponse')
        with self.subTest(archive=compiler.__name__):
            self.assertEqual(self.exported_result(compiler, project, data, test_zip=True), {marker: True, **response})

    def test_repeat_item_values_support_scalar_nested_and_grouped_loops(self):
        from app.mapper import validate_mapping_rules

        field_types = {'formatOptions.fields': 'string'}
        self.assertEqual(validate_mapping_rules({'formatOptions.fields': '__mina_constant__:"kind,items"'},
                                                input_types=field_types), [])
        self.assertTrue(validate_mapping_rules({'formatOptions.fields': '__mina_constant__:123'},
                                               input_types=field_types))
        data = {'rows': [{'kind': 'A', 'amount': 4}, {'kind': 'B', 'amount': 7}, {'kind': 'A', 'amount': 9}]}
        bindings = {
            'groups': {'$rule': 'for-each-group', 'source': '${input.rows}', 'groupBy': './kind'},
            'groups.items': {'$rule': 'for-each', 'source': 'current-group()',
                             'itemExpression': 'concat(../kind, ":", position(), ":", current()/amount)'},
            'totals': {'$rule': 'for-each-group', 'source': '${input.rows}', 'groupBy': './kind',
                       'itemExpression': 'sum(current-group()/amount)'},
        }
        expected = {'groups': [{'items': ['A:1:4', 'A:2:9']}, {'items': ['B:1:7']}], 'totals': [13, 7]}
        for project in (self.project(input_mappings=bindings),
                        self.project([{'target': path, 'operator': rule['$rule'], **rule}
                                      for path, rule in bindings.items()])):
            self.assert_studio(project, data, expected)
            self.assert_exports(project, data, expected, test_zip=True)

    def test_indexed_loop_references_use_the_current_item_in_fields_and_conditions(self):
        rows = [{'kind': 'A', 'value': 4}, {'kind': 'B', 'value': 6}, {'kind': 'A', 'value': 9}]
        payload = {'batches': [{'rows': rows, 'name': 'selected'}, {'rows': [], 'name': 'other'}]}
        source = 'input.batches[1].rows'
        bindings = {
            'groups': {'$rule': 'for-each-group', 'source': '${' + source + '}', 'groupBy': './kind'},
            'groups.items': {'$rule': 'for-each', 'source': 'current-group()'},
            'groups.items.value': '${' + source + '.value}',
            'groups.items.batch': '${input.batches[1].name}',
            'groups.items.text': 'concat("value-", ${' + source + '.value})',
            'groups.items.mark': {'$rule': 'if', 'condition': '${' + source + '.value} = 9', 'source': 'true'},
        }
        expected = {'groups': [{'items': [
            {'value': 4, 'batch': 'selected', 'text': 'value-4'},
            {'value': 9, 'batch': 'selected', 'text': 'value-9', 'mark': True},
        ]}, {'items': [{'value': 6, 'batch': 'selected', 'text': 'value-6'}]}]}
        project = self.project(input_mappings=bindings)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected, test_zip=True)

    def test_conflicting_item_value_and_child_mapping_reports_the_loop(self):
        from app.mapper import execute, validate_mapping_rules
        from app.runtime import WorkflowRuntime

        loop = {'$rule': 'for-each', 'source': '${input.rows}', 'itemExpression': './name'}
        bindings = {'rows': loop, 'rows.name': './name'}
        context = {'input': {'rows': [{'name': 'one'}]}}
        message = 'rows: clear Item value or remove the child mappings'
        self.assertIn(message, validate_mapping_rules(bindings))
        with self.assertRaisesRegex(ValueError, message):
            WorkflowRuntime().map_input_values(bindings, context)
        with self.assertRaisesRegex(ValueError, message):
            execute(context, [{'target': 'rows', 'operator': 'for-each', **loop},
                              {'target': 'rows.name', 'source': './name'}], {'validateOutput': False})

    def test_shared_input_duplicates_keep_separate_nested_bindings_and_ignore_blanks(self):
        payload = {'original': [{'name':'Ada','items':[{'value':'A'}]}],
                   'replacement': [{'name':'Lin','items':[{'value':'B'}]}], 'tail':[{'name':'Jo'}]}
        entries = {
            'result.rows': {'$rule':'for-each','source':'${input.original}','mapChildren':True},
            'result.rows.name': '${input.original.name}',
            'result.rows.items': {'$rule':'copy-of','source':'${input.original.items}'},
            '$occurrences': [
                dict(target='result.rows',operator='for-each',occurrenceId='blank',duplicateOf='primary',source=''),
                dict(target='result.rows',operator='for-each',occurrenceId='second',duplicateOf='primary',source='${input.replacement}',mapChildren=True),
                dict(target='result.rows.name',operator='direct',occurrenceId='second',source='${input.replacement.name}'),
                dict(target='result.rows.items',operator='copy-of',occurrenceId='inner',parentOccurrenceId='second',duplicateOf='second',source='${input.replacement.items}'),
                dict(target='result.rows',operator='copy-of',occurrenceId='tail',duplicateOf='primary',source='${input.tail}'),
                dict(target='result.extra',operator='copy-of',occurrenceId='extra',duplicateOf='primary',source='${input.tail}'),
            ]}
        expected = {'rows': payload['original'] + payload['replacement'] + payload['tail'], 'extra':payload['tail']}
        project = self.project(input_mappings=entries)
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_blank_input_duplicate_does_not_change_engine_templates(self):
        entries = {'result.text':'prefix-${input.value}', '$occurrences':[
            dict(target='result.rows',operator='for-each',occurrenceId='blank',duplicateOf='primary',source='')]}
        self.assertEqual(self.exported_result(engine_python_files, self.project(input_mappings=entries), {'value':'one'}),
                         {'text':'prefix-one'})
        entries['$occurrences'][0].update(source='${input.rows}',operator='copy-of')
        self.assertEqual(self.exported_result(engine_python_files, self.project(input_mappings=entries), {'value':'one','rows':['two']}),
                         {'text':'prefix-one','rows':['two']})

    def test_plain_input_quotes_are_editor_syntax_not_output_characters(self):
        self.assert_exports(self.project(input_mappings={'result.text': "'test'"}), {}, {'text': 'test'})
        self.assert_exports(self.project([dict(target='literal',constant='${input.missing}',targetType='string')]), {}, {'literal': '${input.missing}'})

    def test_input_leaf_loops_grouping_and_current_element_alias(self):
        entries = {'result.values': {'$rule': 'for-each', 'source': '${input.numbers}'},
                   'result.groups': {'$rule': 'for-each-group', 'source': '${input.rows}', 'groupBy': 'name'},
                   'result.records': {'$rule': 'for-each', 'source': '${input.rows}'},
                   'result.records.name': '${vars.current.name}'}
        payload = {'numbers': [1, 2], 'rows': [{'name': 'A'}, {'name': 'A'}, {'name': 'B'}]}
        self.assert_exports(self.project(input_mappings=entries), payload,
                            {'values': [1, 2], 'groups': [{'key': 'A', 'items': payload['rows'][:2]}, {'key': 'B', 'items': payload['rows'][2:]}], 'records': payload['rows']})

    def test_invalid_mappings_are_rejected_by_archive_download_api(self):
        from fastapi.testclient import TestClient
        from app.main import app
        import uuid
        project = self.project([dict(target='name', targetType='string', source='unquoted')])
        project['id'] = 'archive-validation-' + uuid.uuid4().hex
        project.update(properties={'local': []}, active_environment='local', schemas=[])
        client = TestClient(app)
        created = client.post('/api/projects', json=project)
        self.assertEqual(created.status_code, 200, created.text)
        try:
            for archive in ('python-direct', 'python-engine', 'python'):
                with self.subTest(archive=archive):
                    response = client.get(f'/api/projects/{project["id"]}/package?target=on-prem&environments=local&starters=main&archive={archive}')
                    self.assertEqual(response.status_code, 400, response.text)
                    self.assertIn('string literals require', response.json()['detail'])
        finally:
            client.delete(f'/api/projects/{project["id"]}')

    def test_invalid_typed_literals_and_conditions_are_rejected_by_both_compilers(self):
        invalid = [dict(target='name', targetType='string', source='unquoted'),
                   dict(target='name', targetType='string', source='123'),
                   dict(target='amount', targetType='number', source='"123"'),
                   dict(target='count', targetType='integer', constant='123'),
                   dict(target='name', targetType='string', source='"unfinished'),
                   dict(target='name', source='unknownFunction(${input.value})'),
                   dict(target='name', source='upperCase(${input.value}'),
                   dict(target='name', operator='if', condition='', source='"value"'),
                   dict(target='name', operator='choose', whens=[], otherwise='"value"'),
                   dict(target='name', targetType='string', operator='choose', whens=[dict(condition='true', source='unquoted')])]
        compiler = engine_python_files
        for rule in invalid:
            with self.subTest(archive=compiler.__name__, rule=rule):
                with self.assertRaisesRegex(ValueError, 'Invalid input mappings'):
                    compiler(self.project([rule]), {'local': []})

    def test_schema_types_override_stale_rule_types_in_export_validation(self):
        project = self.project([dict(target='name', source='123', targetType='number')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = {'type': 'object', 'properties': {'name': {'type': 'string'}}}
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__):
            with self.assertRaisesRegex(ValueError, 'string literals require'):
                compiler(project, {'local': []})

    def test_generic_input_type_metadata_is_enforced_at_export(self):
        project = self.project(input_mappings={'result.text': 'unquoted'})
        project['tasks'][0]['activities'][-1]['config']['inputMappingTypes'] = {'result.text': 'string'}
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__):
            with self.assertRaisesRegex(ValueError, 'string literals require'):
                compiler(project, {'local': []})

    def test_named_xsd_types_are_used_for_literal_validation(self):
        xsd = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="Root" type="RootType"/>
          <xs:complexType name="RootType"><xs:sequence><xs:element name="name" type="xs:string"/></xs:sequence></xs:complexType>
        </xs:schema>'''
        project = self.project([dict(target='Root.name', source='123')])
        project['tasks'][0]['activities'][1]['config']['targetSchemaText'] = xsd
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__):
            with self.assertRaisesRegex(ValueError, 'Root.name: string literals require'):
                compiler(project, {'local': []})

    def test_named_xsd_repeating_fields_and_absent_optional_structures_execute(self):
        xsd = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="Root" type="RootType"/>
          <xs:complexType name="RootType"><xs:sequence>
            <xs:element name="rows" type="RowType" minOccurs="0" maxOccurs="unbounded"/>
            <xs:element name="optional" type="RowType" minOccurs="0"/>
          </xs:sequence></xs:complexType>
          <xs:complexType name="RowType"><xs:sequence>
            <xs:element name="name" type="xs:string"/>
            <xs:element name="amount" type="xs:decimal" minOccurs="0"/>
          </xs:sequence></xs:complexType>
        </xs:schema>'''
        rules = [dict(target='Root.rows', operator='for-each', source='${input.rows}'),
                 dict(target='Root.rows.name', source='${input.rows.name}'),
                 dict(target='Root.rows.amount', source='${input.rows.amount}')]
        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config']['targetSchemaText'] = xsd
        payload = {'rows': [{'name': 'A', 'amount': 12.5}, {'name': 'B'}]}
        self.assert_exports(project, payload, {'Root': payload})
        from app.mapper import validate_output
        self.assertEqual(validate_output({'Root': {'rows': []}}, xsd), [])
        self.assertTrue(validate_output({'Root': {'rows': [{'name': 123}]}}, xsd))
        self.assertTrue(validate_output({'Root': {'rows': [{}]}}, xsd))

    def test_selected_xsd_accepts_direct_mapping_of_one_repeating_element(self):
        from app.mapper import validate_output

        xsd = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="airports"><xs:complexType><xs:sequence>
            <xs:element name="airportlist" minOccurs="1" maxOccurs="2">
              <xs:complexType><xs:sequence><xs:element name="code" type="xs:string"/></xs:sequence></xs:complexType>
            </xs:element>
          </xs:sequence></xs:complexType></xs:element>
        </xs:schema>'''
        project = self.project([dict(target='airports.airportlist', source='${input.airportlist}')])
        project['schemas'] = [dict(id='contract', name='airports.xsd', content=xsd)]
        project['tasks'][0]['activities'][1]['config']['targetSchemaId'] = 'contract'
        airport = {'code': 'PHX'}
        payload = {'airportlist': airport}
        expected = {'airports': payload}

        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)
        self.assertEqual(validate_output({'airports': {'airportlist': [airport, airport]}}, xsd), [])
        for invalid in ([], [airport] * 3, {'code': 123}):
            with self.subTest(value=invalid):
                self.assertTrue(validate_output({'airports': {'airportlist': invalid}}, xsd))

    def test_local_json_refs_enforce_export_literal_types(self):
        project = self.project([dict(target='person.name', source='123')])
        schema = {'type':'object','properties':{'person':{'$ref':'#/$defs/person'}},'$defs':{'person':{'type':'object','properties':{'name':{'type':['string','null']}}}}}
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = schema
        compiler = engine_python_files
        with self.subTest(archive=compiler.__name__), self.assertRaisesRegex(ValueError, 'string literals require'):
            compiler(project, {'local': []})
        project['tasks'][0]['activities'][1]['config']['mappings'][0]['source'] = '"Ada"'
        self.assert_exports(project, {}, {'person': {'name': 'Ada'}})

    def test_numeric_schema_validation_uses_exact_multiples_and_legacy_bounds(self):
        from app.mapper import validate_output

        big = 10 ** 35
        schema = {'type': 'object', 'properties': {'number': {'type': 'integer', 'multipleOf': 0.25,
            'minimum': 10, 'exclusiveMinimum': True, 'maximum': big, 'exclusiveMaximum': False}}}
        project = self.project([dict(target='number', source='${input.number}')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = schema
        self.assert_studio(project, {'number': big}, {'number': big})
        self.assert_exports(project, {'number': big}, {'number': big})
        self.assertEqual(validate_output({'number': 10}, schema), ['number: violates exclusiveMinimum'])
        self.assertEqual(validate_output(23, {'minimum': 20, 'exclusiveMinimum': 23}), ['result: violates exclusiveMinimum'])
        self.assertEqual(validate_output(0.3, {'multipleOf': 0.1}), [])
        self.assertEqual(validate_output(0.31, {'multipleOf': 0.1}), ['result: violates multipleOf'])
        self.assertEqual(validate_output(1, {'multipleOf': True}), ['result: multipleOf must be a positive number'])
        xsd = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="number">' \
              '<xs:simpleType><xs:restriction base="xs:decimal"><xs:totalDigits value="30"/>' \
              '<xs:fractionDigits value="0"/></xs:restriction></xs:simpleType></xs:element></xs:schema>'
        self.assertEqual(validate_output({'number': 10**30 - 1}, xsd), [])
        self.assertEqual(validate_output({'number': 10**30}, xsd), ['number: violates totalDigits'])

    def test_xsd_choice_validates_alternatives_and_repeated_occurrences(self):
        from app.mapper import validate_output

        template = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="contact"><xs:complexType><xs:choice {occurs}>
            <xs:element name="email" type="xs:string"/>
            <xs:choice>
              <xs:element name="extension" type="xs:int"/>
              <xs:element name="mobile" type="xs:string"/>
            </xs:choice>
          </xs:choice></xs:complexType></xs:element>
        </xs:schema>'''
        single = template.format(occurs='')
        self.assertEqual(validate_output({'contact': {'email': 'team@example.test', 'extension': 14}}, single),
                         ['contact: choice occurrence count is outside 1..1'])
        self.assertEqual(validate_output({'contact': {'email': []}}, single),
                         ['contact: choice occurrence count is outside 1..1'])
        self.assertEqual(validate_output({'contact': {}}, template.format(occurs='minOccurs="0"')), [])

        repeated = template.format(occurs='minOccurs="2" maxOccurs="3"')
        self.assertEqual(validate_output({'contact': {'email': ['a', 'b', 'c', 'd']}}, repeated),
                         ['contact: choice occurrence count is outside 2..3'])
        self.assertEqual(validate_output({'contact': {'email': 'a', 'extension': ['wrong']}}, repeated),
                         ['contact.extension[1]: expected int'])
        project = self.project([dict(target='contact', source='${input.contact}')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = repeated
        payload = {'contact': {'email': ['a', 'b'], 'extension': 14}}
        self.assert_studio(project, payload, payload)
        self.assert_exports(project, payload, payload)

    def test_xsd_nested_choices_and_sequences_match_only_the_selected_branch(self):
        from app.main import mapper_test
        from app.mapper import validate_output
        from xml.etree import ElementTree

        schema = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:group name="Address"><xs:sequence>
            <xs:element name="street" type="xs:string"/>
            <xs:choice>
              <xs:element name="postal" type="xs:string"/>
              <xs:element name="locker" type="xs:int"/>
            </xs:choice>
            <xs:sequence minOccurs="0">
              <xs:element name="unit" type="xs:string"/>
              <xs:element name="floor" type="xs:int"/>
            </xs:sequence>
          </xs:sequence></xs:group>
          <xs:element name="delivery"><xs:complexType><xs:choice>
            <xs:group ref="Address"/>
            <xs:element name="email" type="xs:string"/>
          </xs:choice></xs:complexType></xs:element>
        </xs:schema>'''
        valid = {'delivery': {'locker': 12, 'street': 'Main'}}
        self.assertEqual(validate_output(valid, schema), [])
        self.assertEqual(validate_output({'delivery': {'email': 'test@example.test'}}, schema), [])
        self.assertEqual(validate_output({'delivery': {'locker': '12'}}, schema),
                         ['delivery.street: required field is not mapped', 'delivery.locker: expected int'])
        self.assertEqual(validate_output({'delivery': {'street': 'Main', 'locker': 12, 'postal': '12345'}}, schema),
                         ['delivery: choice occurrence count is outside 1..1'])
        self.assertEqual(validate_output({'delivery': {'street': 'Main', 'locker': 12, 'unit': '2B'}}, schema),
                         ['delivery.floor: required field is not mapped'])
        self.assertIn('single XSD choice alternative', validate_output({'delivery': {'email': 'x', 'street': 'Main'}}, schema)[0])

        rules = [dict(target='delivery', source='${input.delivery}')]
        preview = mapper_test({'input': valid, 'targetSchemaText': schema, 'mappings': rules})
        self.assertTrue(preview['valid'], preview)
        self.assertEqual([child.tag for child in ElementTree.fromstring(preview['outputText'])], ['street', 'locker'])
        invalid = mapper_test({'input': {'delivery': {'locker': 12}}, 'targetSchemaText': schema, 'mappings': rules})
        self.assertEqual(invalid['validationErrors'], ['delivery.street: required field is not mapped'])

        project = self.project(rules)
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = schema
        self.assert_studio(project, valid, valid)
        self.assert_exports(project, valid, valid)

    def test_percent_encoded_schema_references_are_consistent_in_all_mapper_paths(self):
        from app.mapper import flatten_schema, validate_output
        from app.mapper_assistant import fields

        schema = {'type': 'object', 'properties': {'code': {'$ref': '#/$defs/r%C3%A9sum%C3%A9~1item/anyOf/0'}},
                  '$defs': {'résumé/item': {'anyOf': [{'type': 'integer'}]}}}
        self.assertEqual(flatten_schema(schema)[0]['type'], 'integer')
        self.assertEqual(fields(schema)[0]['type'], 'integer')
        self.assertEqual(validate_output({'code': '7'}, schema), ['code: expected integer'])
        for malformed in ('#/$defs/r%C3%A9sum%C3%A9~1item/anyOf/-1', '#/$defs/r%C3%A9sum%C3%A9~1item/anyOf/00', '#/%GG'):
            self.assertIn('unresolved schema reference', validate_output(7, {'$ref': malformed, '$defs': schema['$defs']})[0])
        project = self.project([dict(target='code', source='${input.code}')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = schema
        self.assert_studio(project, {'code': 7}, {'code': 7})
        self.assert_exports(project, {'code': 7}, {'code': 7})

    def test_sap_parser_rebuilds_level_only_hierarchy_in_all_runtimes(self):
        from app.sap import SapAdapter

        project = self.project([])
        cfg = {'operation': 'idoc_parser', 'resourceId': 'sap', 'mode': 'mock', 'idocType': 'ORDERS05'}
        project['resources'] = [dict(id='sap', name='Local fixture', type='sap', config={'mode': 'mock'})]
        project['tasks'][0]['activities'][1].update(type='sap', config=cfg)
        payload = {'data': [{'SEGNAM': 'HEADER', 'SEGNUM': '001', 'HLEVEL': '01', 'SDATA': 'A'},
                            {'SEGNAM': 'ITEM', 'SEGNUM': '002', 'HLEVEL': '02', 'SDATA': 'B'}]}
        expected = SapAdapter().execute('idoc_parser', cfg, payload)
        self.assertEqual(expected['SAPIDoc']['IDOC']['HEADER']['ITEM']['SDATA'], 'B')
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_keyword_only_json_schema_and_conditional_dependencies_match_runtimes(self):
        from app.mapper import validate_output

        schema = {'dependentSchemas': {'billing': {'required': ['postalCode']}},
                  'dependencies': {'international': ['country']}}
        project = self.project([dict(target='billing', source='${input.billing}'),
                                dict(target='postalCode', source='${input.postalCode}'),
                                dict(target='international', source='${input.international}'),
                                dict(target='country', source='${input.country}')])
        project['tasks'][0]['activities'][1]['config']['targetSchema'] = schema
        payload = {'billing': True, 'postalCode': '97201', 'international': True, 'country': 'US'}
        self.assert_studio(project, payload, payload)
        self.assert_exports(project, payload, payload)
        self.assertEqual(validate_output({'billing': True, 'international': True}, schema),
                         ['postalCode: required field is not mapped', 'result: international requires country'])
        self.assertTrue(validate_output(['invalid'], {'prefixItems': [{'type': 'integer'}]}))
        self.assertTrue(validate_output('oversized', {'maxLength': 2}))
        self.assertTrue(validate_output({'unexpected': 'field'}, {'additionalProperties': False}))

    def test_sap_renderer_keeps_sdata_hierarchy_and_control_identity_in_all_runtimes(self):
        from app.sap import SapAdapter

        project = self.project([])
        cfg = {'operation': 'idoc_renderer', 'resourceId': 'sap', 'mode': 'mock', 'idocType': 'ORDERS05'}
        project['resources'] = [dict(id='sap', name='Local fixture', type='sap', config={'mode': 'mock'})]
        project['tasks'][0]['activities'][1].update(type='sap', config=cfg)
        payload = '<ORDERS05><IDOC><EDI_DC40><MANDT>100</MANDT><DOCNUM>42</DOCNUM></EDI_DC40>' \
                  '<E1HEADER SEGMENT="1"><SDATA>HEAD</SDATA><E1ITEM SEGMENT="1"><SDATA>ITEM</SDATA>' \
                  '</E1ITEM></E1HEADER></IDOC></ORDERS05>'
        expected = SapAdapter().execute('idoc_renderer', cfg, payload)
        # EDI_DD40: the control record is level 01, so top-level data segments are 02.
        self.assertEqual(expected['rawIDoc']['data'], [
            {'SEGNAM': 'E1HEADER', 'SEGNUM': '1', 'PSGNUM': '0', 'HLEVEL': '02', 'MANDT': '100', 'DOCNUM': '42', 'SDATA': 'HEAD'},
            {'SEGNAM': 'E1ITEM', 'SEGNUM': '2', 'PSGNUM': '1', 'HLEVEL': '03', 'MANDT': '100', 'DOCNUM': '42', 'SDATA': 'ITEM'},
        ])
        self.assert_studio(project, payload, expected)
        self.assert_exports(project, payload, expected)

    def test_generic_literal_types_and_quoted_references_survive_export(self):
        project = self.project(input_mappings={'result.text': "'${input.missing}'", 'result.number':'-1.25e2', 'result.enabled':'false', 'result.items':'[1,2]', 'result.object':'{"text":"${input.missing}"}'})
        self.assert_exports(project, {}, {'text':'${input.missing}', 'number':-125.0,'enabled':False,'items':[1,2], 'object':{'text':'${input.missing}'}})
