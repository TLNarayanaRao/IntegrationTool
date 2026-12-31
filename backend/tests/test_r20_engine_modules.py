"""Mapper schemas and XML, MYPYUnit checks, CI/CD export files, saved projects and shared variables."""
import asyncio
import io
import json
import tempfile
import threading
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from app import cicd_export, integration_libraries as libraries, mapper, mapper_xml, mypyunit, store
from app.data_formats import DataFormats
from app.models import EnvironmentProperty, Project, SchemaAsset, SharedVariable, TaskVariable
from app.variable_state import SharedVariables, access_task_variable, matches_task_variable_type

LONG = Decimal('98765432109876543.21')


def fields(schema):
    return {row['path']: row for row in mapper.flatten_schema(schema)}


class SchemaFields(unittest.TestCase):
    ITEM = {'type': 'object', 'properties': {'s': {'type': 'string'}}, 'required': ['s']}

    def test_nested_and_repeating_fields(self):
        rows = fields({'type': 'object', 'properties': {'o': self.ITEM, 'l': {'type': 'array', 'items': self.ITEM}, 'n': {'type': 'integer'}}})
        self.assertEqual({path: (row['type'], row['required'], row['repeatPath']) for path, row in rows.items()},
                         {'o.s': ('string', True, ''), 'l.s': ('string', True, 'l'), 'n': ('integer', False, '')})

    def test_references_and_recursion(self):
        schema = {'$ref': '#/$defs/a~1b', '$defs': {'a/b': {'type': 'object', 'properties': {'id': {'type': 'string'}, 'next': {'$ref': '#/$defs/a~1b'}}}}}
        self.assertIn('id', fields(schema))

    def test_a_sample_document(self):
        self.assertEqual(list(fields({'a': {'b': 1}, 'c': [{'d': 'x'}]})), ['a.b', 'c.d'])

    def test_a_schema_whose_root_is_an_array(self):
        # Was: read as a sample document, which offers the fields "type" and "items.s" for mapping.
        rows = fields({'type': 'array', 'items': self.ITEM})
        self.assertEqual({path: row['repeating'] for path, row in rows.items()}, {'s': True})

    def test_a_nullable_array_keeps_its_fields(self):
        # Was: ["array", "null"] (nullable: true in OpenAPI 3.0) becomes one field without its children.
        rows = fields({'type': 'object', 'properties': {'l': {'type': ['array', 'null'], 'items': self.ITEM}}})
        self.assertEqual(list(rows), ['l.s'])

    def test_all_of_is_combined(self):
        # Was: allOf itself is offered as a repeating source: "allOf.s".
        self.assertEqual(list(fields({'allOf': [self.ITEM]})), ['s'])

    XSD = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="o"><xs:complexType>%s</xs:complexType></xs:element></xs:schema>'

    def test_xsd_occurrences(self):
        rows = fields(self.XSD % ('<xs:sequence><xs:element name="a" type="xs:decimal"/><xs:element name="b" minOccurs="0" maxOccurs="unbounded"/>'
                                  '<xs:choice><xs:element name="c" type="xs:int"/></xs:choice></xs:sequence><xs:attribute name="i" use="required"/>'))
        self.assertEqual({path: (row['type'], row['required'], row['repeating']) for path, row in rows.items()},
                         {'o.a': ('number', True, False), 'o.b': ('string', False, True), 'o.c': ('integer', False, False), 'o.@i': ('string', True, False)})

    def test_xsd_text_with_an_attribute(self):
        # Was: <amt cur="EUR">5</amt> offers only @cur, so the amount itself cannot be mapped from the tree.
        rows = fields(self.XSD % ('<xs:sequence><xs:element name="amt"><xs:complexType><xs:simpleContent><xs:extension base="xs:decimal">'
                                  '<xs:attribute name="cur"/></xs:extension></xs:simpleContent></xs:complexType></xs:element></xs:sequence>'))
        self.assertIn('o.amt.@cur', rows)
        self.assertGreater(len(rows), 1)

    def test_local_references(self):
        self.assertEqual(mapper.local_schema_target({'a b': [{'~': 1}]}, '#/a%20b/0/~0'), 1)
        for reference in ('#a', '#/%zz', '#/~2', 'other.json#/a', '#/a%20b/00', 5):
            with self.subTest(reference), self.assertRaises(ValueError):
                mapper.local_schema_target({'a b': [1]}, reference)

    def test_formats(self):
        for kind, good, bad in (('date', '2024-02-29', '2023-02-29'), ('date-time', '2024-01-01T00:00:00Z', '2024-01-01T00:00:00'),
                                ('ipv4', '10.0.0.1', '10.0.0.256'), ('ipv6', '::1', '10.0.0.1'), ('uuid', '0' * 8 + '-0000-0000-0000-' + '0' * 12, 'x'),
                                ('email', 'a@b.co', 'a@b'), ('hostname', 'a-b.c', '-a.b'), ('uri', 'urn:a', 'a b')):
            with self.subTest(kind):
                self.assertEqual((mapper.format_valid(good, kind), mapper.format_valid(bad, kind)), (True, False))


