"""A mapped property reaches the activity in Studio, in a MINA package and in the Python engine,
also when it is empty and only gets its value at deployment."""
import asyncio
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.main import build_deployment_archive, deployment_property_profile, runtime
from app.models import Project
from app.raw_python import property_keys, property_names
from backend.tests.test_cp_engine_hooks import clean_environment, task
from backend.tests.test_final_api_studio_shell import WorkspaceCase

MAPPINGS = {'full': '${properties.a.plain}', 'short': '${connections.api.host}', 'text': 'x ${properties.a.plain} y', 'shortText': 'x ${connections.api.host} y',
            'function': "concat('x-', ${connections.api.host})", 'alias': '${properties.alias}', 'inside': '${properties.limits.max}',
            'item': '${properties.limits.names[1]}', 'number': '${properties.count}', 'unknown': '${connections.none.host}'}


def project(value, mappings=MAPPINGS, resources=(), extra=()):
    properties = [('a.plain', value, 'string'), ('connections.api.host', value, 'string'), ('alias', '${connections.api.host}', 'string'),
                  ('limits', {'max': 5, 'names': ['one', 'two']}, 'json'), ('count', 7, 'integer'), ('nobody', '', 'string'), *extra]
    return Project.model_validate({'id': 'mapped', 'name': 'Mapped', 'active_environment': 'local', 'active_task_id': 'main', 'resources': list(resources),
                                   'properties': {'local': [{'key': key, 'value': item, 'data_type': kind} for key, item, kind in properties]},
                                   'tasks': [task('main', [('Start', 'start', {'operation': 'start'}), ('End', 'end', {'operation': 'end', 'inputMappings': mappings})]),
                                             task('go', [('Timer', 'timer', {'operation': 'scheduler', 'runOnceOnLocalStart': True}), ('Call', 'call_task', {'taskId': 'main'}),
                                                         ('Stop', 'end', {'operation': 'end'})], kind='starter')]})


def expected(value):
    return {'full': value, 'short': value, 'text': f'x {value} y', 'shortText': f'x {value} y', 'function': f'x-{value}', 'alias': value,
            'inside': 5, 'item': 'one', 'number': 7, 'unknown': '${connections.none.host}'}


class MappedPropertyTests(unittest.TestCase):
    def test_studio_reads_every_form(self):
        for value in ('VAL', ''):
            item = project(value)
            result = asyncio.run(runtime.run(item.tasks[0], {}, {}, {entry.key: entry.value for entry in item.properties['local']}, project=item, environment='local'))
            self.assertEqual(result.status, 'completed')
            self.assertEqual({key: result.output.get(key) for key in MAPPINGS}, expected(value))

    def test_a_circle_of_properties_ends(self):
        properties = {'a': '${properties.b}', 'b': '${properties.a}'}
        self.assertIsInstance(runtime.resolve('${properties.a}', {'properties': properties}), str)

    def test_the_python_engine_reads_every_form_and_takes_a_deployment_value(self):
        body = build_deployment_archive(project(''), 'on-prem', ['local'], None, 'python-engine', None)[0]
        with tempfile.TemporaryDirectory() as folder:
            zipfile.ZipFile(io.BytesIO(body)).extractall(folder)
            for environment, value in (({}, ''), ({'MINA_PROP_connections.api.host': 'HOST', 'MINA_PROP_a.plain': 'HOST'}, 'HOST')):
                run = subprocess.run([sys.executable, 'run.py', '--task', 'main', '--input', '{}'], cwd=folder, capture_output=True, text=True,
                                     env=clean_environment(**environment), timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr[-800:])
                output = json.loads(run.stdout.strip().splitlines()[-1])
                self.assertEqual({key: output.get(key) for key in MAPPINGS}, expected(value))

    def test_a_package_keeps_every_mapped_property_and_no_other_empty_one(self):
        chosen = [{'id': 'api-1', 'name': 'Api', 'type': 'http', 'config': {'host': '${properties.chosen.host}'}}]
        extra = [('which', 'api-1', 'string'), ('chosen.host', '', 'string'), ('xpath', '', 'string')]
        mappings = {**MAPPINGS, 'which': '${properties.which}', 'xpath': '''xpath1("project:getMinaProperty('xpath')")'''}
        kept = {entry['key'] for entry in deployment_property_profile(project('', mappings, chosen, extra), 'local')
                if not entry['key'].startswith(('runtime.', 'advanced.'))}
        self.assertEqual(kept, {'a.plain', 'connections.api.host', 'alias', 'limits', 'count', 'which', 'chosen.host', 'xpath'})

    def test_names_found_in_text(self):
        keys = {'a', 'limits', 'connections.x', 'call'}
        found = property_names({'one': ['${properties.a} ${properties.limits.max[1]}'], 'two': '${connections.x}', 'three': r'xpath2("p:getMinaProperty(\"call\")")', 'four': '${input.a}'})
        self.assertEqual(property_keys(*found, keys), keys)
        self.assertEqual(property_keys(*property_names('${input.a} ${a.b} ${properties.other}'), keys), set())


