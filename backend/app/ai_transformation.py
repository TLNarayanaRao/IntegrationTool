"""Transformation intent for plain-English AI Build requirements.

``detect`` recognizes that a requirement asks for a transformation ("map",
"mapping", "transform", "convert", "translate", "into the target structure" ...)
and whether it names the document that defines it (an Excel sheet or a schema).
``file_context`` binds an understanding to the attached design files, so the
mapping workbook and schemas drive the generated Transformation stage.
"""
from __future__ import annotations

import copy
import re
from typing import Any

_VERBS = (r're-?map(?:s|ped|ping)?|map(?:s|ped|pings?)?|transform(?:s|ed|ing|ations?)?|convert(?:s|ed|ing)?|conversions?|'
          r'translat(?:e|es|ed|ing|ions?)|re-?shap(?:e|es|ed|ing)|re-?structur(?:e|es|ed|ing)|re-?format(?:s|ted|ting)?|'
          r're-?arrang(?:e|es|ed|ing)|normali[sz](?:e|es|ed|ing|ation)|harmoni[sz](?:e|es|ed|ing|ation)|'
          r'canonicali[sz](?:e|es|ed|ing|ation)|xslt|datacompose')
_SHAPE = r'(?:structures?|formats?|schemas?|layouts?|models?|shapes?|contracts?|definitions?)'
_ROLE = r'(?:target|destination|output|outbound|canonical|required|expected|desired|new|different|common|standard)'
KEYWORD = re.compile(
    rf'\b(?:{_VERBS})\b'
    rf'|\b(?:in|into|to|as|per|match|matches|matching|follow|follows|following)\s+(?:the\s+|a\s+|an\s+|our\s+|their\s+|its\s+)?{_ROLE}\s+(?:\w+\s+)?{_SHAPE}\b'
    rf'|\b(?:chang|adapt|modif|align|adjust)\w*\s+(?:\w+\s+){{0,4}}{_SHAPE}\b'
    r'|\bturn(?:s|ed|ing)?\s+(?:\w+\s+){1,5}into\b')
# "site map", "conversion rate" and similar phrases are not transformations.
_NOT_BEFORE = re.compile(r"(?:\b(?:no|not|never|without|don'?t|skip|avoid)\s+(?:any\s+|the\s+|do\s+|need\s+|a\s+|field\s+|data\s+){0,3}|"
                         r'\b(?:site|road|heat|mind|street|google|bing|tile)[ -]?)$')
_NOT_AFTER = re.compile(r'\s+(?:rates?|funnel|tracking|api|service|server|team|project|program(?:me)?)\b')
_FORMAT_ONLY = re.compile(
    r'\bconver(?:t|ts|ted|ting|sion)\b[^.;\n]{0,40}?\b(?:to|into|as)\s+(?:a\s+|an\s+)?(?:json|xml|csv|avro|edi|text|pdf|base64|utf-?8)\b')

_BOOK = r'(?:excel(?:\s+(?:work\s?)?(?:sheets?|books?|files?|documents?|templates?|mappings?))*|xlsx(?:\s+files?)?|[\w.-]+\.xlsx|work\s?books?|spread\s?sheets?|work\s?sheets?)'
_XSD = r'(?:(?:xsd|xml|json)\s+(?:schemas?|files?|contracts?)|xsds?|[\w.-]+\.(?:xsd|schema)|schemas?)'
_FILE = r'(?:design\s+files?|(?:mapping|design)\s+(?:documents?|files?|sheets?|specs?|specifications?)|(?:attached|uploaded)\s+(?:files?|documents?|sheets?))'
_ARTICLE = r'(?:(?:the|a|an|our|this|that|my)\s+)?(?:(?:attached|provided|given|uploaded|supplied|enclosed|following|below|above|mapping|target|design)\s+){0,3}'
_STATED = r'(?:(?:which\s+|that\s+)?(?:is\s+|are\s+)?(?:provided|given|defined|described|specified|mentioned|shown|listed|attached|documented|available|present|kept|stored|written)\s+|(?:is|are)\s+)?'
DOCUMENT = re.compile(
    # "... target structure provided in excel sheet", "field mapping in the attached workbook"
    rf'\b(?:structures?|formats?|layouts?|schemas?|mappings?|rules?|specs?|specifications?|definitions?|templates?|columns?)\s+{_STATED}'
    rf'(?:in|on|by|from|as\s+per|per|with|inside|within|using|through|via)\s+{_ARTICLE}(?P<a>{_BOOK}|{_XSD}|{_FILE})\b'
    # "according to the excel sheet", "using the mapping workbook"
    rf'|\b(?:according\s+to|as\s+per|per|based\s+on|using|following|follow|with\s+the\s+help\s+of|by\s+using|refer(?:ring)?\s+to|defined\s+(?:in|by)|'
    rf'described\s+in|specified\s+in|given\s+in|provided\s+in)\s+{_ARTICLE}(?P<b>{_BOOK}|{_XSD}|{_FILE})\b'
    # "the attached excel", "the mapping spreadsheet"
    rf'|\b(?:attached|uploaded|enclosed|mapping)\s+(?P<c>{_BOOK}|{_XSD}|files?|documents?)\b')
