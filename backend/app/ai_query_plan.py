"""Bounded SQL planning for named AI Build database steps."""
import re

IDENT = r'[A-Za-z_][A-Za-z0-9_]*'
FIELD = rf'{IDENT}(?:\.{IDENT}){{0,2}}'
AGGREGATES = {'total':'SUM', 'sum':'SUM', 'average':'AVG', 'count':'COUNT', 'minimum':'MIN', 'maximum':'MAX'}
OPS = {'equals':'=', 'is':'=', 'is not':'<>', 'at least':'>=', 'at most':'<=',
       'greater than':'>', 'less than':'<', 'is greater than':'>', 'is less than':'<',
       'is at least':'>=', 'is at most':'<='}


def _list(text):
    return re.split(r'\s*,\s*|\s+and\s+', text.strip(), flags=re.I)


class Catalog:
    """Resolve only identifiers from tables in this statement. Never rewrite values."""
    def __init__(self, tables, fixes):
        self.tables, self.fixes = tables, fixes
        self.sources = {}
        self.aliases = set()
        self.aggregates = {}

    def match(self, value, candidates):
        def key(name):
            return name.casefold().replace('_','')
        choices = [n for n in candidates if n.casefold()==value.casefold()]
        if not choices:
            choices = [n for n in candidates if key(n)==key(value)]
        if len(choices)!=1 or not re.fullmatch(FIELD,choices[0]):
            raise ValueError(f'Unknown or ambiguous database identifier {value}. Check the selected schema and qualify duplicate columns.')
        if choices[0]!=value and self.fixes is not None:
            self.fixes.append(f'Resolved {value} to {choices[0]} using database metadata.')
        return choices[0]

    def table(self, name):
        if self.tables is None:
            return name
        actual = self.match(name,self.tables)
        if actual in self.sources:
            raise ValueError('Use an explicit SQL query with aliases for self joins.')
        self.sources[actual] = [c for c in self.tables[actual] if re.fullmatch(IDENT,c)]
        return actual

    def column(self, name, allow_alias=False):
        if self.tables is None or (allow_alias and name in self.aliases):
            return name
        prefix, _, column = name.rpartition('.')
        if prefix:
            table = self.match(prefix,self.sources)
            return table+'.'+self.match(column,self.sources[table])
        return self.match(name,[c for columns in self.sources.values() for c in columns])


def _projection(text, catalog):
    rank = re.fullmatch(rf'(row number|rank|dense rank) by ({FIELD})(?: (asc|desc|ascending|descending))?'
                        rf'(?: per ({FIELD}))? as ({IDENT})',text,re.I)
    if rank:
        fn = rank[1].upper().replace(' ','_')
        partition = f'PARTITION BY {catalog.column(rank[4])} ' if rank[4] else ''
        direction = 'DESC' if (rank[3] or '').lower().startswith('desc') else 'ASC'
        catalog.aliases.add(rank[5])
        return f'{fn}() OVER ({partition}ORDER BY {catalog.column(rank[2])} {direction}) AS {rank[5]}'
    case = re.fullmatch(rf'if (.+?) then ({FIELD}) else ({FIELD}) as ({IDENT})',text,re.I)
    if case:
        catalog.aliases.add(case[4])
        return (f'CASE WHEN {_predicate(case[1],catalog)} THEN {catalog.column(case[2])} '
                f'ELSE {catalog.column(case[3])} END AS {case[4]}')
    agg = re.fullmatch(rf'({"|".join(AGGREGATES)}) (?:of )?({FIELD}|rows)(?: as ({IDENT}))?', text, re.I)
    if agg:
        op = AGGREGATES[agg[1].lower()]
        field = '*' if op == 'COUNT' and agg[2].lower() == 'rows' else catalog.column(agg[2])
        alias = agg[3] or agg[1].lower()
        catalog.aliases.add(alias)
        catalog.aggregates[alias.casefold()] = f'{op}({field})'
        return f'{op}({field}) AS {alias}'
    if not re.fullmatch(rf'{FIELD}(?: as {IDENT})?', text, re.I):
        raise ValueError('Choose named columns or an aggregate such as total of amount as revenue.')
    parts = text.split()
    if len(parts)>1:
        catalog.aliases.add(parts[-1])
    return catalog.column(parts[0]) + text[len(parts[0]):]


def _predicate(text, catalog, having=False):
    match = re.fullmatch(rf'({FIELD})\s*({"|".join(sorted(OPS,key=len,reverse=True))}|>=|<=|<>|!=|=|>|<)\s*'
                         rf'(?:request\.|:|input\.)({IDENT})', text, re.I)
    if not match:
        raise ValueError('Compare a column to a request field, for example orders.sku equals request.sku.')
    aggregate = catalog.aggregates.get(match[1].casefold()) if having else None
    return f'{aggregate or catalog.column(match[1],having)} {OPS.get(match[2].lower(),match[2])} :{match[3]}'


def _filter(text, catalog, having):
    """Keep disjunctions in read filters only. Respect SQL AND precedence."""
    groups = []
    for group in re.split(r'\s+or\s+',text,flags=re.I):
        terms = []
        for term in _list(group):
            null = re.fullmatch(rf'({FIELD}) is (not )?null',term,re.I)
            if null:
                column = catalog.aggregates.get(null[1].casefold()) if having else None
                terms.append((column or catalog.column(null[1]))+(' IS NOT NULL' if null[2] else ' IS NULL'))
            else:
                terms.append(_predicate(term,catalog,having))
        groups.append(' AND '.join(terms))
    return ' OR '.join(f'({g})' for g in groups) if len(groups)>1 else groups[0]


