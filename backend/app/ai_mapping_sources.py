"""Name the activity a generated mapping reads from.

``${last.order_id}`` and ``${input.Order}`` work at run time, but neither says which
activity supplies the value. ``name_sources`` replaces them with the activity's own
name (``${Map-Fields.order_id}``) wherever that activity is certain:

* ``last``: exactly one ordinary success transition enters the activity, and both
  ends belong to the same groups.
* ``input``: the task's Start runs first and passes that field on unchanged.

Every other reference keeps its original form, so results never change.
"""
from __future__ import annotations

import re

from .ai_builder import _reference_name

_LAST = re.compile(r'\$\{last(?=[.\[}])')
_INPUT = re.compile(r'\$\{input\.([^.\[\]{}]+)(?=[.\[}])')
_ROOTS = {'input', 'last', 'vars', 'properties', 'activities', 'context', 'tasks', 'attributes', 'connections'}
_FAULT_EDGES = ('error', 'fail', 'catch', 'fault')


def _reference(activity):
    """The expression root for an activity, or None when its name cannot be used directly."""
    name = activity['id']
    return name if name == _reference_name(activity.get('name') or '') and name not in _ROOTS else None


def _groups(task, activity_id):
    return {group['id'] for group in task.get('groups') or [] if activity_id in (group.get('member_activity_ids') or [])}


def _replace(value, pattern, replacement):
    if isinstance(value, str):
        return pattern.sub(replacement, value)
    if isinstance(value, list):
        return [_replace(item, pattern, replacement) for item in value]
    if isinstance(value, dict):
        return {key: _replace(item, pattern, replacement) for key, item in value.items()}
    return value


def _passed_on(start):
    """Fields that Start copies unchanged. None means the whole task input."""
    mappings = (start.get('config') or {}).get('inputMappings') or {}
    if not mappings:
        return None
    return {key for key, value in mappings.items() if value == '${input.' + key + '}'}


def _downstream(task, activity_id):
    reached, queue = set(), [activity_id]
    while queue:
        current = queue.pop()
        for edge in task.get('transitions') or []:
            if edge['source'] == current and edge['target'] not in reached:
                reached.add(edge['target'])
                queue.append(edge['target'])
    return reached


def name_sources(project):
    for task in project['tasks']:
        activities = {activity['id']: activity for activity in task['activities']}
        starts = [activity for activity in task['activities'] if activity['type'] == 'start']
        start = starts[0] if len(starts) == 1 and _reference(starts[0]) else None
        after_start = _downstream(task, start['id']) if start else set()
        passed = _passed_on(start) if start else set()

        def from_start(match):
            return '${' + start['id'] + '.' + match[1] if passed is None or match[1] in passed else match[0]

        for activity in task['activities']:
            config = activity.get('config') or {}
            incoming = [edge for edge in task.get('transitions') or [] if edge['target'] == activity['id']]
            source = activities.get(incoming[0]['source']) if len(incoming) == 1 else None
            certain = (source and source['type'] != 'catch' and _reference(source)
                       and not any(word in str(incoming[0].get('type') or '').lower() for word in _FAULT_EDGES)
                       and _groups(task, source['id']) == _groups(task, activity['id']))
            for key in ('inputMappings', 'mappings'):
                if not config.get(key):
                    continue
                if certain:
                    config[key] = _replace(config[key], _LAST, '${' + source['id'])
                if activity['id'] in after_start:
                    config[key] = _replace(config[key], _INPUT, from_start)
