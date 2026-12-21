"""Generate and read X12 TA1, 997 and 999 acknowledgements and EDIFACT CONTRL."""
from datetime import datetime, timezone
import re

from .edi import parse, render

_CODE = re.compile(r'[A-Za-z0-9]{1,3}')
_TAG = re.compile(r'[A-Z][A-Z0-9]{1,2}')


def _required(ok, message):
    if not ok:
        raise ValueError(message)


def _validated(payload):
    return render(payload) if isinstance(payload, dict) else parse(payload)


def _segment(tag, *values):
    return {'tag': tag, 'elements': list(values)}


def _source_groups(document):
    x12 = document['format'] == 'x12'
    group_tag, begin_tag = ('GS', 'ST') if x12 else ('UNG', 'UNH')
    groups, group = [], {'header': None, 'messages': []}
    for segment in document['segments']:
        if segment['tag'] == group_tag:
            group = {'header': segment['elements'], 'messages': []}
            groups.append(group)
        elif segment['tag'] == begin_tag:
            group['messages'].append(segment['elements'])
    return groups or [group]


def _position(value, label, maximum=999999):
    _required(type(value) is int and 1 <= value <= maximum, f'{label} must be an integer from 1 to {maximum}')
    return str(value)


def _segment_errors(value, kind):
    """Normalize a decision's ``errors``: [{segment, position, loop?, code, elements?: [{position, component?,
    repetition?, reference?, code, value?}]}] (X12 AK3/AK4 or IK3/IK4, EDIFACT UCS/UCD)."""
    if value is None:
        return []
    _required(isinstance(value, list) and len(value) <= 999, 'Acknowledgement errors must be an array')
    result = []
    for error in value:
        _required(isinstance(error, dict), 'Each acknowledgement error must be an object')
        code = str(error.get('code') or '')
        if kind != 'CONTRL':
            _required(isinstance(error.get('segment'), str) and _TAG.fullmatch(error['segment']),
                      'An X12 segment error requires the segment tag')
            _required(_CODE.fullmatch(code), 'An X12 segment error requires its syntax error code (AK304/IK304)')
        else:
            _required(not code or _CODE.fullmatch(code), 'A CONTRL segment error code has 1 to 3 characters')
        loop = str(error.get('loop') or '')
        _required(not loop or re.fullmatch(r'[A-Za-z0-9]{1,6}', loop), 'A loop identifier has 1 to 6 letters or digits')
        elements = error.get('elements') or []
        _required(isinstance(elements, list) and len(elements) <= 99, 'Segment error elements must be an array')
        normalized = []
        for item in elements:
            _required(isinstance(item, dict), 'Each element error must be an object')
            element_code = str(item.get('code') or '')
            _required(_CODE.fullmatch(element_code), 'An element error requires its syntax error code')
            reference = str(item.get('reference') or '')
            _required(not reference or re.fullmatch(r'[0-9]{1,4}', reference), 'A data element reference has 1 to 4 digits')
            bad = item.get('value')
            _required(bad is None or isinstance(bad, str) and len(bad) <= 99, 'A bad data element copy has at most 99 characters')
            normalized.append({'position': _position(item.get('position'), 'Element position', 99),
                               'component': _position(item['component'], 'Component position', 99) if item.get('component') is not None else '',
                               'repetition': _position(item['repetition'], 'Repetition position', 99) if item.get('repetition') is not None else '',
                               'reference': reference, 'code': element_code, 'value': bad or ''})
        result.append({'segment': error.get('segment') or '', 'position': _position(error.get('position'), 'Segment position'),
                       'loop': loop, 'code': code, 'elements': normalized})
    return result


def _decisions(values, kind):
    if values is None:
        return {}
    _required(isinstance(values, list) and len(values) <= 50000, 'Acknowledgement decisions must be an array')
    result = {}
    for value in values:
        _required(isinstance(value, dict) and isinstance(value.get('controlNumber'), str)
                  and type(value.get('accepted')) is bool, 'Decision requires a control number and boolean acceptance')
        key = (str(value.get('groupControlNumber') or ''), value['controlNumber'])
        _required(key not in result, 'Duplicate acknowledgement decision')
        code = str(value.get('errorCode') or '')
        _required(not code or _CODE.fullmatch(code), 'An acknowledgement error code has 1 to 3 letters or digits')
        errors = _segment_errors(value.get('errors'), kind)
        _required(not (kind == 'CONTRL' and errors and value['accepted']),
                  'CONTRL can only report segment errors for a rejected message')
        result[key] = {**value, 'errorCode': code, 'errors': errors}
    return result


def _decision(decisions, group, control):
    return decisions.pop((group, control), {'accepted': True, 'errorCode': '', 'errors': []})