def query_plan(action, tables=None, fixes=None):
    """Keep values out of SQL. Only generate writes from explicit, bounded forms."""
    if not re.match(r'^(?:select|with|find|fetch|retrieve|insert into|update|delete from)\b', action, re.I):
        return None
    if len(action) > 8192 or re.search(r";|--|/\*|['$]|[\x00-\x08]", action):
        raise ValueError('Use one SQL statement and named request bindings instead of inline literals.')
    catalog = Catalog(tables,fixes)
    if re.match(r'(?:select|with)\s', action, re.I):
        if tables is not None:
            raise ValueError('Use Find for schema-aware queries. Clear database discovery to supply explicit SELECT or WITH SQL.')
        if re.search(r'\b(?:into|update|delete|insert|drop|alter|execute|merge|create|truncate|replace|call|attach|detach|pragma)\b', action, re.I):
            raise ValueError('Use a read-only SELECT or WITH query. Specify writes separately.')
        if not re.search(r'\bselect\b',action,re.I):
            raise ValueError('A common table expression needs a SELECT result.')
        return 'SELECT', action
    insert = re.fullmatch(rf'insert into ({FIELD}) (?:fields |columns )?(.+)', action, re.I)
    if insert:
        names = _list(insert[2])
        if len(set(names)) != len(names) or not all(re.fullmatch(IDENT, n) for n in names):
            raise ValueError('List unique INSERT column names matching request fields.')
        table = catalog.table(insert[1])
        columns = [catalog.column(n) for n in names]
        if len(set(c.lower() for c in columns))!=len(columns):
            raise ValueError('Duplicate INSERT column.')
        return 'INSERT', f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({", ".join(":"+n for n in names)})'
    write = re.fullmatch(rf'(?:update ({FIELD}) set (.+?)|delete from ({FIELD})) where (.+)',action,re.I)
    if write:
        table = catalog.table(write[3] or write[1])
        where = [_predicate(x,catalog) for x in _list(write[4])]
        if any(' = ' not in clause for clause in where):
            raise ValueError('Generated writes require equality predicates on request keys.')
        if write[3]:
            return 'DELETE', f'DELETE FROM {table} WHERE ' + ' AND '.join(where)
        changes = [_predicate(x,catalog) for x in _list(write[2])]
        if len({c.split()[0].lower() for c in changes})!=len(changes):
            raise ValueError('Assign each updated column only once.')
        if any(' = ' not in clause for clause in changes):
            raise ValueError('Assign each updated column to a request field.')
        return 'UPDATE', f'UPDATE {table} SET ' + ', '.join(changes) + ' WHERE ' + ' AND '.join(where)
    select = re.fullmatch(rf'(?:find|fetch|retrieve) (.+?) from ({FIELD})(.*)',action,re.I)
    if not select:
        raise ValueError('Provide a SELECT or a structured query. UPDATE and DELETE need a WHERE key.')
    sources = ' FROM ' + catalog.table(select[2])
    tail = select[3]
    while join := re.match(rf' (left join|inner join|join) ({FIELD}) on ({FIELD})\s*(?:=|equals)\s*({FIELD})(?= |$)',tail,re.I):
        table = catalog.table(join[2])
        sources += f' {join[1].upper()} {table} ON {catalog.column(join[3])} = {catalog.column(join[4])}'
        tail = tail[join.end():]
    distinct = select[1].lower().startswith('distinct ')
    fields = _list(select[1][9:] if distinct else select[1])
    projections = [_projection(x,catalog) for x in fields]
    sql = ('SELECT DISTINCT ' if distinct else 'SELECT ') + ', '.join(projections) + sources
    dimensions = [x.split()[0] for x in projections if re.fullmatch(rf'{FIELD}(?: as {IDENT})?',x,re.I)]
    for clause in ('where','group by','having','order by','limit'):
        found = re.match(rf' {clause} (.+?)(?= (?:group by|having|order by|limit) |$)',tail,re.I)
        if clause=='group by' and not found and catalog.aggregates and dimensions:
            # Infer only plain projected dimensions. Never change an explicit grouping.
            grouping = ', '.join(dict.fromkeys(dimensions))
            sql += ' GROUP BY '+grouping
            if fixes is not None:
                fixes.append('Added missing GROUP BY '+grouping+' for the aggregate projection.')
        if not found:
            continue
        tail = tail[found.end():]
        fields = _list(found[1])
        if clause in ('where','having'):
            fragment = _filter(found[1],catalog,clause=='having')
        elif clause == 'limit':
            if not re.fullmatch('[1-9][0-9]{0,3}',found[1]):
                raise ValueError('Choose a limit between 1 and 9999.')
            fragment = found[1]
        else:
            suffix = r'(?: (?:asc|desc|ascending|descending))?' if clause == 'order by' else ''
            if not all(re.fullmatch(FIELD+suffix,x,re.I) for x in fields):
                raise ValueError(f'Use column names for {clause}.')
            fragment = ', '.join(catalog.column(x.split()[0],clause=='order by') +
                                 re.sub(r' (asc|desc)ending$',r' \1',x[len(x.split()[0]):],flags=re.I) for x in fields)
        sql += ' ' + clause.upper() + ' ' + fragment
    if tail:
        raise ValueError('Unrecognized query clause. Check JOIN, WHERE, GROUP BY, HAVING, ORDER BY and LIMIT order.')
    return 'SELECT',sql
