"""XML namespace matching for imported documents."""
import re
from collections import deque
from urllib.parse import quote, urlsplit


def legacy_namespace(uri, path):
    """Recognize an external XML vocabulary from its declared namespace path."""
    if not uri:
        return False
    try:
        parts = urlsplit(uri)
        return (parts.scheme in ('http', 'https') and bool(parts.hostname)
                and parts.path == path and not parts.query and not parts.fragment)
    except ValueError:
        return False


def legacy_name(tag, name, path):
    if not isinstance(tag, str) or not tag.startswith('{'):
        return False
    uri, _, local = tag[1:].partition('}')
    return local == name and legacy_namespace(uri, path)


def xml_mapping_key(name, namespace):
    """Encode a colliding QName without path or expression delimiters."""
    prefix = '@' if name.startswith('@') else ''
    encoded = quote(namespace or '', safe='').replace('.', '%2E').replace('~', '%7E')
    return f'{prefix}Q~{encoded}~{name.removeprefix("@")}'


def xml_mapping_field(properties, tag, *, attribute=False):
    namespace, _, name = tag[1:].partition('}') if tag.startswith('{') else ('', '', tag)
    local = ('@' if attribute else '') + name
    field = properties.get(local, {})
    item = field.get('items', {}) if field.get('type') == 'array' else field
    xml = item.get('xml', {})
    if field and ((xml.get('namespace') or '') == namespace or not xml):
        return local, field
    if properties:
        key = xml_mapping_key(local, namespace)
        if key in properties:
            return key, properties[key]
    return local, {}

def has_repeating_xml_compositor(schema):
    return isinstance(schema, str) and schema.lstrip().startswith('<') and bool(re.search(
        r"""<(?:[\w.-]+:)?(?:choice|sequence|group|all)\b[^>]*\bmaxOccurs\s*=\s*["'](?![01]["'])""", schema))


XML_ORDER = '#xmlOrder'


def has_xml_order(keys, shape):
    """Detect sibling orders that XML objects must carry across field mappings."""
    groups = (shape or {}).get('x-mina-orderedGroups', ())
    if groups:
        present = set(keys)
        return any(len(present.intersection(group)) > 1 for group in groups)
    # An XML document without a schema has no declaration order. Its normal
    # object representation groups each key at its first appearance.
    if shape:
        return False
    closed = set()
    previous = None
    for key in keys:
        if key != previous:
            if key in closed:
                return True
            if previous is not None:
                closed.add(previous)
            previous = key
    return False


def ordered_xml_children(children, order, shape=None):
    """Replay each order against current values, keeping schema group positions."""
    if order is None or order == []:
        return children
    if not isinstance(order, list) or any(not isinstance(key, str) for key in order):
        raise ValueError(f'{XML_ORDER} must be an array of XML child names')
    groups = (shape or {}).get('x-mina-orderedGroups', ())
    if shape and not groups:
        return children
    group_by_name = {key: index for index, group in enumerate(groups) for key in group}
    # A QName can appear in distinct particles of a valid model. A complete
    # recorded order can distinguish those positions even when its keys alone cannot.
    if len(group_by_name) < sum(map(len, groups)):
        groups = ()
    positions = {}
    queues = {}
    for index, (key, _) in enumerate(children):
        group = group_by_name.get(key) if groups else 0
        if group is None:
            continue
        positions.setdefault(group, []).append(index)
        queues.setdefault(key, deque()).append(index)
    selected = {}
    consumed = set()
    for key in order:
        queue = queues.get(key)
        if queue:
            index = queue.popleft()
            group = group_by_name[key] if groups else 0
            selected.setdefault(group, []).append(children[index])
            consumed.add(index)
    result = list(children)
    for group, entries in selected.items():
        indices = positions[group]
        entries.extend(children[index] for index in indices if index not in consumed)
        for index, entry in zip(indices, entries):
            result[index] = entry
    return result


def translate_xml_order(value, aliases):
    if not isinstance(value, list) or not isinstance(aliases, dict):
        return []
    return [aliases[key] for key in value if isinstance(key, str) and key in aliases]
