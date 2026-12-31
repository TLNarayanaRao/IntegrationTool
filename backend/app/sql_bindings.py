"""Locate SQL parameter markers while preserving quoted text and comments."""
import re


SQL_BIND_TOKENS = re.compile(
    r"""--[^\r\n]*|/\*.*?\*/|\$(?P<tag>[A-Za-z_][A-Za-z0-9_]*|)\$.*?\$(?P=tag)\$"""
    r"""|\bq'\[.*?\]'|\bq'\{.*?\}'|\bq'\(.*?\)'|\bq'<.*?>'|\bq'(?P<delimiter>[^\s']).*?(?P=delimiter)'"""
    r"""|\bESCAPE\s+'\\'|'(?:''|\\.|[^'])*'|"(?:""|[^"])*"|`(?:``|[^`])*`"""
    r"""|(?<!:):(?P<name>[A-Za-z_][A-Za-z0-9_]*)|(?P<position>(?<!\?)\?(?![|&?]))""",
    re.DOTALL | re.IGNORECASE,
)


def replace_positional(sql, replacement):
    return SQL_BIND_TOKENS.sub(lambda match: replacement() if match.group('position') else match.group(), sql)


_IN_BEFORE = re.compile(r"(?P<negated>\bNOT\s+)?\bIN\s*\((?:[^()]*,)?\s*$", re.IGNORECASE)
_IN_AFTER = re.compile(r"\s*[,)]")


def expand_in_lists(sql, parameters, prepared=None, keep=()):
    """Give every value of a list its own marker: ``id IN (:ids)`` with [1, 2] becomes ``id IN (:ids_1, :ids_2)``.

    A database takes one value per marker, so a list bound to one marker finds nothing, or fails. Lists outside
    IN (...) are left alone, for example PostgreSQL ``= ANY(:ids)``. ``keep`` names parameters that another
    statement uses too. Returns the statement, the parameters and their prepared definitions."""
    named = isinstance(parameters, dict)
    if not named and not isinstance(parameters, (list, tuple)):
        return sql, parameters, prepared
    definitions = prepared if isinstance(prepared, list) else []

    def value_of(item):
        return item.get('value') if not named and isinstance(item, dict) and 'value' in item else item

    if not any(isinstance(value_of(item), (list, tuple)) for item in (parameters.values() if named else parameters)):
        return sql, parameters, prepared
    declared = [item.get('name') for item in definitions if isinstance(item, dict)]
    order = [name for name in declared if name in parameters] + [name for name in parameters if name not in declared] if named else []
    expanded, elsewhere, position, pieces, end = {}, set(keep), -1, [], 0
    for token in SQL_BIND_TOKENS.finditer(sql):
        name = token.group('name')
        if name is not None:
            key = name
            if not named or key not in parameters: continue
        elif token.group('position'):
            position += 1
            key = (order[position] if position < len(order) else None) if named else position
            if key is None or not named and key >= len(parameters): continue
        else:
            continue
        values = value_of(parameters[key])
        before = _IN_BEFORE.search(sql, 0, token.start()) if isinstance(values, (list, tuple)) else None
        if not before or not _IN_AFTER.match(sql, token.end()):
            elsewhere.add(key)
            continue
        if not values and before.group('negated'):
            raise ValueError(f'The list for NOT IN ({token.group()}) is empty. Use a statement without this condition when there are no values')
        if key not in expanded:
            names = []
            for number in range(1, len(values) + 1):
                candidate = f'{key}_{number}'
                while named and (candidate in parameters or any(candidate in used for used in expanded.values())): candidate += '_'
                names.append(candidate)
            expanded[key] = names
        pieces += [sql[end:token.start()], ', '.join(f':{item}' for item in expanded[key]) if name is not None else ', '.join('?' for _ in values)]
        if not values: pieces[-1] = 'NULL'  # IN (NULL) finds nothing
        end = token.end()
    if not expanded:
        return sql, parameters, prepared
    sql = ''.join([*pieces, sql[end:]])
    if named:
        result, types = {}, {item.get('name'): item for item in definitions if isinstance(item, dict)}
        for name in order:
            if name not in expanded or name in elsewhere: result[name] = parameters[name]
            result.update(zip(expanded.get(name, ()), parameters[name] if name in expanded else ()))
        renamed = []
        for item in definitions:
            name = item.get('name') if isinstance(item, dict) else None
            if name not in expanded or name in elsewhere: renamed.append(item)
            renamed += [{**types[name], 'name': part} for part in expanded.get(name, ())]
        return sql, result, renamed if isinstance(prepared, list) else prepared
    result, renamed = [], []
    for index, item in enumerate(parameters):
        count = len(value_of(item)) if index in expanded else 1
        result += [{**item, 'value': part} if isinstance(item, dict) and 'value' in item else part for part in value_of(item)] if index in expanded else [item]
        if index < len(definitions):
            definition = definitions[index]
            renamed += [{**definition, 'name': f"{definition.get('name')}_{number}"} for number in range(1, count + 1)] \
                if index in expanded and isinstance(definition, dict) else [definition]
    return sql, result, renamed if isinstance(prepared, list) else prepared
