"""Studio defects found in round 32: file names with brackets, masking, wrong Excel sizes, templates, lookup CSV."""
import re
import shutil
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path

from app.data_quality import mask_payload
from app.excel_activity import read_excel
from app.file_operations import file_activity
from app.integration_toolkit import render_template
from app.lookup_files import read_table

CARD = '4111111111111111'


class FileNames(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        for name in ('report[1].csv', 'report1.csv', 'a.csv'):
            (self.folder / name).write_text(name, encoding='utf-8')

    def names(self, folder=None):
        return sorted(item.name for item in (folder or self.folder).iterdir() if item.is_file())

    def test_delete_takes_the_file_with_that_exact_name(self):
        file_activity('delete', {'path': str(self.folder / 'report[1].csv')}, None)
        self.assertEqual(self.names(), ['a.csv', 'report1.csv'])

    def test_a_pattern_still_works_when_no_file_has_that_name(self):
        (self.folder / 'report[1].csv').unlink()
        file_activity('delete', {'path': str(self.folder / 'report[1].csv')}, None)
        self.assertEqual(self.names(), ['a.csv'])

    def test_moving_a_wildcard_includes_names_with_brackets(self):
        target = self.folder / 'done'
        target.mkdir()
        result = file_activity('rename', {'path': str(self.folder / '*.csv'), 'destination': str(target)}, None)
        self.assertEqual((result['count'], self.names(), self.names(target)),
                         (3, [], ['a.csv', 'report1.csv', 'report[1].csv']))

    def test_wait_finds_a_name_with_brackets(self):
        (self.folder / 'report1.csv').unlink()
        result = file_activity('wait', {'path': str(self.folder / 'report[1].csv'), 'timeoutSeconds': 1}, None)
        self.assertEqual(Path(result['path']).name, 'report[1].csv')


class Masking(unittest.TestCase):
    config = {'maskMode': 'mask', 'detectors': 'email,card'}

    def test_long_text_is_masked(self):
        text = 'x ' * (2 * 1024 * 1024 + 10) + f'jane@example.com {CARD}'
        result = mask_payload(self.config, {'text': text})
        self.assertEqual(result['report']['byDetector'], {'card': 1, 'email': 1})
        self.assertNotIn(CARD, result['payload']['text'])

    def test_numbers_and_bytes_are_masked(self):
        result = mask_payload(self.config, {'a': int(CARD), 'b': f'card {CARD}'.encode(), 'c': Decimal(CARD), 'd': 42, 'e': True})
        payload = result['payload']
        self.assertEqual((payload['a'], payload['b'], payload['c']), ('*' * 12 + '1111', b'card ' + b'*' * 12 + b'1111', '*' * 12 + '1111'))
        self.assertEqual((payload['d'], payload['e'], result['report']['total']), (42, True, 3))

    def test_binary_content_is_kept_and_reported(self):
        picture = b'\x89PNG\xff\xfe\x00'
        result = mask_payload(self.config, {'image': picture})
        self.assertEqual((result['payload']['image'], result['report']['binaryNotChecked']), (picture, 1))

    def test_many_matches_stay_fast_and_in_order(self):
        import time
        started = time.perf_counter()
        result = mask_payload({'maskMode': 'redact', 'redactionText': '#', 'detectors': 'email,card'},
                              ' '.join(f'u{n}@example.com {CARD}' for n in range(20000)))
        self.assertEqual(result['payload'], ' '.join(['# #'] * 20000))
        self.assertLess(time.perf_counter() - started, 10)


class Excel(unittest.TestCase):
    def workbook(self, dimension, rows=(('id', 'name'), (1, 'a'), (2, 'b'))):
        from openpyxl import Workbook
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.save(folder / 'plain.xlsx')
        with zipfile.ZipFile(folder / 'plain.xlsx') as source, zipfile.ZipFile(folder / 'out.xlsx', 'w') as target:
            for item in source.namelist():
                data = source.read(item)
                if item.endswith('sheet1.xml') and dimension is not None:
                    data = re.sub(rb'<dimension[^>]*/>', dimension, data)
                target.writestr(item, data)
        return str(folder / 'out.xlsx')

    def test_a_wrong_stated_size_loses_nothing(self):
        wanted = read_excel({'filePath': self.workbook(None)})['sheets'][0]
        self.assertEqual(wanted['rows'], [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}])
        for dimension in (b'<dimension ref="A1"/>', b''):
            with self.subTest(dimension=dimension):
                self.assertEqual(read_excel({'filePath': self.workbook(dimension)})['sheets'][0], wanted)

    def test_a_cell_beyond_the_header_is_kept(self):
        rows = (('id', 'name'), (1,), (2, 'b', 'extra'))
        plain = read_excel({'filePath': self.workbook(None, rows)})['sheets'][0]
        sheet = read_excel({'filePath': self.workbook(b'', rows)})['sheets'][0]
        self.assertEqual(sheet, plain)
        self.assertEqual((sheet['columnCount'], list(sheet['rows'][1].values())), (3, [2, 'b', 'extra']))


class Others(unittest.TestCase):
    def test_loop_position_is_known_inside_with(self):
        template = '{{#each items}}{{#with a}}{{@index}}{{b}}{{/with}}{{/each}}'
        result = render_template({'template': template}, {'items': [{'a': {'b': 'x'}}, {'a': {'b': 'y'}}]})
        self.assertIn('0x1y', str(result))

    def test_a_csv_that_is_not_utf8_says_what_to_do(self):
        with self.assertRaisesRegex(ValueError, 'CSV UTF-8'):
            read_table('names.csv', 'Key,Value\na,Zürich\n'.encode('cp1252'))


if __name__ == '__main__':
    unittest.main()