class PathsAndProperties(unittest.TestCase):
    def test_paths(self):
        data = {'a': [{'b': 1}, {'b': 2}], 'x.y': 5, 'n': {'x.y': 6}}
        for path, expected in (('a[1].b', 1), ('a[-1].b', 2), ('a.b', [1, 2]), ('x.y', 5), ('n.x.y', 6), ('a[9]', None), ('${a[2].b}', 2)):
            with self.subTest(path):
                self.assertEqual(mapper.get_path(data, path), expected)

    def test_property_references(self):
        properties = {'a': 5, 'flag': True, 'url': 'http://${properties.host}', 'host': 'h', 'limits': {'max': 9}, 'loop': '${properties.loop}'}
        for text, expected in (('${properties.a}', 5), ('x${properties.flag}', 'xtrue'), ('${properties.url}/p', 'http://h/p'),
                               ('${properties.limits.max}', 9), ('${properties.none}', ''), ('${input.a}', '${input.a}'), ('${properties.loop}', '${properties.loop}')):
            with self.subTest(text):
                self.assertEqual(mapper.fill_properties(text, properties), expected)


class RenderXml(unittest.TestCase):
    def test_ordinary_values(self):
        self.assertEqual(mapper._render_xml({'a': [1, None, True], 'b': 'x<&"'}), DataFormats().render_xml({'a': [1, None, True], 'b': 'x<&"'}, 'root'))

    def test_the_result_is_always_well_formed(self):
        # Was: the renderXml function writes these unchanged; the Render XML activity reports a clear ValueError.
        for value in ({'2024': 1}, {'-a': 1}, {'@first name': 'x'}, {'a': 'x\x0by'}):
            with self.subTest(value=value):
                try:
                    text = mapper._render_xml(value)
                except ValueError:
                    continue
                ElementTree.fromstring(text)

    def test_letters_of_other_languages_are_valid_names(self):
        # Was: Straße becomes Stra_e, unlike the Render XML activity (XML 1.0 section 2.3 allows ß).
        self.assertEqual(mapper._render_xml({'Straße': 1}), DataFormats().render_xml({'Straße': 1}, 'root'))


