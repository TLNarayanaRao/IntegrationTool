"""Read and write Excel workbooks with the same contract in each execution mode."""

import base64
import io
import json
import math
import os
import re
import tempfile
from contextlib import closing, nullcontext
from datetime import date as date_type, datetime as datetime_type, time as time_type, timezone as tz
from decimal import Decimal
from itertools import islice
from pathlib import Path

from .json_exact import dumps_exact, scalar_text


def _enabled(cfg, key):
    value = cfg.get(key)
    if value is None or value == '': return True  # a cleared field has the default
    return value if isinstance(value, bool) else str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _headers(values):
    return [str(value if value is not None else '').strip() or f'column{index}'
            for index, value in enumerate(values, 1)]


def _column_paths(name, headers, nested):
    # A cell cannot also be the parent of a different column. Detect both
    # insertion orders before reading any data, including header-only sheets.
    tree, paths = {}, []
    for column, header in enumerate(headers, 1):
        parts = tuple(part.strip() for part in header.split('.')) if nested else (header,)
        if not all(parts):
            raise ValueError(f'Worksheet {name!r} column {column}: empty path segment in {header!r}')
        node = tree
        for part in parts:
            if None in node:
                break
            node = node.setdefault(part, {})
        if node:
            while None not in node:
                node = next(iter(node.values()))
            raise ValueError(f'Worksheet {name!r}: column {column} ({header!r}) conflicts with column {node[None]}')
        node[None] = column
        paths.append(parts)
    return paths


def _row_setting(cfg, key, default, minimum):
    value = cfg.get(key)
    if value in (None, ''):
        return default
    if (isinstance(value, bool) or not isinstance(value, (str, int, float))
            or isinstance(value, float) and not value.is_integer()
            or isinstance(value, str) and not value.strip().isdecimal()
            or int(value) < minimum):
        raise ValueError(f'{key} must be a whole number of at least {minimum}')
    return int(value)


def _xls_values(xlrd, book, cells):
    # xlrd reports dates as serial numbers, whole numbers as floats and
    # booleans as 0/1. Return the same types openpyxl returns for .xlsx.
    values = []
    for cell in cells:
        value = cell.value
        if cell.ctype == xlrd.XL_CELL_DATE:
            try: value = xlrd.xldate_as_datetime(value, book.datemode)
            except (ValueError, OverflowError, xlrd.xldate.XLDateError): pass
        elif cell.ctype == xlrd.XL_CELL_NUMBER and isinstance(value, float) and value.is_integer():
            value = int(value)
        elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
            value = bool(value)
        elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
            value = None
        elif cell.ctype == xlrd.XL_CELL_ERROR:
            value = xlrd.error_text_from_code.get(value, '#ERROR')
        values.append(value)
    return values


def _sheet_result(name, index, headers, source, maximum, nested, skip_blank, empty_values):
    paths = _column_paths(name, headers, nested)
    rows = []
    for values in source:
        if skip_blank and all(value in empty_values for value in values):
            continue
        row = {}
        for parts, value in zip(paths, values):
            target = row
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = value
        rows.append(row)
        if maximum and len(rows) >= maximum:
            break
    return {'name': name, 'index': index, 'rowCount': len(rows), 'columnCount': len(headers),
            'headers': headers, 'rows': rows}


def _full_width(header, source, maximum, skip_blank):
    """The header and the wanted rows, all as wide as the widest of them."""
    rows = []
    for values in source:
        if skip_blank and all(value is None for value in values):
            continue
        rows.append(values)
        if maximum and len(rows) >= maximum:
            break
    width = max([len(header), *map(len, rows)])
    return (*header, *(None,) * (width - len(header))), (
        values if len(values) == width else (*values, *(None,) * (width - len(values))) for values in rows)


