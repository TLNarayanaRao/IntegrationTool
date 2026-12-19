"""Regression tests for the database and SAP activity audit."""
import unittest
from unittest.mock import Mock, patch

from app.sap import SapAdapter
from app.snowflake import execute as snowflake_execute


def _sap_external(**extra):
    return {'mode': 'external', 'client': '800', 'username': 'u', 'password': 'p',
            'applicationServerHost': 'sap', 'systemNumber': '00', **extra}


class SapInvokeRfcBapiTests(unittest.TestCase):
    def test_mapped_import_changing_and_table_parameters_reach_jco(self):
        adapter = SapAdapter()
        # main.tsx gives every new SAP activity payload=${last} (the previous output).
        previous_output = {'rows': [{'ID': 1}], 'rowCount': 1}
        cfg = _sap_external(operation='invoke_rfc_bapi', functionName='BAPI_X', invocationProtocol='Request/Reply',
                            importParameters={'ORDER': '42', 'HEADER': {'TYPE': 'TA'}},
                            changingParameters={'COUNTER': 1}, tableParameters={'ITEMS': [{'POS': '10'}]})
        with patch.object(adapter, '_jco_execute', return_value={'exports': {}}) as call:
            adapter.execute('invoke_rfc_bapi', cfg, previous_output)
        values = call.call_args.args[1]
        self.assertEqual(values['argument.ORDER'], '42')
        self.assertEqual(values['argument.HEADER.TYPE'], 'TA')
        self.assertEqual(values['changing.COUNTER'], 1)
        self.assertEqual(values['tableArg.ITEMS.0.POS'], '10')
        self.assertFalse(any(key.startswith(('argument.rows', 'tableArg.rows', 'argument.rowCount')) for key in values))

    def test_default_idoc_input_mode_does_not_turn_synchronous_calls_into_trfc(self):
        adapter = SapAdapter()
        # The palette default for every SAP activity is idocInputMode=tRFC.
        cases = [('invoke_rfc_bapi', {'functionName': 'BAPI_X', 'invocationProtocol': 'Request/Reply'}, 'srfc'),
                 ('read_table', {'tableName': 'MARA'}, 'srfc'),
                 ('idoc_acknowledgment', {'functionName': 'Z_ACK'}, 'srfc'),
                 ('invoke_rfc_bapi', {'functionName': 'BAPI_X', 'invocationProtocol': 'tRFC'}, 'trfc')]
        for operation, extra, expected in cases:
            with self.subTest(operation=operation, expected=expected):
                cfg = _sap_external(operation=operation, idocInputMode='tRFC', **extra)
                with patch.object(adapter, '_jco_execute', return_value={'tables': {}}) as call:
                    adapter.execute(operation, cfg, {})
                values = call.call_args.args[1]
                self.assertEqual(values['transactionProtocol'], expected)
                self.assertEqual('tid' in values, expected == 'trfc')
        with patch.object(adapter, '_jco_execute', return_value={}) as call:
            adapter.execute('post_idoc', _sap_external(idocType='X', idocInputMode='tRFC'),
                            {'control': {'DOCNUM': '1'}, 'data': [{'SEGNAM': 'E1', 'SDATA': 'A'}]})
        self.assertEqual(call.call_args.args[1]['transactionProtocol'], 'trfc')