class XPath(unittest.TestCase):
    def value(self, expression, version='1.0', **options):
        return mapper_xml.xpath_value(mapper_xml.parse_xml('<a><b>1</b><b>2</b><b>3</b></a>'), expression, version, '{}', **options)

    def test_extension_functions(self):
        for version in ('1.0', '2.0'):
            for expression, expected in (('ext:left("abc",2)', 'ab'), ('ext:right("abc",2)', 'bc'), ('ext:right("abc",0)', ''), ('ext:left("abc",-1)', ''),
                                         ('ext:trim(" a ")', 'a'), ('ext:substring-after-last("a.b.c",".")', 'c'), ('ext:concat-sequence(//b)', '123'),
                                         ('ext:substring-before-last("a.b.c",".")', 'a.b'), ('ext:base64-to-hex("AQI=")', '0102')):
                with self.subTest(version=version, expression=expression):
                    self.assertEqual(self.value(expression, version), expected)

    def test_whole_numbers_have_no_decimal_point(self):
        # Was: XPath 1.0 numbers are written as Python floats: right(12345,2) is ".0" and count is "3.0".
        # XPath 1.0 section 4.2: an integer is written without a decimal point; XPath 2.0 mode is correct.
        for expression, expected in (('ext:right(12345,2)', '45'), ('ext:trim(count(//b))', '3')):
            with self.subTest(expression):
                self.assertEqual(self.value(expression), expected)

    def test_an_exact_decimal_can_be_a_variable(self):
        # Was: a long amount of a JSON body is refused, while a short one (float) works.
        for version in ('1.0', '2.0'):
            with self.subTest(version):
                self.assertTrue(self.value('$x > 5', version, variables={'x': LONG}))

    def test_an_exact_decimal_can_be_a_stylesheet_parameter(self):
        # Was: same check in transform_xml.
        sheet = ('<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="1.0"><xsl:param name="p"/>'
                 '<xsl:template match="/"><o><xsl:value-of select="$p &gt; 5"/></o></xsl:template></xsl:stylesheet>')
        self.assertEqual(mapper_xml.transform_xml(mapper_xml.parse_xml('<a/>'), sheet, variables={'p': LONG}).text, 'true')

    def test_external_entities_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'DTD'):
            mapper_xml.parse_xml('<!DOCTYPE a [<!ENTITY e SYSTEM "file:///etc/passwd">]><a>&e;</a>')

    def test_offline_xpath(self):
        for expression in ('doc("http://x.test/")', 'collection()'):
            with self.subTest(expression), self.assertRaises(ValueError):
                self.value(expression, '2.0')

    def test_element_values(self):
        nil = '<p xmlns:x="http://www.w3.org/2001/XMLSchema-instance" x:nil="true"/>'
        for xml, expected in (('<p/>', ''), (nil, None), ('<p i="1">t</p>', {'@i': '1', '#text': 't'}), ('<p><a>1</a><a>2</a></p>', {'a': ['1', '2']})):
            with self.subTest(xml):
                self.assertEqual(mapper_xml.element_value(mapper_xml.parse_xml(xml)), expected)


class UnitTestChecks(unittest.TestCase):
    def check(self, value, **rule):
        return mypyunit.assert_value({'a': value}, {'path': '/a', **rule})

    def test_value_checks(self):
        for value, rule, expected in ((1, {'type': 'integer'}, True), (1, {'type': 'number'}, True), (1.5, {'type': 'integer'}, False),
                                      (True, {'type': 'integer'}, False), (None, {'type': 'null'}, True), ('ab', {'contains': 'b'}, True),
                                      ([1, 2], {'contains': 2}, True), ({'k': 1}, {'contains': 'k'}, True), (5, {'range': {'min': 5, 'max': 5}}, True),
                                      ('5', {'range': {'min': 1}}, False), ('a1', {'matches': r'\d'}, True), (True, {'equals': 1}, False)):
            with self.subTest(value=value, rule=rule):
                self.assertIs(self.check(value, **rule), expected)

    def test_paths(self):
        document = {'a/b': {'~': [1, {'c': 2}]}}
        self.assertTrue(mypyunit.assert_value(document, {'path': '/a~1b/~0/1/c', 'equals': 2}))
        self.assertTrue(mypyunit.assert_value(document, {'path': '/a~1b/~0/2', 'exists': False}))
        self.assertFalse(mypyunit.assert_value(document, {'path': '/nope', 'equals': None}))

    def test_an_exact_decimal_is_a_number(self):
        # Was: amounts json_exact keeps as Decimal fail type, range and matches, although the value is right.
        for rule in ({'type': 'number'}, {'range': {'min': 1}}, {'matches': '^98765'}):
            with self.subTest(rule=rule):
                self.assertTrue(self.check(LONG, **rule))

    def test_the_type_of_a_long_amount_in_a_real_case(self):
        # Was: the same defect seen in a complete MYPYUnit case, in Run and Debug.
        def activity(identity, kind, **config):
            return {'id': identity, 'name': identity, 'type': kind, 'config': config}
        project = Project.model_validate({'id': 'p', 'name': 'p', 'tasks': [{
            'id': 't', 'name': 't', 'kind': 'subtask', 'activities': [
                activity('s', 'start'), activity('r', 'basic', operation='render_template', outputFormat='json', template='{"amount":98765432109876543.21}', data={}),
                activity('e', 'end')],
            'transitions': [{'id': '1', 'source': 's', 'target': 'r'}, {'id': '2', 'source': 'r', 'target': 'e'}]}]})
        case = {'task': 't', 'input': {}, 'assertions': [{'on': 'output', 'task': 't', 'activity': 'r', 'path': '/value/amount', 'type': 'number'}]}
        for mode in ('Run', 'Debug'):
            with self.subTest(mode):
                prepared = mypyunit.validate_suite(project, {'cases': [case]})[0]
                result = mypyunit.check_case(prepared, asyncio.run(mypyunit.run_case(project, prepared, 'local', {}, mode, 20)))
                self.assertEqual((result['status'], result['errors']), ('completed', []))

    def test_equal_json_numbers_are_equal(self):
        # Was: 1 and 1.0 are the same JSON value (JSON Schema 4.2.2) but compare as text.
        self.assertTrue(self.check(1.0, equals=1))
        self.assertTrue(self.check(Decimal('2.50'), equals=2.5))

    def test_ignored_paths_leave_the_original(self):
        value = {'a': [{'t': 1, 'v': 2}, {'t': 3, 'v': 4}], 'b': [1, 2]}
        self.assertEqual(mypyunit.without_paths(value, ['/a/*/t', '/b/0']), {'a': [{'v': 2}, {'v': 4}], 'b': [None, 2]})
        self.assertEqual(value['a'][0]['t'], 1)

    def test_different_paths_hide_values(self):
        text = mypyunit.different_paths({'a': 1, 'x/y': 2, 'l': [1]}, {'a': 'secret', 'm': 1, 'l': [1, 2]})
        self.assertNotIn('secret', text)
        for expected in ('/a', '/m (missing)', '/x~1y (not expected)', '/l (1 items instead of 2)'):
            self.assertIn(expected, text)

    def test_mock_sequences(self):
        row = {'sequence': [{'output': 1}, {'output': 2}]}
        self.assertEqual([mypyunit.mock_outcome(row, attempt) for attempt in (1, 2, 3)], [{'output': 1}, {'output': 2}, None])
        self.assertEqual(mypyunit.mock_outcome({**row, 'repeatLast': True}, 9), {'output': 2})

    def test_log_assertions(self):
        logs = [{'level': 'WARNING', 'message': 'disk 90%'}]
        for rule, expected in (({'level': 'warn'}, True), ({'level': 'ERROR'}, False), ({'level': 'ERROR', 'exists': False}, True),
                               ({'contains': '90'}, True), ({'matches': r'^\d'}, False)):
            with self.subTest(rule=rule):
                self.assertIs(mypyunit.assert_logs(logs, rule), expected)

    def test_unusable_checks_are_refused(self):
        for rule in ({}, {'equals': 1, 'type': 'number'}, {'matches': '('}, {'matches': ''}, {'range': {}}, {'range': {'min': 2, 'max': 1}},
                     {'type': 'float'}, {'exists': 'yes'}):
            with self.subTest(rule=rule):
                self.assertFalse(mypyunit.valid_value_check(rule))