QUESTION_ID = 'mapping-files'


def detect(text: str) -> tuple[dict | None, list[tuple[int, int]]]:
    """Return the transformation request in lower-cased text, and the spans naming its mapping document."""
    found, format_only, spans, document = None, None, [], None
    for sentence in re.finditer(r'(?:[^.;!?\n]|[.](?=\w))+', text):
        chunk, offset = sentence[0], sentence.start()
        first = None
        for match in KEYWORD.finditer(chunk):
            if _NOT_BEFORE.search(chunk[:match.start()]) or _NOT_AFTER.match(chunk[match.end():]):
                continue
            first = match
            break
        if first is None:
            continue
        conversion = _FORMAT_ONLY.search(chunk)
        named = list(DOCUMENT.finditer(chunk))
        for match in named:
            group = next(key for key in 'abc' if match[key])
            spans.append((offset + match.start(group), offset + match.end(group)))
            if document != 'workbook':
                document = 'workbook' if re.fullmatch(_BOOK, match[group]) else 'schema' if re.fullmatch(_XSD, match[group]) else 'file'
        if conversion and not named and first.start() >= conversion.start():
            format_only = format_only or first[0]
        else:
            found = found or first[0]
    keyword = found or format_only
    if not keyword:
        return None, []
    return {'requested': True, 'keyword': keyword, 'formatOnly': not found, 'document': document}, spans


def blank(text: str, spans: list[tuple[int, int]]) -> str:
    """Blank spans without moving any other position."""
    for start, end in spans:
        text = text[:start] + ' ' * (end - start) + text[end:]
    return text


def without_document_clause(text: str, spans: list[tuple[int, int]]) -> str:
    """Drop "map orders to sales orders using the attached sheet": it names documents, not fields."""
    for start, end in spans:
        begin = max((m.end() for m in re.finditer(r'[.;!?](?:\s|$)|\n', text[:start])), default=0)
        clause = text[begin:start]
        if not re.search(r'->|,|\bfields?\b', clause):
            text = blank(text, [(begin, end)])
    return text


def has_mapping_step(proposal: dict) -> bool:
    kinds = {'mapper', 'native_map', 'transform', 'ai_transform', 'datacompose', 'data_compose', 'xslt'}
    return any(activity.get('type') in kinds or activity.get('config', {}).get('operation') in ('xslt', 'transform_xml')
               for task in (proposal.get('project') or {}).get('tasks') or [] for activity in task.get('activities') or [])


def _prepare(assets, roles, project_id):
    from .ai_build_assets import prepare_assets
    from .models import AIBuildFileRoles
    from .store import get_project, project_dir

    saved = get_project(project_id) if project_id else None

    def load(file_roles):
        return prepare_assets('', assets, saved.schemas if saved else (), project_dir(saved.id) if saved else None, file_roles=file_roles)
    only_books = bool(assets) and all(asset.name.lower().endswith('.xlsx') for asset in assets)
    if only_books and not (roles and (roles.infer_workbook_contracts or roles.source_schema)):
        # A mapping workbook on its own also describes both structures.
        inferred = (roles or AIBuildFileRoles()).model_copy(update={'infer_workbook_contracts': True})
        try:
            return load(inferred), inferred
        except ValueError as exc:
            try:
                return load(roles), roles  # a workbook that holds only filter, validation or delivery sheets
            except ValueError:
                raise exc from None
    return load(roles), roles