def read_excel(cfg: dict) -> dict:
    location = str(cfg.get('filePath') or cfg.get('path') or '').strip()
    if not location:
        raise ValueError('The Excel workbook path is empty. Set File path, or check the property or mapping that supplies it')
    path = Path(location).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f'Excel workbook not found: {path}')
    requested = str(cfg.get('sheetName') or '').strip()
    header = _row_setting(cfg, 'headerRow', 1, 1)
    start = max(header + 1, _row_setting(cfg, 'startRow', header + 1, 1))
    maximum = _row_setting(cfg, 'maximumRows', 0, 0)
    nested, skip_blank = _enabled(cfg, 'nestedHeaders'), _enabled(cfg, 'skipBlankRows')
    sheets = []
    if path.suffix.lower() == '.xls':
        try:
            import xlrd
        except ImportError as error:
            raise RuntimeError('Legacy .xls workbooks require xlrd') from error
        try:
            book = xlrd.open_workbook(path, on_demand=True)
        except xlrd.XLRDError as error:
            raise ValueError(f'{path.name} is not a readable .xls workbook: {error}') from None
        with book:
            names = book.sheet_names()
            for name in [requested] if requested else names:
                if name not in names:
                    raise ValueError(f'Worksheet {name!r} does not exist')
                sheet = book.sheet_by_name(name)
                headers = _headers(sheet.row_values(header - 1) if header <= sheet.nrows else [''] * sheet.ncols)
                source = (_xls_values(xlrd, book, sheet.row(index)) for index in range(start - 1, sheet.nrows))
                sheets.append(_sheet_result(name, names.index(name), headers, source, maximum, nested, skip_blank, (None, '')))
    else:
        try:
            from openpyxl import load_workbook
            from openpyxl.utils.exceptions import InvalidFileException
        except ImportError as error:
            raise RuntimeError('Excel workbooks require openpyxl') from error
        from zipfile import BadZipFile
        try:
            book = load_workbook(path, read_only=True, data_only=_enabled(cfg, 'dataOnly'))
        except (BadZipFile, InvalidFileException, KeyError) as error:
            # A CSV or other file renamed to .xlsx is not an Office Open XML package.
            raise ValueError(f'{path.name} is not a readable .xlsx/.xlsm workbook: {error}') from None
        with closing(book):
            names = book.sheetnames
            for name in [requested] if requested else names:
                if name not in names:
                    raise ValueError(f'Worksheet {name!r} does not exist')
                sheet = book[name]
                # The size a file states about itself can be wrong; read the cells that are there.
                sheet.reset_dimensions()
                source = sheet.iter_rows(min_row=header, values_only=True)
                with closing(source) if hasattr(source, 'close') else nullcontext():
                    first = next(source, ())
                    first, data = _full_width(first, islice(source, start - header - 1, None), maximum, skip_blank)
                    headers = _headers(first)
                    sheets.append(_sheet_result(name, names.index(name), headers, data, maximum, nested, skip_blank, (None,)))
    return {'workbook': {'fileName': path.name, 'sheetCount': len(sheets), 'sheets': sheets}, 'sheets': sheets}