def _timestamp(config):
    raw = config.get('ackTimestamp')
    if not raw:
        return datetime.now(timezone.utc)
    value = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
    _required(value.tzinfo is not None, 'Acknowledgement timestamp requires a time zone')
    return value.astimezone(timezone.utc)


def _clean(value, separators, label):
    """X12 has no release character: copied bad values must not contain a delimiter."""
    _required(not any(mark and mark in value for mark in separators.values()), f'{label} contains an EDI delimiter')
    return value


def _x12_errors(errors, kind, separators):
    component = separators['component']
    rows = []
    for error in errors:
        rows.append(_segment('IK3' if kind == '999' else 'AK3', error['segment'], error['position'], error['loop'], error['code']))
        for item in error['elements']:
            position = component.join(part for part in (item['position'], item['component'], item['repetition']) if part)
            if item['repetition'] and not item['component']:
                position = component.join([item['position'], '', item['repetition']])
            rows.append(_segment('IK4' if kind == '999' else 'AK4', position, item['reference'], item['code'],
                                 _clean(item['value'], separators, 'A bad data element copy')))
    return rows


def _ta1(original, config):
    status = str(config.get('ackInterchangeStatus') or 'A').upper()
    note = str(config.get('ackInterchangeNoteCode') or '000')
    _required(status in ('A', 'E', 'R'), 'The TA1 interchange status must be A, E or R')
    _required(re.fullmatch(r'[0-9]{3}', note), 'The TA1 note code has three digits')
    return _segment('TA1', original[12], original[8], original[9], status, note)


def _x12(document, kind, config, decisions, timestamp):
    control = str(config.get('ackInterchangeControl') or '')
    _required(re.fullmatch(r'[0-9]{9}', control), 'The X12 acknowledgement ISA control number requires nine digits')
    original = document['segments'][0]['elements']
    isa = original.copy()
    isa[4:8] = original[6:8] + original[4:6]
    isa[0:4] = ['00', ' ' * 10, '00', ' ' * 10]
    isa[8:10] = [timestamp.strftime('%y%m%d'), timestamp.strftime('%H%M')]
    isa[12:14] = [control, '0']
    separators = document['separators']
    repetition = separators.get('repetition') or next(mark for mark in '^|!;%' if mark not in separators.values())
    include_ta1 = str(config.get('ackIncludeTA1') or 'never').lower()
    _required(include_ta1 in ('never', 'requested', 'always'), 'Include TA1 must be never, requested or always')
    if kind == 'TA1':
        # Answers the interchange envelope only; it keeps the source's version and repetition/standards mark.
        return [_segment('ISA', *isa), _ta1(original, config), _segment('IEA', '0', control)]
    group_start = str(config.get('ackGroupControl') or '')
    _required(re.fullmatch(r'[0-9]{1,9}', group_start) and int(group_start) > 0,
              'The X12 acknowledgement needs a new numeric GS control number')
    implementation = str(config.get('ackImplementationVersion') or ('004010' if kind == '997' else '005010X231A1'))
    if kind == '999':
        _required(re.fullmatch(r'005010[A-Z0-9]{0,9}', implementation), 'The 999 implementation version must begin with 005010')
        isa[10:12] = [repetition, '00501']
    else:
        _required(re.fullmatch(r'00[45]0[0-9]{2}[A-Z0-9]{0,9}', implementation),
                  'The 997 implementation version must begin with 0040xx or 0050xx, for example 004010 or 005010')
        isa[10:12] = ['U', '00401'] if implementation.startswith('0040') else [repetition, '00501']
    rows = [_segment('ISA', *isa)]
    if include_ta1 == 'always' or include_ta1 == 'requested' and original[13] == '1':
        rows.append(_ta1(original, config))
    groups = _source_groups(document)
    for index, group in enumerate(groups):
        source = group['header']
        _required(source and len(source) >= 8, 'The source X12 GS header is incomplete')
        _required(int(group_start) + index <= 999999999, 'Acknowledgement group control exceeds nine digits')
        reference = str(int(group_start) + index).zfill(len(group_start))
        rows.append(_segment('GS', 'FA', source[2], source[1], timestamp.strftime('%Y%m%d'),
                             timestamp.strftime('%H%M'), reference, 'X', implementation))
        transaction = [_segment('ST', kind, '0001', implementation) if kind == '999' else _segment('ST', kind, '0001')]
        transaction.append(_segment('AK1', source[0], source[5], source[7]) if kind == '999'
                           else _segment('AK1', source[0], source[5]))
        accepted = noted = 0
        for message in group['messages']:
            decision = _decision(decisions, source[5], message[1])
            errors = decision['errors']
            # Accepted with segment errors is "E" (accepted, errors noted); a bare code does not change acceptance.
            response = 'R' if not decision['accepted'] else 'E' if errors else 'A'
            accepted += int(decision['accepted'])
            noted += int(response == 'E')
            transaction.append(_segment('AK2', *message[:3 if kind == '999' else 2]))
            transaction.extend(_x12_errors(errors, kind, separators))
            # AK502/IK502 names why a transaction set was rejected or accepted with errors (5: segments in error).
            code = [decision['errorCode'] or '5'] if response != 'A' else []
            transaction.append(_segment('IK5' if kind == '999' else 'AK5', response, *code))
        size = len(group['messages'])
        outcome = ('E' if noted else 'A') if accepted == size else 'R' if accepted == 0 else 'P'
        transaction.append(_segment('AK9', outcome, str(size), str(size), str(accepted)))
        transaction.append(_segment('SE', str(len(transaction) + 1), '0001'))
        rows.extend(transaction)
        rows.append(_segment('GE', '1', reference))
    rows.append(_segment('IEA', str(len(groups)), control))
    return rows


