"""Bounded Studio-only conversion of a single lookup layer."""
import csv
import io
import json
from itertools import islice


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate lookup key {key!r}')
        result[key] = value
    return result


def checked(table):
    if not isinstance(table, dict) or len(table) > 5000 or any(not k.strip() for k in table):
        raise ValueError('Use a JSON object or up to 5,000 rows with nonblank keys.')
    if len(json.dumps(table, allow_nan=False).encode()) > 4 * 1024 * 1024:
        raise ValueError('Table exceeds the 4 MiB interchange limit.')
    return table


def read_table(filename, content):
    if len(content) > 4 * 1024 * 1024:
        raise ValueError('Choose a file up to 4 MiB.')
    suffix = filename.lower().rsplit('.', 1)[-1]
    if suffix == 'json':
        return checked(json.loads(content.decode('utf-8-sig'), object_pairs_hook=unique))
    if suffix == 'csv':
        try:
            text = content.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ValueError('This CSV file is not UTF-8, so its letters could be read wrong. '
                             'In Excel, save it as "CSV UTF-8 (Comma delimited)", or import the .xlsx file.') from None
        reader = csv.reader(io.StringIO(text, newline=''), strict=True)
        try:
            rows = list(islice(reader, 5002))
        except csv.Error as error:
            raise ValueError(f'CSV line {reader.line_num}: {error}') from None
    elif suffix == 'xlsx':
        from .ai_build_assets import _open_workbook
        book = _open_workbook(content)
        try:
            from .ai_workbook_rules import MAX_LOOKUP_SHEET_ROWS
            sheet = book.worksheets[0]
            # Formatted blank rows below the table do not count; only entries do.
            if (sheet.max_row or 0) > MAX_LOOKUP_SHEET_ROWS or (sheet.max_column or 0) > 3:
                raise ValueError('Use at most 5,000 rows plus headers and three columns.')
            rows = []
            for row in sheet.iter_rows(max_row=MAX_LOOKUP_SHEET_ROWS, max_col=3):
                if all(cell.value is None for cell in row):
                    continue
                if any(cell.data_type in ('f', 'e') for cell in row):
                    raise ValueError('Paste spreadsheet values instead of formulas or error cells.')
                rows.append([cell.value for cell in row])
                if len(rows) > 5001:
                    break
        finally:
            book.close()
    else:
        raise ValueError('Choose an .xlsx, .csv or .json file.')
    if len(rows) > 5001:
        raise ValueError('Too many rows.')
    header = [str(v or '').strip().lower() for v in rows[0]] if rows else []
    typed = header == ['key', 'value', 'type']
    if header[:2] == ['key', 'value']:
        rows = rows[1:]
    if len(rows) > 5000:
        raise ValueError('Too many rows.')
    pairs = []
    for index, row in enumerate(rows, 1):
        if not row or all(x is None for x in row):
            continue
        if not 2 <= len(row) <= 3 or (len(row) == 3 and row[2] and not typed):
            raise ValueError(f'Row {index} requires Key and Value columns.')
        key, value = row[:2]
        key = '' if key is None else str(key)
        kind = str(row[2] or '').lower() if typed and len(row) == 3 else ''
        if kind == 'json-pair':
            key, value = json.loads(key), json.loads(value)
            if not isinstance(key, str):
                raise ValueError('Invalid key')
        elif kind in ('number', 'boolean', 'json'):
            if isinstance(value, str):
                value = json.loads(value.lower() if kind == 'boolean' else value)
            if kind == 'number' and type(value) not in (int, float) or kind == 'boolean' and type(value) is not bool:
                raise ValueError(f'Invalid {kind} at row {index}')
        elif kind not in ('', 'text'):
            raise ValueError(f'Unknown type at row {index}')
        elif value is None or kind == 'text':
            value = '' if value is None else str(value)
        pairs.append((key, value))
    return checked(unique(pairs))


def write_table(fmt, content):
    table = read_table('table.json', content)
    if fmt == 'json':
        return json.dumps(table, ensure_ascii=False, indent=2).encode('utf-8', 'backslashreplace')
    rows = [['Key', 'Value', 'Type']]
    for key, value in table.items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        kind = {str:'text', int:'number', float:'number', bool:'boolean'}.get(type(value), 'json')
        if any(x.lstrip().startswith(('=', '+', '-', '@')) or x.startswith(('\t','\r','\n')) for x in (key, text)):
            key, text, kind = json.dumps(key), json.dumps(value), 'json-pair'
        rows.append([key, text, kind])
    if fmt == 'csv':
        output = io.StringIO(newline='')
        csv.writer(output).writerows(rows)
        return output.getvalue().encode('utf-8-sig')
    if fmt != 'xlsx':
        raise ValueError('Unknown lookup format')
    from openpyxl import Workbook
    output = io.BytesIO()
    book = Workbook()
    for row in rows:
        if any(len(cell) > 32767 for cell in row):
            raise ValueError('Excel cell limit exceeded. Export JSON instead.')
        book.active.append(row)
    book.save(output)
    return output.getvalue()