# ------------------------------------------------------------------- write
_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')
_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_ISO_DATETIME = re.compile(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?$')
_SHEET_NAME_INVALID = re.compile(r'[\[\]:*?/\\]')
MAX_ROWS, MAX_COLUMNS, MAX_CELL_CHARACTERS, EXACT_DIGITS = 1048576, 16384, 32767, 15


def _flatten(record, prefix, row, nested):
    for key, value in record.items():
        name = f'{prefix}{key}'
        if nested and isinstance(value, dict) and value:
            _flatten(value, f'{name}.', row, nested)
        else:
            row[name] = value


def _columns(value):
    if value in (None, '', []):
        return None
    items = value if isinstance(value, list) else str(value).split(',')
    names = [str(item).strip() for item in items if str(item).strip()]
    if len(set(names)) != len(names):
        raise ValueError('Column order contains duplicate names')
    return names or None


def _excel_value(value, typed_dates):
    """Return (cell value, number format, force text) for one JSON value."""
    if value is None:
        return None, None, False
    if isinstance(value, bool):
        return value, None, False
    if isinstance(value, (int, Decimal)) or isinstance(value, float):
        if isinstance(value, float) and not math.isfinite(value) or isinstance(value, Decimal) and not value.is_finite():
            raise ValueError('Excel cells cannot store NaN or infinite numbers')
        digits = len(Decimal(value).normalize().as_tuple().digits) if not isinstance(value, float) else 0
        if digits > EXACT_DIGITS:
            # Excel keeps 15 significant digits; preserve every digit as text instead.
            return format(value, 'f') if isinstance(value, Decimal) else str(value), '@', True
        return value, None, False
    if isinstance(value, datetime_type):
        if value.tzinfo is not None:
            value = value.astimezone(tz.utc).replace(tzinfo=None)
        return value, 'yyyy-mm-dd hh:mm:ss', False
    if isinstance(value, date_type):
        return value, 'yyyy-mm-dd', False
    if isinstance(value, time_type):
        return value, 'hh:mm:ss', False
    if isinstance(value, (list, dict)):
        value = dumps_exact(value, ensure_ascii=False, separators=(',', ':'), default=str)
    text = value if isinstance(value, str) else scalar_text(value) or str(value)
    if typed_dates and len(text) <= 35:
        try:
            if _ISO_DATE.match(text):
                return date_type.fromisoformat(text), 'yyyy-mm-dd', False
            if _ISO_DATETIME.match(text):
                return _excel_value(datetime_type.fromisoformat(text.replace('Z', '+00:00')), False)
        except ValueError:
            pass  # Not a real calendar date: keep the original text.
    return text, None, True


def _sheet_specs(cfg, records):
    sheets = cfg.get('sheets')
    if sheets not in (None, '', []):
        if not isinstance(sheets, list) or not all(isinstance(sheet, dict) for sheet in sheets):
            raise ValueError('sheets must be a list of {name, records, columns} objects')
        return [(str(sheet.get('name') or f'Sheet{index}'), sheet.get('records') or [], _columns(sheet.get('columns')))
                for index, sheet in enumerate(sheets, 1)]
    return [(str(cfg.get('sheetName') or 'Sheet1'), records if records is not None else [], _columns(cfg.get('columns')))]


def write_excel(cfg: dict, records=None) -> dict:
    """Write records to an .xlsx workbook that Read Excel Workbook can read back."""
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    except ImportError as error:
        raise RuntimeError('Excel workbooks require openpyxl') from error
    header = _enabled(cfg, 'includeHeader')
    nested, typed_dates = _enabled(cfg, 'flattenNested'), _enabled(cfg, 'typedDates')
    mode = str(cfg.get('outputMode') or 'base64').strip().lower()
    if mode not in ('base64', 'file'):
        raise ValueError('outputMode must be base64 or file')
    specs = _sheet_specs(cfg, records)
    if not specs:
        raise ValueError('Add at least one worksheet')
    names, summary, prepared = set(), [], []
    for name, rows, order in specs:
        name = name.strip()
        if not name or len(name) > 31 or _SHEET_NAME_INVALID.search(name) or name.startswith("'") or name.endswith("'"):
            raise ValueError(f'Invalid worksheet name {name!r}: use 1-31 characters without [ ] : * ? / \\')
        if name.casefold() in names:
            raise ValueError(f'Duplicate worksheet name {name!r}')
        names.add(name.casefold())
        if not isinstance(rows, list):
            raise ValueError(f'Worksheet {name!r}: records must be a list of objects')
        flat = []
        for index, record in enumerate(rows, 1):
            if not isinstance(record, dict):
                raise ValueError(f'Worksheet {name!r} record {index} must be an object')
            row = {}
            _flatten(record, '', row, nested)
            flat.append(row)
        headers = order or list(dict.fromkeys(key for row in flat for key in row))
        if len(headers) > MAX_COLUMNS or len(flat) + int(header) > MAX_ROWS:
            raise ValueError(f'Worksheet {name!r} exceeds the Excel row or column limit')
        def convert(value, row_number, column_number):
            value, number_format, text = _excel_value(value, typed_dates)
            if isinstance(value, str):
                if len(value) > MAX_CELL_CHARACTERS:
                    raise ValueError(f'Worksheet {name!r} row {row_number} column {column_number}: text exceeds 32767 characters')
                if ILLEGAL_CHARACTERS_RE.search(value):
                    raise ValueError(f'Worksheet {name!r} row {row_number} column {column_number}: text contains control characters Excel cannot store')
            return value, number_format, text
        # Convert and validate every worksheet before any is written: a failure
        # while openpyxl streams a write-only sheet leaves its XML writer open.
        converted = [[convert(str(title), 1, column) for column, title in enumerate(headers, 1)]] if header else []
        converted += [[convert(row.get(key), row_index + 1 + int(header), column) for column, key in enumerate(headers, 1)]
                      for row_index, row in enumerate(flat)]
        prepared.append((name, converted))
        summary.append({'name': name, 'rowCount': len(flat), 'columnCount': len(headers), 'headers': headers})
    workbook = Workbook(write_only=True)
    for name, converted in prepared:
        sheet = workbook.create_sheet(name)

        def cell(value, number_format, text):
            item = WriteOnlyCell(sheet, value=value)
            if text and value is not None:
                # Text is never a formula: =, +, -, @ stay literal characters.
                item.data_type = 's'
                if value.startswith(_FORMULA_PREFIXES):
                    item.quotePrefix = True
            if number_format:
                item.number_format = number_format
            return item
        for row in converted:
            sheet.append([cell(*item) for item in row])
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    result = {'sheetCount': len(summary), 'sheets': summary, 'sizeBytes': len(data)}
    if mode == 'base64':
        limit = _row_setting(cfg, 'maxOutputBytes', 50 * 1024 * 1024, 1)
        if len(data) > limit:
            raise ValueError('The workbook exceeds the configured output size limit')
        return {**result, 'contentBase64': base64.b64encode(data).decode('ascii')}
    target = Path(str(cfg.get('filePath') or '')).expanduser()
    if not str(cfg.get('filePath') or '').strip() or target.suffix.lower() != '.xlsx':
        raise ValueError('File output needs a filePath ending in .xlsx')
    if not target.parent.is_dir():
        raise FileNotFoundError(f'Output folder does not exist: {target.parent}')
    overwrite = str(cfg.get('overwrite') if cfg.get('overwrite') is not None else 'false').strip().lower() in ('true', '1', 'yes', 'on')
    if target.exists() and not overwrite:
        raise FileExistsError(f'Workbook already exists: {target.name}')
    handle, temporary = tempfile.mkstemp(prefix='.mina-excel-', suffix='.xlsx', dir=target.parent)
    try:
        with os.fdopen(handle, 'wb') as output:
            output.write(data)
        if overwrite:
            os.replace(temporary, target)
        else:
            try:
                os.link(temporary, target)
            except FileExistsError:
                raise FileExistsError(f'Workbook already exists: {target.name}') from None
            except OSError:
                if target.exists():
                    raise FileExistsError(f'Workbook already exists: {target.name}') from None
                os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return {**result, 'filePath': str(target), 'fileName': target.name}