class SapReadTableTests(unittest.TestCase):
    def run_read(self, cfg, tables):
        adapter = SapAdapter()
        with patch.object(adapter, '_jco_execute', return_value={'tables': tables}) as call:
            output = adapter.execute('read_table', _sap_external(tableName='MARA', **cfg), {})
        return output, call.call_args.args[1]

    def test_long_where_clause_is_split_into_72_character_option_lines(self):
        clause = ("MATNR = 'MATERIAL WITH SPACES 0001' AND MTART = 'FERT' AND ERSDA >= '20240101' "
                  "AND ERNAM = 'SOMEONE' AND LVORM = ' '")
        _, values = self.run_read({'where': clause}, {})
        lines = [values[key] for key in sorted(k for k in values if k.startswith('readTable.OPTIONS.'))]
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(line) <= 72 for line in lines))
        self.assertEqual(' '.join(lines), clause)
        self.assertIn("'MATERIAL WITH SPACES 0001'", lines[0])

    def test_rows_use_field_offsets_for_blank_or_embedded_delimiters(self):
        fields = [{'FIELDNAME': 'MATNR', 'OFFSET': '000000', 'LENGTH': '000006'},
                  {'FIELDNAME': 'MAKTX', 'OFFSET': '000007', 'LENGTH': '000008'}]
        output, values = self.run_read({'delimiter': '|'}, {'FIELDS': fields, 'DATA': [{'WA': 'M1    |A|B     '}]})
        self.assertEqual(output['rows'], [{'MATNR': 'M1', 'MAKTX': 'A|B'}])
        fixed = [{'FIELDNAME': 'MATNR', 'OFFSET': '000000', 'LENGTH': '000006'},
                 {'FIELDNAME': 'MAKTX', 'OFFSET': '000006', 'LENGTH': '000008'}]
        output, values = self.run_read({'delimiter': ''}, {'FIELDS': fixed, 'DATA': [{'WA': 'M2    TEXT    '}]})
        self.assertEqual(values['argument.DELIMITER'], '')
        self.assertEqual(output['rows'], [{'MATNR': 'M2', 'MAKTX': 'TEXT'}])
        output, _ = self.run_read({}, {'FIELDS': [{'FIELDNAME': 'A'}, {'FIELDNAME': 'B'}], 'DATA': [{'WA': '1|2'}]})
        self.assertEqual(output['rows'], [{'A': '1', 'B': '2'}])


class SnowflakeQueryBindingTests(unittest.TestCase):
    def run_query(self, statement, parameters, prepared=''):
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.description = [('ID',)]
        cursor.fetchmany.return_value = []
        with patch('app.snowflake.connect', return_value=connection):
            snowflake_execute({}, {'operation': 'query', 'statement': statement, 'parameters': parameters,
                                   'preparedParameters': prepared}, {})
        return cursor.execute.call_args.args

    def test_mapped_parameter_object_binds_each_value_to_its_marker(self):
        sql, values = self.run_query('SELECT ID FROM ORDERS WHERE STATUS = ? AND REGION = ?',
                                     {'region': 'EU', 'status': 'OPEN'}, 'status:string, region:string')
        self.assertEqual(sql, 'SELECT ID FROM ORDERS WHERE STATUS = %s AND REGION = %s')
        self.assertEqual(values, ['OPEN', 'EU'])
        sql, values = self.run_query("SELECT ID FROM ORDERS WHERE REGION = :region AND DOC:status = 'x' AND STATUS = :status",
                                     {'status': 'OPEN', 'region': 'EU'})
        self.assertEqual(sql, "SELECT ID FROM ORDERS WHERE REGION = %s AND DOC:status = 'x' AND STATUS = %s")
        self.assertEqual(values, ['EU', 'OPEN'])

    def test_literal_percent_survives_pyformat_binding(self):
        sql, values = self.run_query("SELECT ID FROM ORDERS WHERE NAME LIKE 'A%' AND ID = ?", [7])
        self.assertEqual(sql, "SELECT ID FROM ORDERS WHERE NAME LIKE 'A%%' AND ID = %s")
        self.assertEqual(sql % tuple("'x'" for _ in values), "SELECT ID FROM ORDERS WHERE NAME LIKE 'A%' AND ID = 'x'")
        sql, values = self.run_query("SELECT ID FROM ORDERS WHERE NAME LIKE 'A%'", [])
        self.assertEqual((sql, values), ("SELECT ID FROM ORDERS WHERE NAME LIKE 'A%'", []))


if __name__ == '__main__':
    unittest.main()
