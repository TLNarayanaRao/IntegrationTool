"""R13 parse audit: Read Excel Workbook reports unreadable workbooks clearly."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.excel_activity import read_excel, write_excel


class ExcelReadTests(unittest.TestCase):
    def test_non_workbook_files_raise_value_errors(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'orders.xlsx'
            path.write_text('id,name\n1,a\n', encoding='utf-8')
            with self.assertRaises(ValueError) as caught:
                read_excel({'filePath': str(path)})
            self.assertIn('orders.xlsx is not a readable .xlsx/.xlsm workbook', str(caught.exception))

    def test_missing_sheet_and_header_only_workbook(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'book.xlsx'
            write_excel({'outputMode': 'file', 'filePath': str(path), 'columns': 'id,name'}, [])
            sheet = read_excel({'filePath': str(path)})['sheets'][0]
            self.assertEqual((sheet['headers'], sheet['rows']), (['id', 'name'], []))
            with self.assertRaises(ValueError) as caught:
                read_excel({'filePath': str(path), 'sheetName': 'Missing'})
            self.assertEqual(str(caught.exception), "Worksheet 'Missing' does not exist")

    def test_text_values_round_trip_without_losing_leading_zeros(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'book.xlsx'
            write_excel({'outputMode': 'file', 'filePath': str(path)},
                        [{'zip': '00123', 'formula': '=1+1', 'big': 12345678901234567890}])
            row = read_excel({'filePath': str(path)})['sheets'][0]['rows'][0]
            self.assertEqual(row, {'zip': '00123', 'formula': '=1+1', 'big': '12345678901234567890'})


if __name__ == '__main__':
    unittest.main()