def _contrl(document, config, decisions, timestamp):
    control = str(config.get('ackInterchangeControl') or '')
    reference = str(config.get('ackMessageControl') or '1')
    _required(re.fullmatch(r'[A-Za-z0-9]{1,14}', control) and re.fullmatch(r'[A-Za-z0-9]{1,14}', reference),
              'CONTRL interchange and message references require 1–14 letters or digits')
    original = document['segments'][0]['elements']
    component = document['separators']['component']
    syntax = original[0].split(component)[1:2]
    _required(syntax in (['3'], ['4']), 'CONTRL requires UN/EDIFACT syntax version 3 or 4')
    version = ['D', '3'] if syntax == ['3'] else ['4', '1']
    date = timestamp.strftime('%y%m%d' if syntax == ['3'] else '%Y%m%d')
    time = timestamp.strftime('%H%M')
    rows = [
        _segment('UNB', original[0], original[2], original[1], component.join([date, time]), control),
        _segment('UNH', reference, component.join(['CONTRL', *version, 'UN'])),
        _segment('UCI', original[4], original[1], original[2], '7'),
    ]
    for group in _source_groups(document):
        source = group['header']
        if source:
            rows.append(_segment('UCF', source[4], source[1], source[2], '7'))
        for message in group['messages']:
            decision = _decision(decisions, source[4] if source else '', message[0])
            if decision['accepted']:
                rows.append(_segment('UCM', message[0], message[1], '7'))
                continue
            code = decision['errorCode']
            _required(re.fullmatch(r'[0-9]{1,3}', code), 'A rejected CONTRL message requires an EDIFACT syntax error code')
            rows.append(_segment('UCM', message[0], message[1], '4', code))
            for error in decision['errors']:
                # UCS: segment position in the message and its error; UCD: the data element in error.
                rows.append(_segment('UCS', error['position'], *([error['code']] if error['code'] else [])))
                for item in error['elements']:
                    rows.append(_segment('UCD', item['code'],
                                         component.join(part for part in (item['position'], item['component']) if part)))
    rows.extend([_segment('UNT', str(len(rows)), reference), _segment('UNZ', '1', control)])
    return rows


def generate(payload, config):
    document = _validated(payload)
    _required(not any(item['type'] in ('997', '999', 'CONTRL') for item in document['transactions'])
              and not document.get('interchangeAcknowledgements'),
              'An EDI acknowledgement cannot itself be functionally acknowledged')
    kind = str(config.get('ackType') or ('997' if document['format'] == 'x12' else 'CONTRL')).upper()
    _required((document['format'] == 'x12' and kind in ('997', '999', 'TA1')) or
              (document['format'] == 'edifact' and kind == 'CONTRL'), 'Acknowledgement type does not match the source interchange')
    decisions = _decisions(config.get('ackDecisions'), kind)
    _required(not (kind == 'TA1' and decisions), 'TA1 acknowledges the interchange only; per-transaction decisions need 997 or 999')
    timestamp = _timestamp(config)
    rows = _contrl(document, config, decisions, timestamp) if kind == 'CONTRL' else _x12(document, kind, config, decisions, timestamp)
    _required(not decisions, 'Acknowledgement decisions refer to a transaction absent from the interchange')
    return {'ackType': kind, **render({**document, 'segments': rows})}


def _with(entry, **values):
    """Add optional result fields only when they carry a value."""
    return {**entry, **{key: value for key, value in values.items() if value}}


