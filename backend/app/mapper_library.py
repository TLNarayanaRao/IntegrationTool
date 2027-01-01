"""Extended DataCompose mapper functions.

``mapper.apply_function`` dispatches these names here. The module is bundled
with ``mapper.py`` in exported engines through its relative import, so a
mapping behaves the same in Studio and in an exported application.

Numbers follow the mapper's exact-decimal rules: an integral result stays an
integer, and a decimal result is a float only when the float holds it exactly;
otherwise a ``Decimal`` is returned and serialized as the exact JSON number.
"""
from __future__ import annotations

import hashlib
import hmac as _hmac
import base64
import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from decimal import (Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_DOWN,
                     ROUND_HALF_EVEN, ROUND_HALF_UP, ROUND_UP, localcontext)
from functools import cmp_to_key
from typing import Any

from .mapper import (MappingExecutionLimit, _date_value, _exact_number, _text, get_path,
                     mapping_group_identity)

_MAX_ITEMS = 1_000_000
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
           'November', 'December')
_DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _decimal(value, name):
    """Exact Decimal for a number or numeric text; floats use their written (repr) value."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f'{name} expects a number, received {"null" if value is None else "boolean"}')
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value): raise ValueError(f'{name} expects a finite number')
        result = Decimal(repr(value))
    else:
        text = str(value).strip()
        if len(text) > 512 or not re.fullmatch(r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d{1,4})?', text):
            raise ValueError(f'{name} expects a number, received {str(value)[:64]!r}')
        result = Decimal(text)
    if not result.is_finite(): raise ValueError(f'{name} expects a finite number')
    return result


def _number_result(value: Decimal, integral=False):
    if integral or value == value.to_integral_value() and value.as_tuple().exponent >= 0:
        return int(value)
    return _exact_number(value)


def _integer_arg(value, name, label, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValueError(f'{name} {label} must be a whole number')
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError(f'{name} {label} must be a whole number') from None
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError(f'{name} {label} must be a whole number')
    number = int(number)
    if minimum is not None and number < minimum or maximum is not None and number > maximum:
        raise ValueError(f'{name} {label} must be between {minimum} and {maximum}')
    return number


def _records(value, name):
    if value is None: return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f'{name} expects an array of records')
    if len(value) > _MAX_ITEMS: raise MappingExecutionLimit(f'{name} exceeds {_MAX_ITEMS} records')
    return value


def _field_path(path, name):
    if not isinstance(path, str) or not path.strip():
        raise ValueError(f'{name} needs a field path such as "amount" or "customer.id"')
    return path.strip()


def _sortable(value):
    """Dates of Excel and database rows order like their ISO text; everything else is compared as it is."""
    if isinstance(value, (datetime, date)): return _date_value(value).astimezone(timezone.utc).isoformat()
    return value


def _comparable(value, name, path, position):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValueError(f'{name} record {position}: {path} must be a number or text')
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f'{name} record {position}: {path} must be finite')
    return 'text' if isinstance(value, str) else 'number'


def _regex():
    try:
        import regex
    except ImportError as error:  # pragma: no cover - dependency of the mapper's pattern functions
        raise ValueError('Regular expression functions require the regex package') from error
    return regex


# ---------------------------------------------------------------------------
# Strings
# ---------------------------------------------------------------------------

def _regex_extract(name, value, args):
    if not args or not isinstance(args[0], str) or not args[0]:
        raise ValueError(f'{name} needs a regular expression pattern')
    if len(args) > 2: raise ValueError(f'{name} expects a value, pattern and optional group')
    pattern = args[0]
    if len(pattern) > 8192: raise MappingExecutionLimit('Mapping pattern exceeds 8192 characters')
    group = args[1] if len(args) > 1 and args[1] is not None else 0
    if isinstance(group, bool) or not isinstance(group, (int, str)) or isinstance(group, str) and not group:
        raise ValueError(f'{name} group must be a number or a group name')
    if value is None: return [] if name == 'regexExtractAll' else None
    regex = _regex()
    try:
        compiled = regex.compile(pattern)
        if isinstance(group, int) and not 0 <= group <= compiled.groups:
            raise ValueError(f'{name} group {group} does not exist; the pattern has {compiled.groups} group(s)')
        if isinstance(group, str) and group not in compiled.groupindex:
            raise ValueError(f'{name} group {group!r} does not exist in the pattern')
        text = _text(value)
        if name == 'regexExtract':
            match = compiled.search(text, timeout=.5)
            return match.group(group) if match else None
        found = []
        for match in compiled.finditer(text, timeout=.5):
            if len(found) >= _MAX_ITEMS: raise MappingExecutionLimit(f'{name} exceeds {_MAX_ITEMS} matches')
            found.append(match.group(group))
        return found
    except TimeoutError as error:
        raise MappingExecutionLimit(f'{name} pattern evaluation timed out') from error
    except (regex.error, RecursionError) as error:
        raise ValueError(f'Invalid {name} pattern: {error}') from error


def _words(text):
    """Split identifiers and phrases into words: camel humps, digits stay attached."""
    words = []
    for part in re.split(r'[\W_]+', text):
        if not part: continue
        current = part[0]
        for index in range(1, len(part)):
            previous, char = part[index - 1], part[index]
            following = part[index + 1] if index + 1 < len(part) else ''
            boundary = (char.isupper() and (previous.islower() or previous.isdigit())
                        or char.isupper() and previous.isupper() and following.islower())
            if boundary:
                words.append(current)
                current = char
            else:
                current += char
        words.append(current)
    return words


def _case(name, value, args):
    if args: raise ValueError(f'{name} takes only the text value')
    if value is None: return None
    text = _text(value)
    if name == 'titleCase':
        return re.sub(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)*",
                      lambda match: match[0][:1].upper() + match[0][1:].lower(), text)
    words = _words(text)
    if name == 'camelCase':
        return ''.join(word.lower() if index == 0 else word[:1].upper() + word[1:].lower()
                       for index, word in enumerate(words))
    return ('_' if name == 'snakeCase' else '-').join(word.lower() for word in words)


def _split_trim(value, args):
    if len(args) > 2: raise ValueError('splitTrim expects a value, optional separator and optional keepEmpty flag')
    separator = _text(args[0]) if args and args[0] is not None else ','
    if not separator: raise ValueError('splitTrim needs a nonempty separator')
    keep_empty = args[1] if len(args) > 1 else False
    if not isinstance(keep_empty, bool): raise ValueError('splitTrim keepEmpty must be true or false')
    if value is None: return []
    parts = [part.strip() for part in _text(value).split(separator)]
    if len(parts) > _MAX_ITEMS: raise MappingExecutionLimit(f'splitTrim exceeds {_MAX_ITEMS} parts')
    return parts if keep_empty else [part for part in parts if part]


_FOLDED = {'ß': 'ss', 'ẞ': 'SS', 'æ': 'ae', 'Æ': 'AE', 'ø': 'o', 'Ø': 'O', 'œ': 'oe', 'Œ': 'OE', 'ł': 'l', 'Ł': 'L',
           'đ': 'd', 'Đ': 'D', 'ð': 'd', 'Ð': 'D', 'þ': 'th', 'Þ': 'Th', 'ı': 'i'}


def _strip_accents(value, args):
    if args: raise ValueError('stripAccents takes only the text value')
    if value is None: return None
    text = ''.join(_FOLDED.get(char, char) for char in _text(value))
    return unicodedata.normalize('NFC', ''.join(char for char in unicodedata.normalize('NFKD', text)
                                                 if not unicodedata.combining(char)))


def _truncate(value, args):
    if not args or len(args) > 2: raise ValueError('truncate expects a value, maximum length and optional suffix')
    limit = _integer_arg(args[0], 'truncate', 'maximum length', 0, 16 * 1024 * 1024)
    suffix = _text(args[1]) if len(args) > 1 and args[1] is not None else ''
    if len(suffix) > limit: raise ValueError('truncate suffix is longer than the maximum length')
    if value is None: return None
    text = _text(value)
    return text if len(text) <= limit else text[:limit - len(suffix)] + suffix


# ---------------------------------------------------------------------------
# Dates and times
# ---------------------------------------------------------------------------

_DATE_ONLY = re.compile(r'\d{4}-\d{2}-\d{2}')
_PATTERN_TOKEN = re.compile(r"'(?:[^']|'')*'|([yMdHhmsSaEX])\1*")


def time_zone(zone, name='convertTimeZone'):
    """Resolve UTC, a fixed offset (+05:30) or an IANA zone (Europe/Berlin)."""
    if isinstance(zone, timezone): return zone
    text = str(zone or '').strip()
    if text.upper() in ('Z', 'UTC', 'GMT', 'ETC/UTC'): return timezone.utc
    offset = re.fullmatch(r'(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?', text, re.I)
    if offset:
        hours, minutes = int(offset[2]), int(offset[3] or 0)
        if hours > 18 or minutes > 59: raise ValueError(f'{name}: invalid UTC offset {text!r}')
        delta = timedelta(hours=hours, minutes=minutes)
        return timezone(-delta if offset[1] == '-' else delta)
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}', text):
        raise ValueError(f'{name}: use UTC, an offset such as +05:30, or an IANA zone such as Europe/Berlin')
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    except ImportError:  # pragma: no cover
        raise ValueError(f'{name}: named time zones need Python zoneinfo') from None
    try:
        return ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f'{name}: unknown time zone {text!r}. On Windows install the tzdata package '
                         'for IANA zone names.') from None


def _offset_text(moment, width, name):
    offset = moment.utcoffset()
    if offset is None: return ''
    if not offset: return 'Z'
    total = int(offset.total_seconds() // 60)
    sign = '-' if total < 0 else '+'
    hours, minutes = divmod(abs(total), 60)
    if width == 1: return f'{sign}{hours:02d}' + (f'{minutes:02d}' if minutes else '')
    return f'{sign}{hours:02d}{":" if width >= 3 else ""}{minutes:02d}'


def format_date_pattern(value, pattern, zone=None):
    """Format with Java/Unicode-style letters: yyyy MM MMM dd HH hh mm ss SSS a EEE XXX.

    Text in single quotes is literal; other characters, including T and Z, are copied.
    A pattern containing % keeps the legacy strftime behaviour.
    """
    moment = _date_value(value)
    if zone not in (None, ''):
        moment = moment.astimezone(time_zone(zone, 'formatDate'))
    pattern = str(pattern)
    if len(pattern) > 256: raise ValueError('formatDate pattern exceeds 256 characters')
    if '%' in pattern:
        from .mapper import _date_pattern
        return moment.strftime(_date_pattern(pattern))

    def token(match):
        text = match[0]
        if text.startswith("'"):
            return text[1:-1].replace("''", "'") if len(text) > 2 else "'"
        letter, width = text[0], len(text)
        if letter == 'y':
            return f'{moment.year % 100:02d}' if width == 2 else f'{moment.year:0{max(width, 1)}d}'
        if letter == 'M':
            if width >= 4: return _MONTHS[moment.month - 1]
            if width == 3: return _MONTHS[moment.month - 1][:3]
            return f'{moment.month:0{width}d}'
        if letter == 'd': return f'{moment.day:0{width}d}'
        if letter == 'H': return f'{moment.hour:0{width}d}'
        if letter == 'h': return f'{(moment.hour % 12) or 12:0{width}d}'
        if letter == 'm': return f'{moment.minute:0{width}d}'
        if letter == 's': return f'{moment.second:0{width}d}'
        if letter == 'S': return f'{moment.microsecond:06d}'[:width].ljust(width, '0')
        if letter == 'a': return 'AM' if moment.hour < 12 else 'PM'
        if letter == 'E': return _DAYS[moment.weekday()] if width >= 4 else _DAYS[moment.weekday()][:3]
        return _offset_text(moment, width, 'formatDate')  # X, XX, XXX
    return _PATTERN_TOKEN.sub(token, pattern)


def parse_date_pattern(value, pattern, zone=None):
    """Parse text with the same pattern letters as formatDate and return an aware datetime."""
    if value is None or isinstance(value, str) and not value.strip():
        raise ValueError('parseDate received an empty value')
    if isinstance(value, (datetime, date)): return _date_value(value)
    text, pattern = str(value).strip(), str(pattern)
    if len(pattern) > 256 or len(text) > 256: raise ValueError('parseDate value and pattern are limited to 256 characters')
    parts, fields, position = [], [], 0
    for match in _PATTERN_TOKEN.finditer(pattern):
        parts.append(re.escape(pattern[position:match.start()]))
        position = match.end()
        token = match[0]
        if token.startswith("'"):
            parts.append(re.escape(token[1:-1].replace("''", "'") if len(token) > 2 else "'"))
            continue
        letter, width = token[0], len(token)
        if letter == 'M' and width >= 3:
            names = _MONTHS if width >= 4 else [month[:3] for month in _MONTHS]
            parts.append('(' + '|'.join(names) + ')')
        elif letter == 'E':
            names = _DAYS if width >= 4 else [day[:3] for day in _DAYS]
            parts.append('(?:' + '|'.join(names) + ')')
            continue
        elif letter == 'a':
            parts.append('(AM|PM)')
        elif letter == 'X':
            parts.append(r'(Z|[+-]\d{2}(?::?\d{2})?)')
        elif letter == 'S':
            parts.append(r'(\d{%d})' % width)
        elif letter == 'y':
            parts.append(r'(\d{2})' if width == 2 else r'(\d{4})')
        else:
            parts.append(r'(\d{1,2})' if width == 1 else r'(\d{%d})' % width)
        fields.append((letter, width))
    parts.append(re.escape(pattern[position:]))
    match = re.fullmatch(''.join(parts), text, re.I)
    if not match:
        raise ValueError(f'parseDate: {text[:64]!r} does not match the pattern {pattern!r}')
    values = {'y': 1970, 'M': 1, 'd': 1, 'H': 0, 'm': 0, 's': 0, 'S': 0}
    hour12, meridiem, offset = None, None, None
    for (letter, width), raw in zip(fields, match.groups()):
        if letter == 'M' and width >= 3:
            values['M'] = [month[:3].lower() for month in _MONTHS].index(raw[:3].lower()) + 1
        elif letter == 'a': meridiem = raw.upper()
        elif letter == 'X': offset = raw
        elif letter == 'h': hour12 = int(raw)
        elif letter == 'S': values['S'] = int((raw + '000000')[:6])
        elif letter == 'y': values['y'] = 2000 + int(raw) if width == 2 else int(raw)
        else: values[letter] = int(raw)
    if hour12 is not None:
        if not 1 <= hour12 <= 12: raise ValueError('parseDate: hour h must be between 1 and 12')
        values['H'] = hour12 % 12 + (12 if meridiem == 'PM' else 0)
    elif meridiem == 'PM' and values['H'] < 12:
        values['H'] += 12
    if offset is not None:
        zone_info = time_zone(offset, 'parseDate')
    else:
        zone_info = time_zone(zone, 'parseDate') if zone not in (None, '') else timezone.utc
    try:
        naive = datetime(values['y'], values['M'], values['d'], values['H'], values['m'], values['s'], values['S'])
    except ValueError as error:
        raise ValueError(f'parseDate: {text[:64]!r} is not a valid date ({error})') from None
    # A local time skipped by a daylight-saving change (02:30 on a spring-forward day) moves
    # forward to the valid wall-clock time with its real offset (03:30-04:00), as in java.time.
    return naive.replace(tzinfo=zone_info).astimezone(timezone.utc).astimezone(zone_info)


def _date_only(value):
    return isinstance(value, date) and not isinstance(value, datetime) or isinstance(value, str) and bool(_DATE_ONLY.fullmatch(value.strip()))


def _holidays(args, index, name):
    if len(args) <= index or args[index] is None: return frozenset()
    raw = args[index]
    if not isinstance(raw, (list, tuple)): raise ValueError(f'{name} holidays must be an array of dates')
    if len(raw) > 100_000: raise MappingExecutionLimit(f'{name} accepts at most 100000 holidays')
    return frozenset(_date_value(item).date() for item in raw if item not in (None, ''))


def _business_day(day, holidays):
    return day.weekday() < 5 and day not in holidays


def _add_business_days(value, args):
    if not args or len(args) > 2: raise ValueError('addBusinessDays expects a date, a number of days and optional holidays')
    days = _integer_arg(args[0], 'addBusinessDays', 'days', -100_000, 100_000)
    holidays = _holidays(args, 1, 'addBusinessDays')
    moment = _date_value(value)
    current, step, remaining = moment.date(), 1 if days >= 0 else -1, abs(days)
    guard = 0
    while remaining:
        current += timedelta(days=step)
        guard += 1
        if guard > 1_000_000: raise MappingExecutionLimit('addBusinessDays could not find enough business days')
        if _business_day(current, holidays): remaining -= 1
    if _date_only(value): return current.isoformat()
    return datetime.combine(current, moment.timetz()).isoformat()


def _business_days_between(value, args):
    if not args or len(args) > 2: raise ValueError('businessDaysBetween expects two dates and optional holidays')
    start, end = _date_value(value).date(), _date_value(args[0]).date()
    holidays = _holidays(args, 1, 'businessDaysBetween')
    sign = 1
    if end < start: start, end, sign = end, start, -1
    if (end - start).days > 400 * 366: raise MappingExecutionLimit('businessDaysBetween spans more than 400 years')
    # Whole weeks contribute five weekdays; count the remainder day by day.
    weeks, extra = divmod((end - start).days, 7)
    count = weeks * 5
    day = start + timedelta(days=weeks * 7)
    for _ in range(extra):
        day += timedelta(days=1)
        if day.weekday() < 5: count += 1
    count -= sum(1 for holiday in holidays if start < holiday <= end and holiday.weekday() < 5)
    return sign * count


def _epoch(name, value, args):
    unit = str(args[0] if args and args[0] is not None else 'seconds').lower()
    if unit in ('s', 'sec', 'second'): unit = 'seconds'
    if unit in ('ms', 'millis', 'millisecond'): unit = 'milliseconds'
    if unit not in ('seconds', 'milliseconds') or len(args) > 1:
        raise ValueError(f'{name} unit must be seconds or milliseconds')
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    if name == 'toEpoch':
        delta = _date_value(value) - epoch
        return delta // timedelta(seconds=1) if unit == 'seconds' else delta // timedelta(milliseconds=1)
    if value is None or isinstance(value, bool): raise ValueError('fromEpoch expects a number')
    amount = _decimal(value, 'fromEpoch')
    microseconds = amount * (1_000_000 if unit == 'seconds' else 1_000)
    try:
        if abs(microseconds) > Decimal(253_402_300_800) * 1_000_000: raise OverflowError
        return (epoch + timedelta(microseconds=int(microseconds.to_integral_value(ROUND_FLOOR)))).isoformat()
    except OverflowError:
        raise ValueError('fromEpoch value is outside the supported date range (years 1 to 9999)') from None


def _date_part(name, value, args):
    if args: raise ValueError(f'{name} takes only the date value')
    moment = _date_value(value)
    if name == 'isoWeek': return moment.isocalendar()[1]
    if name == 'dayOfWeek': return moment.isoweekday()
    import calendar
    return moment.date().replace(day=calendar.monthrange(moment.year, moment.month)[1]).isoformat()


def _is_date(value, args):
    if len(args) > 1: raise ValueError('isDate expects a value and an optional pattern')
    if value in (None, '') or not isinstance(value, (str, date)): return False
    try:
        if args and args[0] not in (None, ''): parse_date_pattern(value, str(args[0]))
        else: _date_value(value)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

_ROUNDING = {'halfup': ROUND_HALF_UP, 'halfeven': ROUND_HALF_EVEN, 'halfdown': ROUND_HALF_DOWN, 'up': ROUND_UP,
             'down': ROUND_DOWN, 'truncate': ROUND_DOWN, 'ceiling': ROUND_CEILING, 'floor': ROUND_FLOOR}


def _rounding(mode, name, default='halfup'):
    key = str(mode if mode is not None else default).lower().replace('_', '').replace('-', '')
    if key not in _ROUNDING:
        raise ValueError(f'{name} rounding must be HALF_UP, HALF_EVEN, HALF_DOWN, UP, DOWN, CEILING or FLOOR')
    return _ROUNDING[key]


def _round_decimal(value, args):
    if len(args) > 2: raise ValueError('roundDecimal expects a value, scale and optional rounding mode')
    scale = _integer_arg(args[0] if args else 0, 'roundDecimal', 'scale', -28, 28)
    rounding = _rounding(args[1] if len(args) > 1 else None, 'roundDecimal')
    if value is None: return None
    number = _decimal(value, 'roundDecimal')
    with localcontext() as context:
        context.prec = 4096
        rounded = number.quantize(Decimal(1).scaleb(-scale), rounding=rounding)
    if rounded.is_zero(): rounded = abs(rounded)
    return _number_result(rounded, integral=scale <= 0)


# Grouping and decimal separators (CLDR) for formatNumber and parseNumber.
_LOCALES = {
    'en': (',', '.'), 'en-in': (',', '.'), 'ja': (',', '.'), 'zh': (',', '.'), 'ko': (',', '.'), 'he': (',', '.'),
    'th': (',', '.'), 'de': ('.', ','), 'es': ('.', ','), 'it': ('.', ','), 'nl': ('.', ','), 'pt': ('.', ','),
    'tr': ('.', ','), 'id': ('.', ','), 'da': ('.', ','), 'el': ('.', ','), 'ro': ('.', ','), 'pt-br': ('.', ','),
    'fr': ('\u202f', ','), 'sv': ('\u00a0', ','), 'fi': ('\u00a0', ','), 'nb': ('\u00a0', ','), 'no': ('\u00a0', ','),
    'pl': ('\u00a0', ','), 'cs': ('\u00a0', ','), 'sk': ('\u00a0', ','), 'ru': ('\u00a0', ','), 'uk': ('\u00a0', ','),
    'hu': ('\u00a0', ','), 'de-ch': ('\u2019', '.'), 'fr-ch': ('\u202f', '.'), 'it-ch': ('\u2019', '.'),
    'de-at': ('\u00a0', ','), 'es-mx': (',', '.'), 'en-za': ('\u00a0', ','),
}


def _locale(locale, name):
    if locale in (None, ''): return _LOCALES['en']
    tag = str(locale).strip().lower().replace('_', '-')
    if tag in _LOCALES: return _LOCALES[tag]
    language = tag.split('-', 1)[0]
    if language in _LOCALES: return _LOCALES[language]
    raise ValueError(f'{name}: unsupported locale {locale!r}. Use a tag such as en-US, de-DE, fr-FR or de-CH.')


def _format_number(value, args):
    if not args or len(args) > 3: raise ValueError('formatNumber expects a value, pattern, optional locale and rounding')
    pattern = args[0]
    if not isinstance(pattern, str) or not pattern or len(pattern) > 128:
        raise ValueError('formatNumber needs a pattern such as "#,##0.00"')
    group_separator, decimal_separator = _locale(args[1] if len(args) > 1 else None, 'formatNumber')
    rounding = _rounding(args[2] if len(args) > 2 else None, 'formatNumber', 'halfeven')
    if value is None: return None
    number = _decimal(value, 'formatNumber')
    if ';' in pattern:
        positive, negative = pattern.split(';', 1)
    else:
        positive, negative = pattern, None
    match = re.fullmatch(r"([^#0,.]*?)([#0,]*)(?:\.([0#]*))?([^#0,.]*)", positive)
    if not match or not match[2] or '0' in match[2] and '#' in match[2][match[2].index('0'):].replace(',', ''):
        raise ValueError('formatNumber pattern must look like "#,##0.00", "0000" or "0.###"')
    prefix, integer_part, fraction_part, suffix = match[1], match[2], match[3] or '', match[4]
    if not re.fullmatch(r'0*#*', fraction_part):
        raise ValueError('formatNumber fraction digits must be 0s followed by #s')
    percent = '%' in prefix + suffix
    with localcontext() as context:
        context.prec = 4096
        if percent: number *= 100
        minimum_fraction, maximum_fraction = fraction_part.count('0'), len(fraction_part)
        rounded = number.quantize(Decimal(1).scaleb(-maximum_fraction), rounding=rounding)
    negative_value = rounded < 0 and not rounded.is_zero()
    digits = format(abs(rounded), 'f')
    whole, _, fraction = digits.partition('.')
    fraction = fraction.rstrip('0') if len(fraction) > minimum_fraction else fraction
    fraction = fraction.ljust(minimum_fraction, '0')
    whole = whole.lstrip('0').rjust(integer_part.count('0'), '0')
    if ',' in integer_part:
        *_, second, last = integer_part.split(',')
        size = len(last)
        if size < 1: raise ValueError('formatNumber grouping needs digits after the last comma')
        # "#,##,##0" groups lakh and crore: three digits, then two and two (12,34,567).
        others = len(second) if integer_part.count(',') > 1 and second else size
        groups = []
        while len(whole) > size:
            groups.insert(0, whole[-size:])
            whole, size = whole[:-size], others
        whole = group_separator.join(([whole] if whole else []) + groups)
    body = whole + (decimal_separator + fraction if fraction else '')
    if not body: body = '0'
    if negative_value:
        if negative is not None:
            negative_match = re.fullmatch(r"([^#0,.]*)[#0,.]+([^#0,.]*)", negative)
            if not negative_match: raise ValueError('formatNumber negative pattern must contain digits')
            return negative_match[1] + body + negative_match[2]
        return '-' + prefix + body + suffix
    return prefix + body + suffix


def _parse_number(value, args):
    if len(args) > 2: raise ValueError('parseNumber expects a value, optional default and optional locale')
    fallback = args[0] if args else None
    group_separator, decimal_separator = _locale(args[1] if len(args) > 1 else None, 'parseNumber')
    if isinstance(value, bool) or value is None: return fallback
    if isinstance(value, (int, Decimal)) or isinstance(value, float) and math.isfinite(value):
        return value if not isinstance(value, Decimal) else _number_result(value)
    text = str(value).strip().replace('\u00a0', ' ').replace('\u202f', ' ')
    group = group_separator.replace('\u00a0', ' ').replace('\u202f', ' ')
    if group == '\u2019': text = text.replace("'", group)  # Swiss amounts are typed with either apostrophe
    if not text or len(text) > 512: return fallback
    sign = ''
    if text[0] in '+-': sign, text = text[0], text[1:].strip()
    elif text.endswith('-'): sign, text = '-', text[:-1].strip()
    elif text.startswith('(') and text.endswith(')'): sign, text = '-', text[1:-1].strip()
    escaped_group, escaped_decimal = re.escape(group), re.escape(decimal_separator)
    grouped = rf'\d{{1,3}}(?:{escaped_group}\d{{3}})+' if group else None
    if len(args) > 1 and str(args[1] or '').strip().lower().replace('_', '-') == 'en-in':
        grouped = rf'(?:{grouped}|\d{{1,2}}(?:,\d{{2}})*,\d{{3}})'  # lakh and crore
    whole = rf'(?:{grouped}|\d+)' if grouped else r'\d+'
    if not re.fullmatch(rf'(?:{whole}(?:{escaped_decimal}\d*)?|{escaped_decimal}\d+)(?:[eE][+-]?\d{{1,4}})?', text):
        return fallback
    normal = (text.replace(group, '') if group else text).replace(decimal_separator, '.')
    try:
        number = Decimal(sign + normal)
    except InvalidOperation:
        return fallback
    if not number.is_finite(): return fallback
    if '.' not in normal and 'e' not in normal.lower(): return int(number)
    return _exact_number(number)


# ---------------------------------------------------------------------------
# Null safety and conditionals
# ---------------------------------------------------------------------------

def _switch_case(value, args):
    if len(args) < 2: raise ValueError('switchCase expects a value, then match/result pairs and an optional default')
    wanted = mapping_group_identity(value)
    for index in range(0, len(args) - 1, 2):
        if mapping_group_identity(args[index]) == wanted: return args[index + 1]
    return args[-1] if len(args) % 2 else None


def _null_if(value, args):
    if not args: raise ValueError('nullIf expects a value and at least one value to treat as null')
    wanted = mapping_group_identity(value)
    return None if any(mapping_group_identity(item) == wanted for item in args) else value


def _is_blank(value, args):
    if args: raise ValueError('isBlank takes only the value')
    if value is None: return True
    if isinstance(value, str): return not value.strip()
    return isinstance(value, (list, tuple, dict)) and not value


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------

def _order_by(value, args):
    if len(args) != 1: raise ValueError('orderBy expects records and an array of keys such as ["region", "amount desc"]')
    specs = args[0] if isinstance(args[0], list) else [args[0]]
    if not specs or len(specs) > 16: raise ValueError('orderBy needs between 1 and 16 sort keys')
    keys = []
    for spec in specs:
        match = re.fullmatch(r'\s*(\S+?)(?:\s+(asc|desc))?\s*', spec, re.I) if isinstance(spec, str) else None
        if not match: raise ValueError('orderBy keys must be text such as "amount" or "amount desc"')
        keys.append((match[1], (match[2] or 'asc').lower() == 'desc'))
    rows = _records(value, 'orderBy')
    columns = []
    for path, _ in keys:
        kind, column = None, []
        for position, row in enumerate(rows, 1):
            if not isinstance(row, dict): raise ValueError(f'orderBy record {position}: expected an object')
            field = _sortable(get_path(row, path, single=True))
            if field is not None:
                actual = _comparable(field, 'orderBy', path, position)
                if kind is not None and actual != kind:
                    raise ValueError(f'orderBy record {position}: {path} expected {kind}, received {actual}')
                kind = actual
            column.append(field)
        columns.append(column)

    def compare(left, right):
        for (path, descending), column in zip(keys, columns):
            a, b = column[left], column[right]
            if a is None or b is None:
                if a is None and b is None: continue
                return 1 if a is None else -1  # nulls last in either direction
            if a == b: continue
            result = -1 if a < b else 1
            return -result if descending else result
        return 0
    return [rows[index] for index in sorted(range(len(rows)), key=cmp_to_key(compare))]


def _zip(value, args):
    if len(args) != 1: raise ValueError('zip expects two arrays')
    left, right = _records(value, 'zip'), _records(args[0], 'zip')
    return [[a, b] for a, b in zip(left, right)]


def _by_field(name, value, args):
    if len(args) != 1: raise ValueError(f'{name} expects records and one field path')
    path = _field_path(args[0], name)
    rows = _records(value, name)
    if name == 'countBy':
        counts = {}
        for position, row in enumerate(rows, 1):
            if not isinstance(row, dict): raise ValueError(f'countBy record {position}: expected an object')
            field = get_path(row, path, single=True)
            if field is None: continue
            if isinstance(field, (dict, list)): raise ValueError(f'countBy record {position}: {path} must be a scalar')
            label = _text(field)
            counts[label] = counts.get(label, 0) + 1
        return counts
    best, best_value, kind, total, count, exact = None, None, None, Decimal(0), 0, False
    with localcontext() as context:
        context.prec = 4096
        for position, row in enumerate(rows, 1):
            if not isinstance(row, dict): raise ValueError(f'{name} record {position}: expected an object')
            field = _sortable(get_path(row, path, single=True))
            if field is None: continue
            if name == 'averageBy':
                if isinstance(field, bool) or not isinstance(field, (int, float, Decimal)):
                    raise ValueError(f'averageBy record {position}: {path} must be a number')
                exact = exact or isinstance(field, Decimal)
                total += _decimal(field, 'averageBy')
                count += 1
                continue
            actual = _comparable(field, name, path, position)
            if kind is not None and actual != kind:
                raise ValueError(f'{name} record {position}: {path} expected {kind}, received {actual}')
            kind = actual
            if best is None or (field < best_value if name == 'minBy' else field > best_value):
                best, best_value = row, field
        if name != 'averageBy': return best
        if not count: return None
        context.prec = 34
        average = total / count
    return _exact_number(average) if exact else float(average)


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------

def _hmac_digest(value, args):
    if not args or len(args) > 3: raise ValueError('hmac expects a value, secret key, optional algorithm and output')
    if args[0] in (None, ''): raise ValueError('hmac needs a nonempty secret key')
    algorithm = str(args[1] if len(args) > 1 and args[1] is not None else 'sha256').replace('-', '').lower()
    if algorithm not in ('sha1', 'sha256', 'sha384', 'sha512'):
        raise ValueError('hmac algorithm must be sha1, sha256, sha384 or sha512')
    output = str(args[2] if len(args) > 2 and args[2] is not None else 'hex').lower()
    if output not in ('hex', 'base64'): raise ValueError('hmac output must be hex or base64')
    digest = _hmac.new(_text(args[0]).encode(), _text(value).encode(), getattr(hashlib, algorithm)).digest()
    return digest.hex() if output == 'hex' else base64.b64encode(digest).decode()


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

_NAMES = {name.lower(): name for name in (
    'regexExtract', 'regexExtractAll', 'titleCase', 'camelCase', 'snakeCase', 'kebabCase', 'splitTrim',
    'stripAccents', 'truncate', 'convertTimeZone', 'toEpoch', 'fromEpoch', 'addBusinessDays',
    'businessDaysBetween', 'isoWeek', 'dayOfWeek', 'lastDayOfMonth', 'isDate', 'roundDecimal', 'formatNumber',
    'parseNumber', 'switchCase', 'nullIf', 'isBlank', 'orderBy', 'zip', 'minBy', 'maxBy', 'averageBy',
    'countBy', 'hmac')}


def call(key: str, value: Any, args: list[Any]):
    name = _NAMES[key]
    if name in ('regexExtract', 'regexExtractAll'): return _regex_extract(name, value, args)
    if name in ('titleCase', 'camelCase', 'snakeCase', 'kebabCase'): return _case(name, value, args)
    if name == 'splitTrim': return _split_trim(value, args)
    if name == 'stripAccents': return _strip_accents(value, args)
    if name == 'truncate': return _truncate(value, args)
    if name == 'convertTimeZone':
        if len(args) != 1: raise ValueError('convertTimeZone expects a timestamp and a time zone')
        return _date_value(value).astimezone(time_zone(args[0])).isoformat()
    if name in ('toEpoch', 'fromEpoch'): return _epoch(name, value, args)
    if name == 'addBusinessDays': return _add_business_days(value, args)
    if name == 'businessDaysBetween': return _business_days_between(value, args)
    if name in ('isoWeek', 'dayOfWeek', 'lastDayOfMonth'): return _date_part(name, value, args)
    if name == 'isDate': return _is_date(value, args)
    if name == 'roundDecimal': return _round_decimal(value, args)
    if name == 'formatNumber': return _format_number(value, args)
    if name == 'parseNumber': return _parse_number(value, args)
    if name == 'switchCase': return _switch_case(value, args)
    if name == 'nullIf': return _null_if(value, args)
    if name == 'isBlank': return _is_blank(value, args)
    if name == 'orderBy': return _order_by(value, args)
    if name == 'zip': return _zip(value, args)
    if name in ('minBy', 'maxBy', 'averageBy', 'countBy'): return _by_field(name, value, args)
    return _hmac_digest(value, args)