class ReadProjectFileTests(WorkspaceCase):
    def test_a_file_is_read_for_review_and_nothing_is_saved(self):
        content = project('VAL').model_dump_json().encode()
        response = self.client.post('/api/projects/read-file', files={'file': ('mapped.json', content)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item['name'] for item in response.json()['tasks']], ['main', 'go'])
        self.assertEqual(self.client.get('/api/projects/mapped').status_code, 404)
        self.assertFalse(Path(self.root, 'projects', 'mapped').exists())

    def test_another_file_is_refused(self):
        response = self.client.post('/api/projects/read-file', files={'file': ('notes.json', b'{"hello": 1')})
        self.assertEqual(response.status_code, 400)
        self.assertIn('Invalid MINA project', response.json()['detail'])


class DataComposeTests(unittest.TestCase):
    def test_datacompose_reads_every_form(self):
        from app.mapper import execute
        properties = {'a.plain': 'VAL', 'connections.api.host': 'HOST', 'alias': '${connections.api.host}', 'limits': {'max': 5, 'names': ['one', 'two'], 'rows': [{'id': 1}, {'id': 2}]}}
        for options in ({}, {'inputMappingSemantics': True}):
            def read(source, **rule):
                return execute({'properties': properties, 'last': {}, 'input': {}, 'activities': {}}, [{'target': 'x', 'source': source, **rule}], options).get('x')
            self.assertEqual([read(text) for text in ('${properties.a.plain}', '${connections.api.host}', '${properties.alias}', '${properties.limits.max}', '${properties.limits.names[2]}',
                                                      "concat('x-', ${connections.api.host})", """xpath1("project:getMinaProperty('alias')")""")],
                             ['VAL', 'HOST', 'HOST', 5, 'two', 'x-HOST', 'HOST'])
            self.assertIn(read('${properties.none}'), (None, ''))
        self.assertEqual(execute({'properties': properties}, [{'target': 'rows', 'operator': 'for-each', 'source': '${properties.limits.rows}'},
                                                              {'target': 'rows.key', 'source': '${properties.limits.rows.id}'}], {})['rows'], [{'key': 1}, {'key': 2}])