def file_context(understanding: dict, assets, roles, project_id: str | None = None, rule_fields: dict | None = None) -> dict | None:
    """Bind the understanding's rules and field mappings to the attached design files."""
    if not assets:
        return None
    from .ai_build_assets import _check_rule_fields, _field, _KnownFields, _rule_paths, rule_field_choices
    from .mapper_assistant import fields

    prepared, roles = _prepare(assets, roles, project_id)
    prepared = prepared or {}
    u = copy.deepcopy(understanding)
    notes = []
    rule_review = []
    source = prepared.get('source')
    if source:
        prefix = '${input.request.'
        for rule in u.get('rules') or []:
            # "status" in the text is Order.status in a document with an Order root.
            written = str(rule['field'])
            bound = _check_rule_fields(prefix + (rule_fields or {}).get(written, written) + '}', source[0], f'Rule on {rule["field"]}', infer=True, structures=True)
            field = bound[len(prefix):-1]
            if field not in _rule_paths(source[0], True):
                properties = source[0].get('properties') or {}
                root = next(iter(properties)) if len(properties) == 1 and next(iter(properties.values())).get('type') == 'object' else ''
                if roles and roles.infer_workbook_contracts:
                    # The mapping rows do not list this field; it sits beside the mapped ones.
                    if root and not field.startswith(root + '.'):
                        field = root + '.' + field
                    notes.append(f'{field} is used by a rule but is not in the mapping workbook. It is added to the source structure; check its name.')
                else:
                    notes.append(f'The rule field {field} is not in the source schema, so the rule cannot match. Correct the field name.')
            rule_review.append({'field': written, 'path': field, 'known': field in _rule_paths(source[0], True), 'rule': f'{written} {rule.get("op", "")}'.strip()})
            rule['field'] = field
    mapped = 'contracts' in prepared
    stated = u.get('mappings') or []
    if stated and mapped:
        known = [_KnownFields((item['path'], item) for item in fields(prepared[key], include_structures=True)) for key in ('sourceMapping', 'targetMapping')]
        taken = {row['target'] for row in prepared.get('mappingReview') or []}
        kept = []
        for item in stated:
            label = f'{item.get("source")} → {item.get("target")}'
            try:
                src, dst = _field(str(item['source']), known[0], 0, 'source'), _field(str(item['target']), known[1], 0, 'target')
            except ValueError:
                notes.append(f'The stated mapping {label} names a field that is not in the attached files; it is left out.')
                continue
            if dst in taken:
                notes.append(f'The mapping workbook already maps {dst}; its row is used instead of the stated mapping {label}.')
                continue
            kept.append({**item, 'source': src, 'target': dst})
        u['mappings'] = kept
    elif stated:
        notes.append('Attach the target schema to compile the stated field mappings: ' +
                     ', '.join(f'{item.get("source")} → {item.get("target")}' for item in stated) + '.')
        u['mappings'] = []
    return {'understanding': u, 'assets': [asset.model_dump() for asset in assets],
            'roles': roles.model_dump(exclude_none=True) if roles else None,
            'mapped': mapped, 'sourceKind': source[3] if source else None, 'prepared': prepared, 'notes': notes,
            'ruleFields': list({row['field']: row for row in rule_review}.values()),
            'sourceFields': rule_field_choices(source[0]) if source else []}


def mapping_summary(context: dict | None, assets) -> dict | None:
    """What the attached files contribute, for display."""
    if context is None:
        return None
    prepared = context['prepared']
    books = [asset.name for asset in assets if asset.name.lower().endswith('.xlsx')]
    chosen = (context['roles'] or {}).get('mapping_workbooks')
    if chosen is not None:
        books = [name for name in books if name in chosen]
    rows: list[dict[str, Any]] = [{'source': row['source'], 'target': row['target'], 'rule': row['rule']}
                                  for row in prepared.get('mappingReview') or []]
    automatic = context['mapped'] and not rows
    if automatic:
        rows = [{'source': re.sub(r'^\$\{last\.(.+)\}$', r'\1', str(rule.get('source') or '')), 'target': rule['target'],
                 'rule': 'Matched by name'} for rule in prepared.get('rules') or []]
    rules = {stage: len(entries) for stage, entries in (prepared.get('stageRules') or {}).items() if entries}
    return {'files': [asset.name for asset in assets], 'workbooks': books, 'mapped': context['mapped'], 'automatic': automatic,
            'rows': rows[:200], 'total': len(rows), 'workbookRules': rules, 'findings': (prepared.get('findings') or [])[:20],
            'notes': context['notes'], 'sourceFields': context['sourceFields']}
