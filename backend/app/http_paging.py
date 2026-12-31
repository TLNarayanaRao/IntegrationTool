"""Read every page of a REST collection as one result."""
from __future__ import annotations

import re
import time
import urllib.parse

from .text_safety import query_pairs

MODES = ('none', 'link_header', 'next_url', 'cursor', 'page', 'offset')


def paging_mode(cfg):
    mode = str(cfg.get('pagination') or 'none')
    if mode not in MODES:
        from .http_transport import HTTPFault
        raise HTTPFault('Pagination must be one of ' + ', '.join(MODES), 'HTTP_CONFIGURATION', 400)
    return None if mode == 'none' else mode


def _value(document, path):
    """The value at a dotted path; None when a part is missing."""
    for part in [item for item in str(path or '').split('.') if item]:
        if isinstance(document, dict):
            document = document.get(part)
        elif isinstance(document, list) and part.isdigit() and int(part) < len(document):
            document = document[int(part)]
        else:
            return None
    return document


def next_link(value):
    """The rel="next" target of an RFC 8288 Link header."""
    text = ', '.join(value) if isinstance(value, list) else str(value or '')
    for match in re.finditer(r'<([^>]*)>((?:\s*;\s*[\w*!#$&+.^`|~-]+(?:\s*=\s*(?:"[^"]*"|[^",;\s]*))?)*)', text):
        relation = re.search(r';\s*rel\s*=\s*(?:"([^"]*)"|([^",;\s]*))', match[2], re.I)
        if relation and 'next' in (relation[1] or relation[2] or '').lower().split():
            return match[1]
    return None


def _origin(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme.lower(), (parts.hostname or '').lower(), parts.port or (443 if parts.scheme == 'https' else 80)


def paged(cfg, send):
    from .http_messages import multi_values, object_value, request_config
    from .http_transport import HTTPFault, number
    def fault(message, kind='HTTP_CONFIGURATION', status=400):
        return HTTPFault(message, kind, status)
    mode = paging_mode(cfg)
    structured = request_config(cfg)
    if str(structured.get('method') or 'GET').upper() != 'GET':
        raise fault('Pagination requires the GET method')
    if structured.get('responseFile') or structured.get('responseBodyMode') == 'binary':
        raise fault('Pagination reads JSON pages; it cannot be combined with a response file or binary body')
    pages, items_limit = int(number(cfg, 'maxPages', 100, 1, 100000)), int(number(cfg, 'maxItems', 100000, 1, 10000000))
    size = int(number(cfg, 'pageSize', 0, 0, 1000000))
    parameter = str(cfg.get('pageParameter') or {'page': 'page', 'offset': 'offset', 'cursor': 'cursor'}.get(mode, ''))
    if mode in ('next_url', 'cursor') and not cfg.get('pageNextPath'):
        raise fault('Enter the response field that holds the next page')
    position = int(number(cfg, 'pageStart', 1 if mode == 'page' else 0, 0))
    base_query = dict(object_value(structured.get('query'), 'Query parameters'))
    if size and cfg.get('pageSizeParameter'):
        base_query[str(cfg['pageSizeParameter'])] = size
    if mode in ('page', 'offset'):
        base_query[parameter] = position
    request = {**cfg, 'query': base_query}
    if isinstance(cfg.get('RestInputRequest'), dict):  # keep the mapped request, but let this query decide
        root = dict(cfg['RestInputRequest'])
        root['Config'] = {key: value for key, value in (root.get('Config') or {}).items() if key not in ('QueryParameters', 'QueryString')}
        request['RestInputRequest'] = root
    deadline = time.monotonic() + number(cfg, 'activityTimeoutSeconds', 180, 1)
    collected, count, previous, seen, result, more = [], 0, None, set(), None, None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise fault('HTTP activity timeout', 'HTTP_TIMEOUT', 504)
        trace = {}
        response = send({**request, '_remainingSeconds': remaining, '_sentRequest': trace})
        count += 1
        body = response['body']
        items = _value(body, cfg.get('pageItemsPath'))
        if items is None and (cfg.get('pageItemsPath') or body in (None, '')):
            items = []
        if not isinstance(items, list):
            raise fault('The page has no list at "Items field"', 'HTTP_BAD_RESPONSE', 502)
        if items and previous == items:
            raise fault('The endpoint returned the same page twice; check the pagination settings', 'HTTP_BAD_RESPONSE', 502)
        previous = items
        collected.extend(items)
        result, more = response, None
        if mode == 'link_header':
            more = next_link(next((value for key, value in response['headers'].items() if key.lower() == 'link'), None))
        elif mode in ('next_url', 'cursor'):
            more = _value(body, cfg['pageNextPath'])
            more = None if more in (None, '', False) else str(more)
        elif items and not (size and len(items) < size):
            position += len(items) if mode == 'offset' else 1
            more = position
        if more is None or count >= pages or len(collected) >= items_limit:
            break
        if mode in ('link_header', 'next_url'):
            current = trace['url']
            target = urllib.parse.urljoin(current, more)
            if _origin(target) != _origin(current):
                raise fault('The next page is on another server', 'HTTP_SECURITY', 403)
            if target in seen or target == current:
                raise fault('The endpoint returned the same page twice; check the pagination settings', 'HTTP_BAD_RESPONSE', 502)
            seen.add(target)
            parts = urllib.parse.urlsplit(target)
            # The link carries its own query; keep it as the only one.
            following = {**request, 'query': multi_values(query_pairs(parts.query))}
            if parts.path != urllib.parse.urlsplit(current).path:
                following.update(url=urllib.parse.urlunsplit(parts._replace(query='', fragment='')), pathParameters=None)
                if following.get('openApiDocument'):
                    raise fault('The next page has another path than the OpenAPI operation; read it without the OpenAPI document', 'HTTP_BAD_RESPONSE', 502)
                moved = True
            else:
                moved = False
            if moved and isinstance(following.get('RestInputRequest'), dict):
                root = dict(following['RestInputRequest'])
                root['Config'] = {key: value for key, value in root['Config'].items()
                                  if key not in ('requestURI', 'RequestURI', 'URIParameters', 'host', 'Host', 'port', 'Port', 'scheme')}
                following['RestInputRequest'] = root
            request = following
        else:
            if mode == 'cursor':
                if more in seen:
                    raise fault('The endpoint returned the same page twice; check the pagination settings', 'HTTP_BAD_RESPONSE', 502)
                seen.add(more)
            request['query'] = {**request['query'], parameter: more}
    truncated = more is not None or len(collected) > items_limit
    collected = collected[:items_limit]
    result = {**result, 'body': collected, 'pageCount': count, 'itemCount': len(collected), 'truncated': truncated}
    if isinstance(result.get('RestOutputResponse'), dict):
        result['RestOutputResponse'] = {**result['RestOutputResponse'], 'body': collected}
    return result