class PipelineExport(unittest.TestCase):
    CONFIG = {'name': 'prod', 'profile': 'prod', 'path': 'prod.yaml', 'deploy': {'target': 'linux'}}
    RELEASE = {'app': 'a', 'k8sName': 'a', 'version': '1', 'archive': 'a.pympkg', 'sha256': 'x'}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def environment(self, text, name='dev.yaml'):
        path = self.folder / name
        path.write_text(text, encoding='utf-8')
        return cicd_export.load_environment(path)

    @staticmethod
    def document(**values):
        return {'id': 'p', 'properties': {'prod': [{'key': key, 'value': value, 'data_type': 'string'} for key, value in values.items()]}}

    def test_defaults(self):
        config = self.environment('')
        self.assertEqual((config['name'], config['profile'], config['deploy']), ('dev', 'dev', {'target': 'linux'}))

    def test_invalid_environment_files(self):
        for text, message in (('- a', 'mapping'), ('a: [', 'Invalid YAML'), ('other: 1', 'unknown keys'), ('name: Dev', 'lower-case'), ('profile: a/b', 'profile'),
                              ('deploy: {target: vm}', 'deploy.target'), ('runtime: {lower: 1}', 'upper-case'), ('runtime: {DB_PASSWORD: x}', 'secret'),
                              ('apps: {a: 1}', 'mapping'), ('apps: {a: {x: 1}}', 'unknown keys'), ('required_properties: a', 'list'),
                              ('apps: {a: {namespace: "../x"}}', 'Control Plane ID')):
            with self.subTest(text), self.assertRaisesRegex(cicd_export.CicdError, message):
                self.environment(text)

    def test_two_environments_cannot_share_a_profile(self):
        self.environment('profile: x', 'dev.yaml')
        self.environment('profile: x', 'qa.yaml')
        with self.assertRaisesRegex(cicd_export.CicdError, 'same profile'):
            cicd_export.load_environments(self.folder)

    def test_overrides(self):
        document = self.document(url='old', other='x', apiToken='')
        cicd_export.apply_environment(document, {**self.CONFIG, 'properties': {'url': 'new', 'other': True, 'absent': 1}})
        self.assertEqual([row['value'] for row in document['properties']['prod']], ['new', 'true', ''])
        with self.assertRaisesRegex(cicd_export.CicdError, 'secret property'):
            cicd_export.apply_environment(document, {**self.CONFIG, 'properties': {'apiToken': 'x'}})
        with self.assertRaisesRegex(cicd_export.CicdError, 'not defined'):
            cicd_export.apply_environment(document, {**self.CONFIG, 'apps': {'p': {'properties': {'absent': 1}}}})

    def test_a_new_profile_copies_the_active_one(self):
        document = {'id': 'p', 'active_environment': 'qa', 'properties': {'dev': [], 'qa': [{'key': 'a', 'value': 1}]}}
        cicd_export.apply_environment(document, self.CONFIG)
        document['properties']['prod'][0]['value'] = 2
        self.assertEqual(document['properties']['qa'][0]['value'], 1)

    def test_empty_properties(self):
        with self.assertRaisesRegex(cicd_export.CicdError, r'\bblank\b'):
            cicd_export.apply_environment(self.document(blank=' '), {**self.CONFIG, 'required_properties': ['blank']})

    def test_false_and_zero_are_values(self):
        # Was: "value or ''" drops them. Every Studio project has advanced.logPayload = false, so the shipped
        # PRE and PROD files (fail_on_empty_properties: true) refuse to export any project.
        for settings in ({'fail_on_empty_properties': True}, {'required_properties': ['flag', 'count']}):
            with self.subTest(settings=settings):
                cicd_export.apply_environment(self.document(flag=False, count=0), {**self.CONFIG, **settings})

    def test_runtime_file(self):
        text = cicd_export.runtime_env({**self.CONFIG, 'runtime': {'A': None, 'B': True}}, {'runtime': {'B': 'a b'}})
        self.assertTrue({'A=', 'B=a b', 'MINA_ENVIRONMENT=prod'} <= set(text.splitlines()))
        with self.assertRaisesRegex(cicd_export.CicdError, 'single line'):
            cicd_export.runtime_env({**self.CONFIG, 'runtime': {'A': 'x\ny'}}, {})

    def deploy_lines(self, **linux):
        config = {**self.CONFIG, 'deploy': {'target': 'linux', 'linux': linux}}
        return cicd_export.deploy_env(config, {}, self.RELEASE).splitlines()

    def test_deploy_file_is_quoted_for_the_shell(self):
        self.assertIn("MINA_LINUX_PATH='$(id) a'", self.deploy_lines(path='$(id) a'))
        with self.assertRaisesRegex(cicd_export.CicdError, 'looks like a secret'):
            self.deploy_lines(password='x')

    def test_deploy_file_writes_blank_and_boolean_settings_like_the_runtime_file(self):
        # Was: a blank YAML value is written as the text "None" and true as "True".
        lines = self.deploy_lines(user=None, flag=True)
        self.assertNotIn('MINA_LINUX_USER=None', lines)
        self.assertIn('MINA_LINUX_FLAG=true', lines)

    def dist(self, sidecar=True):
        (self.folder / 'a').mkdir()
        archive = self.folder / 'a' / 'x'
        archive.write_bytes(b'1')
        digest = cicd_export.sha256_file(archive)
        if sidecar:
            (self.folder / 'a' / 'x.sha256').write_text(f'{digest}  x\n')
        (self.folder / 'releases.json').write_text(json.dumps({'releases': [{'app': 'a', 'archive': 'x', 'sha256': digest}]}))
        return archive

    def test_checksums(self):
        archive = self.dist()
        self.assertEqual(len(cicd_export.verify_checksums(self.folder)), 1)
        archive.write_bytes(b'2')
        with self.assertRaisesRegex(cicd_export.CicdError, 'Checksum mismatch'):
            cicd_export.verify_checksums(self.folder)

    def test_a_missing_checksum_file_is_a_pipeline_message(self):
        # Was: FileNotFoundError traceback; the command line only reports CicdError.
        self.dist(sidecar=False)
        with self.assertRaises(cicd_export.CicdError):
            cicd_export.verify_checksums(self.folder)

    def test_a_damaged_release_index_is_a_pipeline_message(self):
        # Was: JSONDecodeError traceback.
        (self.folder / 'releases.json').write_text('{bad')
        with self.assertRaises(cicd_export.CicdError):
            cicd_export.read_releases(self.folder)

    def test_secret_scopes(self):
        source = {'common': {'a': '1', 'b': '1'}, 'apps': {'x': {'b': '2'}}}
        self.assertEqual(cicd_export.secrets_for_app(source, 'x'), {'a': '1', 'b': '2'})
        self.assertEqual(cicd_export.secrets_for_app({'a': '1'}, 'x'), {'a': '1'})
        with self.assertRaises(cicd_export.CicdError) as raised:
            cicd_export.load_secret_source('{"password": hunter2}')
        self.assertNotIn('hunter2', str(raised.exception))


