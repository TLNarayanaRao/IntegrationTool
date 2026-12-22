"""Tie the field names people write in rules ("status") to the fields of the attached source schema.

The name is matched automatically where possible. ``rule_fields`` holds the choices made in the
AI Build dialog for names that could not be matched or were matched to the wrong field.
"""
from __future__ import annotations

import re

MAX_FIELDS = 2000
REQUEST_FIELD = re.compile(r'\$\{input\.request\.([\w.-]+)\}')


class RuleFieldError(ValueError):
    """A rule names a field that needs a choice. ``suggested`` are the closest schema fields."""

    def __init__(self, message, field, suggested=(), fields=()):
        super().__init__(message)
        self.field = field
        self.suggested = list(suggested)[:20]
        self.fields = sorted(fields)[:MAX_FIELDS]

    def detail(self):
        return {'field': self.field, 'suggested': self.suggested, 'fields': self.fields, 'message': str(self)}


def choose(condition, rule_fields):
    """Replace the written field names with the fields chosen in the dialog."""
    if not rule_fields:
        return condition
    return REQUEST_FIELD.sub(lambda match: '${input.request.' + rule_fields.get(match[1], match[1]) + '}', condition)


def review(written, bound, known, reason=''):
    """One row per field name in a rule: what was written, the schema field it reads, and whether that exists."""
    return [{'field': field, 'path': path, 'known': path in known, 'rule': reason}
            for field, path in zip(REQUEST_FIELD.findall(written), REQUEST_FIELD.findall(bound))]


def unique(rows):
    return list({row['field']: row for row in rows}.values())