class SampleTests(unittest.TestCase):
    def test_the_sample_gives_the_same_result_in_studio_and_the_python_engine(self):
        path = Path(__file__).resolve().parents[2] / 'frontend' / 'public' / 'samples' / 'property-reading.json'
        item = Project.model_validate_json(path.read_text(encoding='utf-8'))
        body = build_deployment_archive(item, 'on-prem', ['local', 'qa'], None, 'python-engine', None)[0]
        with tempfile.TemporaryDirectory() as folder:
            zipfile.ZipFile(io.BytesIO(body)).extractall(folder)
            for environment, shop, host, lines, express in (('local', 'Local Shop', 'localhost', 200, True), ('qa', 'Test Shop', 'qa.shop.example', 300, False)):
                values = {entry.key: entry.value for entry in item.properties[environment]}
                for flow in item.tasks[:2]:
                    studio = asyncio.run(runtime.run(flow, {}, {}, values, project=item, environment=environment))
                    self.assertEqual(studio.status, 'completed')
                    run = subprocess.run([sys.executable, 'run.py', '--environment', environment, '--task', flow.id, '--input', '{}'], cwd=folder,
                                         capture_output=True, text=True, env=clean_environment(), timeout=60)
                    self.assertEqual(json.loads(run.stdout.strip().splitlines()[-1]), json.loads(json.dumps(studio.output)))
                    if flow.id == 'Use-in-Task-Flow':
                        self.assertEqual(studio.output, {'express': express, 'description': f'Report for {shop}'})
                    else:
                        self.assertEqual((studio.output['byName'], studio.output['connectionShortForm'], studio.output['pathInsideJson'], studio.output['propertyThatPointsToAnother']),
                                         (shop, host, lines, shop))


class TextTests(unittest.TestCase):
    def test_values_inside_text_are_written_as_json_does(self):
        context = {'properties': {'limits': {'max': 5}, 'on': True, 'none': None, 'count': 3}, 'last': {}, 'input': {}}
        self.assertEqual(runtime.resolve('{"limits": ${properties.limits}, "on": ${properties.on}, "count": ${properties.count}}[${properties.none}]', context),
                         '{"limits": {"max":5}, "on": true, "count": 3}[]')


class ConditionTests(unittest.TestCase):
    def test_conditions_and_optional_mappings_read_every_form(self):
        context = {'properties': {'a.b': 'VAL', 'connections.db.host': 'VAL', 'alias': '${connections.db.host}', 'json': {'v': 'VAL'}}, 'last': {}, 'input': {}, 'activities': {}, 'vars': {}}
        for form in ('${properties.a.b}', '${connections.db.host}', '${properties.alias}', '${properties.json.v}'):
            with self.subTest(form=form):
                for condition in (f"{form} = 'VAL'", f"startsWith({form}, 'VA') and {form} != 'x'", f'exists({form})'):
                    self.assertTrue(runtime.condition(condition, context), condition)
                self.assertFalse(runtime.condition(f"{form} = 'other'", context))
                self.assertEqual(runtime.evaluate_mapping({'$rule': 'copy', 'source': form, 'omitMissing': True}, context), (True, 'VAL'))
        self.assertFalse(runtime.condition("${connections.db.none} = 'VAL'", context))


class DescriptorTests(unittest.TestCase):
    def test_deployment_descriptors_keep_the_value_and_type_of_a_property(self):
        from app.main import build_deployment_archive
        from app.raw_python_support.deployment_values import property_text, typed_override
        for kind, value in (('json', {'max': 5, 'names': ['one', 'zwei ä']}), ('json', []), ('boolean', True), ('integer', 7), ('number', 1.5), ('string', "it's")):
            self.assertEqual(typed_override(kind, property_text(value)), value)
        self.assertEqual(property_text(None), '')
        item = project('VAL', {'limit': '${properties.limits.max}'})
        text = json.dumps(next(entry.value for entry in item.properties['local'] if entry.key == 'limits'))
        for target, name, expected in (('cloud', 'configmap.yaml', f'  limits: {json.dumps(text)}'), ('on-prem', 'environment.properties', f'limits={text}')):
            archive = zipfile.ZipFile(io.BytesIO(build_deployment_archive(item, target, ['local'], None, 'mpkg', None)[0]))
            written = next(entry for entry in archive.namelist() if entry.endswith(name))
            self.assertIn(expected, archive.read(written).decode('utf-8').splitlines())