class PropertyTypes(unittest.TestCase):
    def value(self, kind, value):
        return EnvironmentProperty(key='k', value=value, data_type=kind).value

    def test_typed_values(self):
        for kind, value, expected in (('integer', '5', 5), ('number', '1.5', 1.5), ('boolean', 'TRUE', True), ('boolean', 'no', False), ('json', '{"a":[1]}', {'a': [1]}),
                                      ('json', 'text', 'text'), ('string', '007', '007'), ('integer', '', '')):
            with self.subTest(kind=kind, value=value):
                self.assertEqual(self.value(kind, value), expected)
        for kind in ('integer', 'number'):
            with self.subTest(kind), self.assertRaises(ValueError):
                self.value(kind, 'abc')

    def test_numbers_are_finite(self):
        # Was: nan and 1e400 (infinity) are accepted; neither can be written to the exported JSON.
        for text in ('nan', '1e400'):
            with self.subTest(text), self.assertRaises(ValueError):
                self.value('number', text)


class SavedProjects(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.projects = root / 'projects'
        for name, value in (('DATA_DIR', root), ('PROJECTS_DIR', self.projects), ('LEGACY_DB', root / 'none.db')):
            patcher = patch.object(store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def project(self, identity='p', tasks=('one', 'two'), **settings):
        return Project.model_validate({'id': identity, 'name': identity, 'tasks': [{'id': key, 'name': key, 'kind': 'subtask'} for key in tasks], **settings})

    def test_round_trip_keeps_order(self):
        store.save_project(self.project(tasks=('z', 'a', 'm')))
        self.assertEqual([task.id for task in store.get_project('p').tasks], ['z', 'a', 'm'])

    def test_removed_tasks_are_deleted(self):
        store.save_project(self.project())
        store.save_project(self.project(tasks=('two',)))
        self.assertEqual([path.name for path in (self.projects / 'p' / 'tasks').iterdir()], ['two.json'])

    def test_an_outdated_revision_is_refused(self):
        store.save_project(self.project(), expected_revision='')
        revision = store.project_revision('p')
        store.save_project(self.project(tasks=('one',)), expected_revision=revision)
        with self.assertRaises(store.ProjectRevisionConflict) as raised:
            store.save_project(self.project(), expected_revision=revision)
        self.assertEqual(raised.exception.current, store.project_revision('p'))

    def test_saving_the_same_content_keeps_the_revision(self):
        store.save_project(self.project())
        revision = store.project_revision('p')
        store.save_project(self.project())
        self.assertEqual(store.project_revision('p'), revision)

    def test_a_failed_save_restores_every_file(self):
        store.save_project(self.project())
        before = {path: path.read_bytes() for path in self.projects.rglob('*.json')}
        write = store.write_json

        def fail_on_descriptor(path, value, **options):
            if path.name == 'project.json':
                raise PermissionError('locked')
            write(path, value, **options)
        with patch.object(store, 'write_json', fail_on_descriptor), self.assertRaises(PermissionError):
            store.save_project(self.project(tasks=('two', 'three')))
        self.assertEqual({path: path.read_bytes() for path in self.projects.rglob('*.json')}, before)

    def test_identifiers_that_are_not_file_names(self):
        for value in ('', '.', '..', 'a/b', 'a\\b', 'CON', 'con.json', 'lpt1', 'a.', 'a b', 'ä'):
            with self.subTest(value), self.assertRaises(store.InvalidIdentifierError):
                store.safe_component(value)

    def test_ids_that_differ_only_in_case(self):
        with self.assertRaisesRegex(ValueError, 'unique'):
            store.save_project(self.project(tasks=('one', 'ONE')))
        store.save_project(self.project())
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            store.save_project(self.project('P'))

    def test_a_damaged_file_is_named(self):
        store.save_project(self.project())
        (self.projects / 'p' / 'tasks' / 'one.json').write_text('{bad')
        with self.assertRaisesRegex(store.WorkspaceReadError, r'one\.json'):
            store.get_project('p')
        unavailable = []
        self.assertEqual((store.list_projects(unavailable=unavailable), unavailable), ([], ['p']))

    def test_a_project_with_a_damaged_descriptor_can_be_saved_again_or_deleted(self):
        store.save_project(self.project())
        (self.projects / 'p' / 'project.json').write_text('{bad')
        store.save_project(self.project(tasks=('one',)))
        self.assertEqual(len(store.get_project('p').tasks), 1)
        (self.projects / 'p' / 'project.json').write_text('{bad')
        self.assertTrue(store.delete_project('p'))
        self.assertFalse((self.projects / 'p').exists())

    def test_old_backups_are_removed_per_project(self):
        for identity in ('p', 'p-2'):
            store.save_project(self.project(identity))
        store.backup_project('p-2')
        with patch.dict('os.environ', {'MINA_PROJECT_BACKUP_LIMIT': '2'}):
            kept = [store.backup_project('p') for _ in range(4)][-2:]
        names = {path.name for path in kept[0].parent.iterdir()}
        self.assertEqual({name for name in names if not name.startswith('p-2-')}, {path.name for path in kept})
        self.assertEqual(len(names), 3)

    def test_passwords_are_not_saved_in_clear_text(self):
        rows = [{'key': 'dbPassword', 'value': 'hunter2', 'data_type': 'password'}]
        store.save_project(self.project(properties={'local': rows}))
        self.assertNotIn(b'hunter2', (self.projects / 'p' / 'project.json').read_bytes())
        read = {row.key: row.value for row in store.get_project('p').properties['local']}
        self.assertEqual(read['dbPassword'], 'hunter2')


class Variables(unittest.TestCase):
    def test_types(self):
        for value, kind, expected in ((1, 'integer', True), (1, 'number', True), (1.0, 'integer', False), (True, 'integer', False), (True, 'boolean', True),
                                      (None, 'string', False), (None, 'any', True), (float('nan'), 'number', False), (LONG, 'number', True), ([], 'array', True)):
            with self.subTest(value=value, kind=kind):
                self.assertIs(matches_task_variable_type(value, kind), expected)
        with self.assertRaises(ValueError):
            TaskVariable(name='x', value='1', data_type='integer')

    def test_task_values_are_copies(self):
        variables, value = {}, {'l': [1]}
        access_task_variable('assign', {'variable': 'v', 'value': value}, variables, None, {})
        value['l'].append(2)
        access_task_variable('get', {'variable': 'v'}, variables, None, {})['value']['l'].append(3)
        self.assertEqual(variables, {'v': {'l': [1]}})

    def access(self, shared, operation, application=('p', 'qa', 'app'), job=None, declarations=(), **config):
        return shared.access(operation, {'name': 'v', **config}, None, application=application, job={} if job is None else job, declarations=declarations)['value']

    def test_application_values_are_separate_per_environment_and_deployment(self):
        shared = SharedVariables()
        self.access(shared, 'set_shared_variable', value=1)
        self.assertEqual(self.access(shared, 'get_shared_variable'), 1)
        for application in (('p', 'prod', 'app'), ('p', 'qa', 'other'), ('q', 'qa', 'app')):
            with self.subTest(application=application):
                self.assertIsNone(self.access(shared, 'get_shared_variable', application))

    def test_job_values_stay_in_the_job(self):
        shared, job = SharedVariables(), {}
        self.access(shared, 'set_shared_variable', job=job, scope='job', value=1)
        self.assertEqual(self.access(shared, 'get_shared_variable', job=job, scope='job'), 1)
        self.assertIsNone(self.access(shared, 'get_shared_variable', scope='job'))
        self.assertIsNone(self.access(shared, 'get_shared_variable'))

    def test_a_declared_type_is_enforced(self):
        declaration = SharedVariable(name='v', value=0, data_type='integer')
        shared = SharedVariables()
        self.assertEqual(self.access(shared, 'get_shared_variable', declarations=[declaration]), 0)
        with self.assertRaisesRegex(ValueError, 'expects integer but received string'):
            self.access(shared, 'set_shared_variable', declarations=[declaration], value='1')

    def test_a_changed_declaration_resets_only_its_own_value(self):
        shared = SharedVariables()
        first = [SharedVariable(name='a', value=0), SharedVariable(name='b', value=0)]
        state = shared.bind_application('p', first)
        state['qa', ''] = {'a': 1, 'b': 2}
        changed = shared.bind_application('p', [first[0], SharedVariable(name='b', value=9)])
        self.assertEqual((changed['qa', ''], state['qa', '']), ({'a': 1}, {'a': 1, 'b': 2}))

    def test_simultaneous_writers(self):
        shared = SharedVariables()

        def write(number):
            for _ in range(200):
                self.access(shared, 'set_shared_variable', name=f'v{number}', value=[number] * 5)
        threads = [threading.Thread(target=write, args=(number,)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual([self.access(shared, 'get_shared_variable', name=f'v{n}') for n in range(8)], [[n] * 5 for n in range(8)])


class LibraryArchives(unittest.TestCase):
    def test_schema_paths_stay_inside_the_library(self):
        self.assertEqual(libraries.relative_schema_path('a\\b.xsd'), 'a/b.xsd')
        for path in ('/a.xsd', '../a.xsd', 'a/../../b', 'C:\\a.xsd', 'http://x/a', '.', ''):
            with self.subTest(path), self.assertRaises(ValueError):
                libraries.relative_schema_path(path)

    def test_schema_references(self):
        paths = {'x/common.xsd': 1, 'x/my types.xsd': 2}
        for reference, source, expected in (('../common.xsd', 'x/y/a.xsd', 1), ('my%20types.xsd#T', 'x/a.xsd', 2), ('#/local', 'x/a.xsd', None),
                                            ('http://h/common.xsd', 'x/a.xsd', None), ('/x/common.xsd', 'x/a.xsd', None)):
            with self.subTest(reference):
                self.assertEqual(libraries.resolved_schema_reference(reference, source, paths, {}), expected)

    def test_credentials_must_be_settings(self):
        self.assertEqual(libraries.validate_credentials({'password': '${properties.db.password}', 'timeout': 5}), {'db.password'})
        for config in ({'password': 'x'}, {'url': 'http://u:p@h/'}, {'headers': [{'name': 'Authorization', 'value': 'Bearer x'}]},
                       {'a': {'clientSecret': 'x${properties.s}'}}, {'openApiApiKeySecrets': {'k': 'x'}}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                libraries.validate_credentials(config)

    def test_only_used_functions_are_published(self):
        class Function:
            def __init__(self, name, expression):
                self.name, self.expression = name, expression
        functions = [Function('a', 'custom:b($x)'), Function('b', 'custom:a($x)'), Function('c', '1')]
        found = libraries.custom_function_dependencies([{'m': 'concat("custom:c(", custom:a(1))'}], functions)
        self.assertEqual([item.name for item in found], ['a', 'b'])

    def test_a_changed_archive_is_refused(self):
        release = libraries.sample_libraries()[0]
        with patch.dict('os.environ', {libraries.ARCHIVE_KEY_ENV: ''}):
            raw = libraries.archive_bytes(release)
            self.assertEqual(libraries.digest(libraries.read_archive(raw)), libraries.digest(release))
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                content = {name: archive.read(name) for name in archive.namelist()}
            for change in ({'library.json': content['library.json'].replace(b'"description":"', b'"description":"x', 1)}, {'extra.txt': b''}):
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, 'w') as archive:
                    for name, data in {**content, **change}.items():
                        archive.writestr(name, data)
                with self.subTest(change=list(change)), self.assertRaises(ValueError):
                    libraries.read_archive(buffer.getvalue())

    def test_data_format_documents(self):
        def asset(text):
            return SchemaAsset(id='a', name='a', content=text)
        self.assertEqual(libraries.data_format_document(asset(' {"dataFormat":{}}')), {'dataFormat': {}})
        for text in ('<a/>', '{bad', '{"dataFormat":1}', '[]'):
            with self.subTest(text):
                self.assertIsNone(libraries.data_format_document(asset(text)))


if __name__ == '__main__':
    unittest.main()
