"""Read Excel workbooks with the same output contract in each execution mode."""

from contextlib import closing, nullcontext
from itertools import islice
from pathlib import Path


def _enabled(cfg, key):
    value = cfg.get(key, True)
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


def read_excel(cfg: dict) -> dict:
    path = Path(str(cfg.get('filePath') or cfg.get('path') or '')).expanduser()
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
        with xlrd.open_workbook(path, on_demand=True) as book:
            names = book.sheet_names()
            for name in [requested] if requested else names:
                sheet = book.sheet_by_name(name)
                headers = _headers(sheet.row_values(header - 1) if header <= sheet.nrows else [''] * sheet.ncols)
                source = (sheet.row_values(index) for index in range(start - 1, sheet.nrows))
                sheets.append(_sheet_result(name, names.index(name), headers, source, maximum, nested, skip_blank, (None, '')))
    else:
        try:
            from openpyxl import load_workbook
        except ImportError as error:
            raise RuntimeError('Excel workbooks require openpyxl') from error
        with closing(load_workbook(path, read_only=True, data_only=_enabled(cfg, 'dataOnly'))) as book:
            names = book.sheetnames
            for name in [requested] if requested else names:
                if name not in names:
                    raise ValueError(f'Worksheet {name!r} does not exist')
                sheet = book[name]
                source = sheet.iter_rows(min_row=header, values_only=True)
                with closing(source) if hasattr(source, 'close') else nullcontext():
                    headers = _headers(next(source, ()))
                    data = islice(source, start - header - 1, None)
                    sheets.append(_sheet_result(name, names.index(name), headers, data, maximum, nested, skip_blank, (None,)))
    return {'workbook': {'fileName': path.name, 'sheetCount': len(sheets), 'sheets': sheets}, 'sheets': sheets}