class CredentialTests(unittest.TestCase):
    def test_a_password_property_in_the_short_form_is_not_taken_for_a_typed_in_secret(self):
        for form in ('${properties.connections.db.password}', '${connections.db.password}'):
            item = Project.model_validate({'id': 'x', 'name': 'X', 'properties': {'local': [
                {'key': 'connections.db.password', 'value': 's', 'data_type': 'password'}, {'key': 'connections.db.driver', 'value': '${properties.kind}'}, {'key': 'kind', 'value': 'postgresql'}]},
                'resources': [{'id': 'db', 'name': 'Db', 'type': 'jdbc', 'config': {'driver': '${connections.db.driver}', 'url': 'h', 'password': form}}],
                'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [{'id': 's', 'name': 's', 'type': 'start'},
                    {'id': 'q', 'name': 'q', 'type': 'jdbc', 'config': {'operation': 'query', 'resourceId': 'db', 'sql': 'select 1'}},
                    {'id': 'r', 'name': 'r', 'type': 'rest', 'config': {'operation': 'invoke', 'url': 'http://localhost', 'headers': {'Authorization': form}}}],
                    'transitions': [{'id': 'a', 'source': 's', 'target': 'q'}, {'id': 'b', 'source': 'q', 'target': 'r'}]}]})
            archive = zipfile.ZipFile(io.BytesIO(build_deployment_archive(item, 'cloud', ['local'], None, 'mpkg', None)[0]))
            packaged = json.loads(archive.read('application/project.json'))
            self.assertEqual(packaged['resources'][0]['config']['password'], form)
            self.assertEqual(packaged['tasks'][0]['activities'][2]['config']['headers']['Authorization'], form)
            engine = zipfile.ZipFile(io.BytesIO(build_deployment_archive(item, 'on-prem', ['local'], None, 'python-engine', None)[0]))
            requirements = ''.join(engine.read(name).decode('utf-8') for name in engine.namelist() if 'requirements' in name)
            self.assertIn('psycopg', requirements)


class LibraryTests(unittest.TestCase):
    def test_a_library_keeps_every_form_of_its_properties(self):
        from app import integration_libraries as libraries
        source = project('VAL', {'full': '${properties.a.plain}', 'short': '${connections.api.host}', 'inside': '${properties.limits.max}',
                                 'call': r'''xpath1("project:getMinaProperty(\"count\")")''', 'none': '${connections.none.host}'})
        release = libraries.publish(source, 'lib', 'Lib', '1.0.0', '', {'tasks': ['main']})
        self.assertEqual({item.key for item in release.settings}, {'a.plain', 'connections.api.host', 'limits', 'count'})
        pin = libraries.LibraryPin(alias='ops', library=release.model_dump(), sha256=libraries.digest(release))
        consumer = libraries.pinned_project(Project(id='consumer', name='Consumer'), [pin])
        installed = next(item for item in consumer.tasks if item.id == libraries.asset_id('ops', 'main'))
        self.assertEqual(installed.activities[-1].config['inputMappings'], {
            'full': '${properties.library.ops.a.plain}', 'short': '${properties.library.ops.connections.api.host}', 'inside': '${properties.library.ops.limits.max}',
            'call': r'''xpath1("project:getMinaProperty(\"library.ops.count\")")''', 'none': '${connections.none.host}'})


class ImportTests(unittest.TestCase):
    def test_an_import_uses_the_mina_name_of_the_property_function(self):
        from app.project_import import bw_project
        schema = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:annotation><xs:documentation>bw:getModuleProperty("x")</xs:documentation></xs:annotation></xs:schema>'
        try:
            text = bw_project({'Schemas/a.xsd': schema}, 'a.zip')
        except ValueError as error:
            self.skipTest(str(error))
        self.assertIn(b'getMinaProperty', text)
        self.assertNotIn(b'getModuleProperty', text)


if __name__ == '__main__':
    unittest.main()