def read(payload):
    document = _validated(payload)
    kinds = {item['type'] for item in document['transactions']}
    ta1 = document.get('interchangeAcknowledgements') or []
    _required(kinds <= {'997', '999', 'CONTRL'} and len(kinds) <= 1 and (kinds or ta1),
              'Expected a TA1, 997, 999, or CONTRL interchange')
    kind = kinds.pop() if kinds else 'TA1'
    groups, transactions = [], []
    interchanges = [_with({'controlNumber': item['controlNumber'], 'status': item['status']}, noteCode=item['noteCode'],
                          date=item['date'], time=item['time']) for item in ta1]
    current_group, current_message, pending = '', None, []
    for segment in document['segments']:
        tag, values = segment['tag'], segment['elements']
        _required(not (kind == 'CONTRL' and tag in ('AK1', 'AK2', 'AK3', 'AK4', 'AK5', 'IK3', 'IK4', 'IK5', 'AK9')
                       or kind != 'CONTRL' and tag in ('UCI', 'UCF', 'UCM', 'UCS', 'UCD')
                       or kind == '997' and tag in ('IK3', 'IK4', 'IK5') or kind == '999' and tag in ('AK3', 'AK4', 'AK5')),
                  'Acknowledgement segment does not match the declared transaction type')
        if tag in ('ST', 'UNH'):
            current_group, current_message, pending = '', None, []
        elif tag in ('AK1', 'UCF'):
            index = 1 if tag == 'AK1' else 0
            _required(len(values) >= (2 if tag == 'AK1' else 4), f'Incomplete acknowledgement {tag}')
            current_group, current_message = values[index], None
            if tag == 'UCF':
                groups.append(_with({'controlNumber': current_group, 'status': values[3]},
                                    errorCode=values[4] if len(values) > 4 else ''))
        elif tag == 'AK9':
            _required(current_group and current_message is None and len(values) >= 4
                      and all(re.fullmatch(r'[0-9]{1,9}', count) for count in values[1:4]),
                      'Invalid acknowledgement group counts')
            included, received, accepted = map(int, values[1:4])
            _required(accepted <= received and accepted <= included, 'Acknowledgement accepted count exceeds the group total')
            groups.append(_with({'controlNumber': current_group, 'status': values[0], 'included': included,
                                 'received': received, 'accepted': accepted},
                                errorCodes=[code for code in values[4:9] if code]))
            current_group = ''
        elif tag == 'AK2':
            _required(current_group and current_message is None and len(values) >= 2, 'Invalid acknowledgement transaction reference')
            current_message, pending = values[1], []
        elif tag in ('AK3', 'IK3'):
            _required(current_message and len(values) >= 2, f'Invalid acknowledgement segment error {tag}')
            pending.append({**_with({'segment': values[0], 'position': values[1]},
                                    loop=values[2] if len(values) > 2 else '', code=values[3] if len(values) > 3 else ''),
                            'elements': []})
        elif tag in ('AK4', 'IK4'):
            _required(pending and len(values) >= 3, f'Invalid acknowledgement element error {tag}')
            pending[-1]['elements'].append(_with({'position': values[0], 'code': values[2]},
                                                 reference=values[1], value=values[3] if len(values) > 3 else ''))
        elif tag in ('AK5', 'IK5'):
            _required(len(values) >= 1 and current_message, 'Invalid acknowledgement transaction result')
            transactions.append(_with({'controlNumber': current_message, 'groupControlNumber': current_group or None,
                                       'status': values[0]},
                                      errorCode=values[1] if len(values) > 1 else '', errors=pending))
            current_message, pending = None, []
        elif tag == 'UCM':
            _required(len(values) >= 3, 'Invalid acknowledgement transaction result')
            transactions.append(_with({'controlNumber': values[0], 'groupControlNumber': current_group or None,
                                       'status': values[2]}, errorCode=values[3] if len(values) > 3 else ''))
        elif tag == 'UCS':
            _required(transactions and values, 'Invalid CONTRL segment error')
            transactions[-1].setdefault('errors', []).append(
                {**_with({'position': values[0]}, code=values[1] if len(values) > 1 else ''), 'elements': []})
        elif tag == 'UCD':
            _required(transactions and transactions[-1].get('errors') and len(values) >= 2, 'Invalid CONTRL element error')
            transactions[-1]['errors'][-1]['elements'].append({'position': values[1], 'code': values[0]})
        elif tag == 'UCI':
            _required(len(values) >= 4, 'Invalid CONTRL interchange reference')
            interchanges.append(_with({'controlNumber': values[0], 'status': values[3]},
                                      errorCode=values[4] if len(values) > 4 else ''))
    _required(kind == 'TA1' or (kind == 'CONTRL' and len(interchanges) == len(document['transactions'])) or
              (kind != 'CONTRL' and len(groups) == len(document['transactions'])), 'Expected a result for each acknowledgement transaction')
    return {'ackType': kind, 'controlNumber': document['controlNumber'], 'interchanges': interchanges,
            'groups': groups, 'transactions': transactions}
