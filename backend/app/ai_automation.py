"""Compile explicit business steps and scoped state before testing a Router design."""
from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import urlsplit

from .models import Project
from .mypyunit import check_case, run_case, validate_suite
from .ai_query_plan import query_plan

NAME = r'[A-Za-z_][A-Za-z0-9_]*'
PATH = r'[A-Za-z_][\w-]*(?:\.[\w-]+)*'
METHOD = r'GET|POST|PATCH|PUT|DELETE|HEAD'
URL = r'https://[^\s,;]+'
DATABASE = {'SELECT':'query', 'INSERT':'insert', 'UPDATE':'update', 'SQL_DELETE':'delete'}
SETTING = re.compile(
    rf'(?:set|assign|store|save|create|initialize|remember)\s+(?:an?\s+)?'
    rf'(?:(task|process|job|application|shared)(?:\s+shared)?\s+)?variable\s+(?:named\s+)?({NAME})'
    rf'(?:\s+(?:as|of type)\s+(string|integer|number|boolean|object|array))?'
    rf'\s*(?:=|from\b|to\b|with\b)\s*(?:the\s+)?(?:parsed\s+)?(.+)', re.I)


def endpoint(url):
    parts = urlsplit(url)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None or parts.fragment
            or parts.query or '{' in parts.netloc or '$' in url or '\\' in url or '"' in url):
        raise ValueError('Provide an HTTPS endpoint without credentials, query strings or fragments.')
    return url


def extract(text, tables=None):
    plan = dict(variables=[], steps={}, issues=[], fixes=[], settings={}, security=set(), reads=[], headers={})
    # Keep examples, inline contracts and formulas out of the directive parser.
    parts = re.split(r'(^[ \t]*(?:```|~~~)[^\n]*)', text, flags=re.M)
    for i in range(0, len(parts), 4):
        keep = []
        for line in parts[i].splitlines():
            response = re.fullmatch(r'\s*([\w-]+)\s+(?:returns|responds with)\s+(?:a\s+)?JSON\s*:?\s*(\{.*\}|\[.*\])\.?\s*', line, re.I)
            if response:
                from .mapper_assistant import _sample
                name, raw = response.groups()
                if name in plan.setdefault('responses', {}):
                    raise ValueError(f'Duplicate response example for {name}.')
                try:
                    plan['responses'][name] = _sample(json.loads(raw))
                except (ValueError, RecursionError):
                    raise ValueError(f'Provide a valid JSON response example for {name}.') from None
                continue
            fallback = re.fullmatch(r'\s*(?:on|if) ([\w-]+) (?:returns )?HTTP (\d{3})[,:]? (?:return|use) (?:JSON )?(.+?)\.?\s*',line,re.I)
            if fallback:
                name, status, literal = fallback.groups()
                if status not in ('404','410','429','500','502','503','504'):
                    raise ValueError('Choose a missing record or temporary service error for lookup recovery.')
                try:
                    value = json.loads(literal)
                    encoded = json.dumps(value,allow_nan=False)
                except (ValueError,RecursionError):
                    raise ValueError('Provide a valid JSON object for the lookup fallback.') from None
                if not isinstance(value,dict) or '$' in encoded or len(encoded)>4096:
                    raise ValueError('Use a small literal JSON object without expressions for the fallback.')
                plan.setdefault('handlers',[]).append((name,status,value))
                continue
            if re.match(r'^\s*(?:on|if) [\w-]+ (?:returns )?HTTP \d',line,re.I):
                raise ValueError('Use On LookupName HTTP 404 return JSON {"found":false} on its own line.')
            for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Za-z])', line):
                s = sentence.strip().rstrip('.').strip()
                if not s:
                    continue
                if re.search(r'\b(?:client[_ ]?secret|password|bearer token|api[- ]?key)\s*[:=]\s*\S', s, re.I):
                    raise ValueError('Leave credentials out of the prompt. Supply password properties after generation.')
                implicit = re.fullmatch(rf'(?:set|create|initialize) (?:an? )?(job|application|shared|task|process)(?: shared)? variable (?:named )?({NAME})', s, re.I)
                if implicit:
                    name = implicit[2]
                    source = next((v[3] for v in plan['variables'] if v[1] == name), name)
                    s += ' from ' + source
                    plan['fixes'].append(f'Inferred {source} as the initial source for {name}.')
                if m := SETTING.fullmatch(s):
                    scope, name, kind, source = m.groups()
                    if source.lower().endswith(' and log it'):
                        source = source[:-11].rstrip()
                        plan['reads'].append((scope or 'task',name,None,'log'))
                    if re.search('password|secret|token|api_?key', name, re.I):
                        raise ValueError('Use managed authentication instead of storing secrets in variables.')
                    if triage := re.fullmatch(r'(.+?) (?:across|between) (?:all )?(jobs|tasks|subtasks)', source, re.I):
                        source = triage[1]
                        scope = scope or ('application' if triage[2].lower() == 'jobs' else 'job')
                    plan['variables'].append(((scope or '').lower(), name, (kind or '').lower(), source))
                    continue
                if re.fullmatch(r'(?:create|generate) (?:a )?correlation id', s, re.I):
                    plan['variables'].append(('job','correlationId','string','transactionId'))
                    continue
                header = re.fullmatch(rf'(?:set|add) (?:the )?(?:HTTP )?header ([A-Za-z][\w-]*) from '
                                      rf'(?:(job|application)(?: shared)? variable ({NAME})|request\.({PATH}))', s, re.I)
                if header:
                    field = header[1].lower()
                    if field in ('authorization','proxy-authorization','cookie','host','content-length','transfer-encoding','connection'):
                        raise ValueError('Use authentication settings and leave transport headers to the HTTP client.')
                    if field in plan['headers']:
                        raise ValueError(f'Duplicate HTTP header {field}.')
                    plan['headers'][field] = header.groups()[1:]
                    continue
                if m := re.fullmatch(rf'(?:read|get)(?: the)? (task|job|application|shared|process)(?: shared)? variable(?: ({NAME}))?(?: in ({NAME}))?( and log it)?', s, re.I):
                    plan['reads'].append(m.groups())
                    continue
                if m := re.fullmatch(r'(?:create|add|use) (?:separate |named )?sub[ -]?tasks?(?: named| called)? (.+)', s, re.I):
                    names = re.split(r',\s*(?:and\s+)?|\s+and\s+', m[1])
                    if all(re.fullmatch(r'[\w-]+', n) for n in names):
                        for name in names:
                            plan['steps'].setdefault(name, None)
                        continue
                if plan['steps'] and re.fullmatch('call them in order', s, re.I):
                    continue
                branch = re.fullmatch(r'(?:if|when) (.+?),? (?:then )?call ([\w-]+)[,;]? (?:else|otherwise) call ([\w-]+)', s, re.I)
                if branch:
                    from .ai_rule_inference import infer_rule
                    from .ai_build_stages import compile_condition
                    if plan.get('branch') or branch[2] == branch[3]:
                        raise ValueError('Use one decision with two distinct named subtasks.')
                    inferred = None if '${' in branch[1] else infer_rule('Skip when ' + branch[1])
                    condition = compile_condition(inferred[1] if inferred else branch[1], 'Subtask decision')
                    plan['branch'] = (condition, branch[2], branch[3])
                    for name in branch.group(2,3):
                        plan['steps'].setdefault(name, None)
                    continue
                body_link = re.fullmatch(rf'(?:use|pass|send) (?:the )?(?:enrichment\.)?((?!(?:the|a|an|its|this|that|each)\b)[\w-]+)(?:\.({PATH})| (?:output|result)) (?:as (?:the )?(?:input|body|request body) (?:of|for|to)|to) ([\w-]+)(?: as (?:the )?(?:input|body|request body))?',s,re.I)
                if body_link:
                    plan.setdefault('links',[]).append((body_link[1], body_link[2] or '', body_link[3], 'body'))
                    continue
                binding = re.fullmatch(rf'(?:use|pass) (?:enrichment\.)?([\w-]+)\.({PATH}) (?:as|to) ([\w-]+)\.({NAME})',s,re.I)
                if binding:
                    plan.setdefault('links',[]).append(binding.groups())
                    continue
                auto = re.fullmatch(r'(?:automatically )?(?:parallelize (?:independent )?(?:reads|lookups)|run independent (?:reads|lookups) in parallel)(?: with concurrency (\d+))?',s,re.I)
                if auto:
                    plan['autoParallel'] = int(auto[1] or 4)
                    if not 2 <= plan['autoParallel'] <= 24:
                        raise ValueError('Use concurrency from 2 to 24.')
                    continue
                parallel = re.fullmatch(r'(?:run|execute|call) (.+?) (?:in parallel|concurrently)(?: with concurrency (\d+))?',s,re.I)
                if parallel:
                    names = re.split(r',\s*(?:and\s+)?|\s+and\s+', parallel[1],flags=re.I)
                    limit = int(parallel[2] or min(4,len(names)))
                    if (len(set(names)) != len(names) or not 2 <= len(names) <= 24
                            or not 2 <= limit <= 24 or any(not re.fullmatch(r'[\w-]+', n) for n in names)):
                        raise ValueError('Choose 2–24 distinct named reads and concurrency from 2 to 24.')
                    plan.setdefault('blocks',[]).append((names,limit))
                    continue
                if re.fullmatch(r'(?:automatically )?(?:recover|correct|retry)(?: from)? transient (?:read |runtime )?(?:errors|failures)',s,re.I):
                    plan['recover'] = True
                    continue
                script = re.fullmatch(r'(?:custom )?(?:auth|authentication|token) script:\s*(.*)',s,re.I)
                if script:
                    from .http_transport import authentication_script
                    if 'script' in plan:
                        raise ValueError('Combine authentication instructions into one script.')
                    authentication_script(script[1])
                    plan['script'] = script[1]
                    continue
                custom = re.fullmatch(
                    rf'(?:use )?custom authentication(?: using)?[: ]+POST ({URL}) (?:with|using) JSON fields ({NAME}) and ({NAME}),? '
                    rf'(?:read )?token (?:from|at) ({PATH})(?:,? (?:expiry|expires in) (?:from |at )?({PATH}))?'
                    rf'(?:,? (?:send )?in (?:header )?([\w-]+))?(?: for ([\w-]+))?', s,re.I)
                if custom:
                    url, client, secret, token, expiry, header, target = custom.groups()
                    if client == secret or (header and not re.fullmatch(r'X-[a-z0-9_-]+',header,re.I)):
                        raise ValueError('Use different login fields and an X- header, or omit the header for Bearer.')
                    if plan.get('custom'):
                        raise ValueError('Specify one custom token service.')
                    plan.update(token=endpoint(url),custom=dict(clientField=client,secondField=secret,
                                tokenPath=token,expiryPath=expiry or '',header=header or ''))
                    plan['security'].add('oauth2')
                    if target:
                        plan['authTarget'] = target
                    continue
                if re.match(r'(?:use )?custom authentication\b',s,re.I):
                    raise ValueError('Use Custom authentication: POST https://host/login with JSON fields user and password, token from data.token.')
                step = re.fullmatch(r'(?:sub[ -]?task\s+)?([\w-]+)\s*:\s*(.+)', s, re.I)
                action = step[2] if step else s
                if step and (sql := query_plan(action, tables, plan['fixes'])):
                    if plan['steps'].get(step[1]):
                        raise ValueError('Duplicate subtask name: '+step[1])
                    # Keep HTTP DELETE distinct from a database write.
                    plan['steps'][step[1]] = ('SQL_DELETE', sql[1]) if sql[0]=='DELETE' else sql
                    if sql[0] != 'SELECT':
                        plan['issues'].append(f'Review the {sql[0]} in {step[1]} before enabling database writes.')
                    continue
                if re.fullmatch(r'(?:check|look up|retrieve|get) (?:the )?inventory (?:from|in|using) (?:postgresql|postgres|a database)', s, re.I):
                    plan['steps'].setdefault('CheckInventory', None)
                    plan['issues'].append('Supply CheckInventory: SELECT ... with the table, columns and named parameters.')
                    continue
                if re.fullmatch(r'(?:check|validate) (?:the )?customer eligibility', s, re.I):
                    plan['steps'].setdefault('ValidateEligibility', None)
                    continue
                if re.fullmatch(r'(?:get|fetch|retrieve) (?:the )?customer (?:details|data) from (?:a |the )?(?:rest |https? )?api(?: using oauth\s*2(?:\.0)?)?', s, re.I):
                    plan['steps']['FetchCustomer'] = ('GET','')
                    if 'oauth' in s.lower():
                        plan['security'].add('oauth2')
                        plan['authTarget'] = 'FetchCustomer'
                    continue
                lookup = re.fullmatch(rf'(?:get|fetch|retrieve|look up) (?:the )?([\w ]+?) from (?:the )?(?:REST API |API )?({URL})', s, re.I)
                if lookup:
                    title = 'Fetch' + ''.join(word.capitalize() for word in lookup[1].split())
                    plan['steps'][title] = ('GET', endpoint(lookup[2]))
                    continue
                if step and (m := re.fullmatch(rf'({METHOD})\s+({URL})', action, re.I)):
                    if plan['steps'].get(step[1]):
                        raise ValueError('Duplicate subtask name: '+step[1])
                    plan['steps'][step[1]] = (m[1].upper(), endpoint(m[2]))
                    continue
                if re.search(r'\b(?:oauth\s*2(?:\.0)?|client credentials)\b', s, re.I) and not re.match(r'(?:host|listen|receive|never|do not)\b', s, re.I):
                    plan['security'].add('oauth2')
                    if target := re.search(r'\bfor (?:subtask )?([\w-]+)$', s, re.I):
                        plan['authTarget'] = target[1]
                    if m := re.search(rf'(?:from|at|token (?:endpoint|url)\s*[:=]?)\s+({URL})', s, re.I):
                        plan['token'] = endpoint(m[1])
                    if m := re.search(r'\bscope\s*[:=]?\s+([\w:./-]+)', s, re.I):
                        plan['scope'] = m[1]
                    if re.search('refresh.token|authorization.code', s, re.I):
                        plan['grant'] = 'authorization_code' if re.search('authorization.code',s,re.I) else 'refresh_token'
                    if not re.search(rf'\b(?:{METHOD})\b.*https://', s, re.I):
                        continue
                if re.match(r'(cache|save|store|reuse) (the )?(access |bearer )?token\b', s, re.I):
                    plan['fixes'].append('Use the HTTP token cache instead of persisting access tokens in variables.')
                    plan['security'].add('oauth2')
                    continue
                for pattern, mode in [(r'\b(?:mutual TLS|mTLS)\b','mtls'), (r'\bbasic auth(?:entication)?\b','basic'),
                                      (r'\bAPI[- ]key\b','apikey'), (r'\bJWT\b','jwt'), (r'\bbearer token\b','bearer')]:
                    # "Verify JWT" / "Sign JWT" are token activities, not outbound HTTP authentication.
                    if mode == 'jwt' and re.search(r'\b(?:verify|sign|decode|create|generate|validate|issue)\s+(?:the\s+|a\s+)?JWT\b', s, re.I):
                        continue
                    if re.search(pattern, s, re.I) and not re.match(r'(?:receive|host|listen|do not|never)\b', s, re.I):
                        plan['security'].add(mode)
                        if mode == 'apikey' and (header := re.search(r'\bheader\s+([A-Za-z][\w-]*)', s, re.I)):
                            plan['header'] = header[1]
                if (m := re.search(rf'\b({METHOD})\s+(?:(?:the )?(?:order|payload|message|data|result|request) to\s+)?({URL})', s, re.I)) and not re.search(r'\b(?:never|not|if|when|unless)\b', s[:m.start()], re.I):
                    if 'endpoint' in plan:
                        raise ValueError('Give additional HTTP calls a subtask name, for example FetchCustomer: GET https://example.org/customers/{id}')
                    plan['endpoint'] = (m[1].upper(), endpoint(m[2]))
                    if re.search(r'\b(?:receive|consume|listen|host)\b', s[:m.start()], re.I):
                        keep.append(re.sub(r'\s*(?:and|then|,)\s*$', '', s[:m.start()], flags=re.I))
                    keep.append('Send an HTTP request.')
                    continue
                if plan['security'] and re.fullmatch(r'(?:use|enable|configure) (?:basic authentication|basic auth|a bearer token|bearer token|JWT|mTLS|mutual TLS|an? API[- ]key(?: in header [\w-]+)?)', s, re.I):
                    continue
                keep.append(sentence)
        parts[i] = '\n'.join(keep) + '\n'
    if plan.get('autoParallel') and plan.get('blocks'):
        raise ValueError('Choose automatic scheduling or explicitly named parallel groups.')
    if any(plan.get(k) for k in ('links','handlers','autoParallel','blocks','responses')) and not plan['steps']:
        raise ValueError('Define named lookup steps before binding their results.')
    if 'script' in plan:
        if not plan.get('custom'):
            raise ValueError('An authentication script requires a custom HTTPS login step.')
        plan['custom']['script'] = plan['script']
        plan['fixes'].append('Validated the login response script before binding the session header.')
    if tables is not None:
        if not any(step and step[0] in DATABASE for step in plan['steps'].values()):
            raise ValueError('Add a named database step or clear the database selection.')
        plan['fixes'].append(f'Checked SQL identifiers against {len(tables)} discovered tables and views.')
    if len(plan['steps']) > 24 or len(plan['variables']) > 64:
        raise ValueError('Split the design into smaller requests of up to 24 named steps and 64 variables.')
    if not any(plan.get(k) for k in ('variables','steps','security','endpoint','reads','headers','recover')):
        return text, None
    prompt = ''.join(parts)
    if (plan['variables'] or plan['steps'] or plan.get('endpoint')) and not re.search(
            r'\b(?:parse (?:the )?(?:json|xml)|(?:do not|never|without)\s+pars(?:e|ing))\b',prompt,re.I):
        if m := re.search(r'\breceive (json|xml) from\b', prompt, re.I):
            end = prompt.find('\n', m.end())
            if end == -1:
                end = len(prompt)
            prompt = prompt[:end] + '\nParse ' + m[1] + '.' + prompt[end:]
            plan['fixes'].append('Inserted a parser before accessing request fields.')
    return prompt, plan


def prop(plan, name, value='', dtype='string'):
    name = 'integration.' + name
    plan['settings'][name] = dict(key=name, value=value, data_type=dtype)
    if value == '':
        plan['issues'].append('Configure ' + name + ' in each deployment environment.')
    return '${properties.' + name + '}'


def configure_http(plan, resource, activity, method, url, prefix, secure):
    cfg = activity['config']
    # A dotted placeholder needs a flat wire name. Nested pathParameters
    # would otherwise become a single object in the outgoing URI.
    paths = {}
    def placeholder(match):
        key = match[1]
        if '.' not in key:
            return match[0]
        if key in paths:
            return '{'+paths[key]+'}'
        wire = 'minaPath'+str(len(paths))
        while '{'+wire+'}' in url or wire in paths.values():
            wire += '_'
        paths[key] = wire
        return '{'+wire+'}'
    url = re.sub(r'\{([\w.-]+)\}',placeholder,url)
    cfg.update(method=method, url=prop(plan, prefix + '.url', url))
    bindings = cfg.setdefault('inputMappings', {})
    if method in ('GET','HEAD','DELETE'):
        bindings.pop('body', None)
        cfg.pop('body', None)
    elif prefix == 'publication':
        # The stage compiler may already have selected a mapped document or
        # renderer output. Endpoint and authentication planning must preserve it.
        bindings.setdefault('body', '${input.value}')
    else:
        bindings['body'] = '${input.request}'
    for key in re.findall(r'\{([\w.-]+)\}', url):
        bindings['pathParameters.' + key] = '${input.request.' + key + '}'
    for key, wire in paths.items():
        if key.startswith('enrichment.') and prefix != 'publication':
            parts = key.split('.',2)
            if len(parts)!=3 or not re.fullmatch(PATH,parts[2]):
                raise ValueError('Use enrichment.Step.field for a lookup path.')
            plan.setdefault('links',[]).append((parts[1],parts[2],prefix,wire))
        else:
            path = key if key.startswith(('enrichment.','request.')) else 'request.'+key
            bindings['pathParameters.'+wire] = '${input.'+path+'}'
    conn = resource['config']
    conn.update(connectorMode='client', tlsEnabled=True, verifyTls=True, confidentiality=True)
    cfg.update(followRedirects=False, verifyTls=True)
    if plan.get('recover') and method in ('GET','HEAD'):
        cfg.setdefault('advanced',{}).update(retryEnabled=True,retryCount=2,retryIntervalSeconds=1,
            retryBackoff='exponential',retryMaxElapsedSeconds=30,retryRespectRetryAfter=True,
            retryFaultTypes='408,429,502,503,504,HTTP_TIMEOUT,HTTP_CONNECTIVITY')
        plan['fixes'].append(f'{prefix} retries transient reads twice with exponential backoff and a 30 second budget.')
    if not secure:
        return
    modes = plan['security'].copy()
    if 'oauth2' in modes:
        modes.discard('bearer')
    if 'mtls' in modes:
        modes.remove('mtls')
        conn.update(clientCertificateFile=prop(plan,'auth.certificateFile'), clientKeyFile=prop(plan,'auth.keyFile'))
    if len(modes) > 1:
        raise ValueError('Choose one outbound authentication method, optionally with mutual TLS.')
    mode = next(iter(modes), '')
    def secret(key):
        return prop(plan,'auth.' + key, '', 'password')
    if mode == 'oauth2':
        grant = plan.get('grant','client_credentials')
        conn.update(authentication='OAuth2', oauthGrantType=grant,
                    oauthClientId=prop(plan,'auth.clientId'), oauthClientSecret=secret('clientSecret'),
                    oauthTokenUrl=prop(plan,'auth.tokenUrl', plan.get('token','')), oauthClientAuthentication='basic')
        if grant == 'authorization_code':
            conn.update(oauthAuthorizationCode=secret('authorizationCode'),oauthRedirectUri=prop(plan,'auth.redirectUri'),
                        oauthCodeVerifier=secret('codeVerifier'))
        elif grant == 'refresh_token':
            conn['oauthRefreshToken'] = secret('refreshToken')
        if plan.get('custom'):
            if grant != 'client_credentials':
                raise ValueError('Use a custom login or a standard OAuth grant, not both.')
            conn['sessionExchange'] = plan['custom']
        if method in ('GET','HEAD'):
            cfg['renewRejectedSession'] = True
        if plan.get('scope'):
            conn['oauthScope'] = prop(plan,'auth.scope', plan['scope'])
    elif mode == 'basic':
        conn.update(authentication='Basic', username=prop(plan,'auth.username'), password=secret('password'))
    elif mode in ('bearer','jwt'):
        conn.update(authentication='Bearer', bearerToken=secret('bearerToken'))
    elif mode == 'apikey':
        header = plan.get('header','X-API-Key')
        if header.lower() in ('host','content-length','transfer-encoding','connection'):
            raise ValueError('Choose an API key header other than a transport header.')
        cfg.setdefault('headers', {})[header] = secret('apiKey')
    if mode:
        # A generated activity must not override the selected connection with a default.
        cfg.pop('authentication', None)
        plan['fixes'].append(f'Bound {mode} authentication to {prefix} only and kept credentials in password properties.')


def splice(task, after, nodes):
    if not nodes:
        return
    edges = [e for e in task['transitions'] if e['source'] == after['id'] and e['type'] == 'success']
    if len(edges) != 1:
        raise ValueError('Cannot insert generated activities on an ambiguous path in ' + task['name'])
    link = edges[0]
    end = link['target']
    link['target'] = nodes[0]['id']
    for a, b in zip(nodes, [*nodes[1:], {'id':end}]):
        task['transitions'].append(dict(id='after-'+a['id'], source=a['id'], target=b['id'], type='success'))
    index = task['activities'].index(after)+1
    task['activities'][index:index] = nodes
    for i, step in enumerate(task['activities']):
        step['position']['x'] = 80 + 195*i


def add_variables(plan, project, tasks, assets):
    from .ai_build_stages import _step, _ref
    from .ai_build_assets import _check_rule_fields
    main = tasks['Main']
    changes = {}
    declared = {}
    for scope, name, dtype, source in plan['variables']:
        if scope == 'process':
            scope = 'task'
        if scope == 'shared':
            scope = 'job'
        if not scope:
            scope = 'job' if any(row[2] and row[1] == name for row in plan['reads']) else 'task'
        if (scope, name) in declared:
            raise ValueError(f'Duplicate {scope} variable {name}.')
        field = re.sub(r'^(?:input\.request\.|request\.|input\.)', '', source)
        if source.lower() in ('transactionid','transaction id','correlation id','correlationid'):
            expression, inferred = '${input.transactionId}', 'string'
        elif source.lower() in ('true','false') or re.fullmatch(r'-?\d+(?:\.\d+)?', source) or source.startswith('"'):
            value = json.loads(source.lower() if not source.startswith('"') else source)
            expression, inferred = json.dumps(value), {bool:'boolean', str:'string',int:'integer',float:'number'}[type(value)]
        elif re.fullmatch(PATH, field):
            expression = '${input.request.'+field+'}'
            shape = assets['source'][0] if assets and assets.get('source') else {}
            _check_rule_fields(expression, shape, f'Variable {name}')
            for part in field.split('.'):
                if shape.get('type') == 'array':
                    raise ValueError('Assign the whole collection or select a scalar outside the repeat.')
                shape = (shape.get('properties') or {}).get(part, {})
            inferred = shape.get('type','any')
        else:
            raise ValueError(f'Use a request path, number, Boolean or quoted string to initialize {name}.')
        defaults = dict(string='', integer=0, number=0, boolean=False, object={}, array=[], any=None)
        dtype = dtype or (inferred if isinstance(inferred, str) and inferred in defaults else 'any')
        declaration = dict(name=name, value=defaults[dtype], data_type=dtype)
        if scope == 'task':
            main.setdefault('task_variables', []).append(declaration)
            cfg = dict(variable=name)
        else:
            identifier = scope + ':' + name
            project.setdefault('shared_variables', []).append(dict(declaration, scope=scope, id=identifier))
            cfg = dict(name=name, scope=scope, sharedVariableId=identifier)
            if scope == 'application':
                plan['issues'].append(f'Confirm that {name} may be overwritten across jobs in this environment.')
        declared[scope, name] = cfg
        cfg = dict(cfg, operation='assign' if scope == 'task' else 'set_shared_variable', inputMappings={'value':expression})
        changes.setdefault('Main', []).append(_step(f'Set-{scope}-{name}', 'basic', cfg))
        plan['fixes'].append(f'Declared {scope} variable {name} ({dtype}) and initialized it in Main.')
    reads = list(plan['reads'])
    for scope, name, _ in plan['headers'].values():
        if scope and not any(s.lower() == scope.lower() and n == name and (t or '').lower() == 'publication'
                             for s,n,t,_ in reads):
            reads.append((scope,name,'Publication',False))
            plan['fixes'].append(f'Inserted a read of {name} before the outbound HTTP request.')
    read_ids = {}
    for kind, name, stage, log in reads:
        kind = kind.lower()
        matches = [(s,n) for s,n in declared if (not name or n == name) and
                   (kind == s or kind == 'process' and s == 'task' or kind == 'shared' and s != 'task')]
        if len(matches) != 1:
            raise ValueError('Choose a declared variable and scope for Get Variable.')
        scope, name = matches[0]
        owner = next((t for t in tasks if t.lower() == (stage or 'Main').lower()), None)
        if not owner or owner == 'Router' or scope == 'task' and owner != 'Main':
            raise ValueError(f'{name} cannot be read in {stage}. Use a job variable for downstream tasks.')
        config = dict(declared[scope,name], operation='get_process_variable' if scope == 'task' else 'get_shared_variable')
        steps = changes.setdefault(owner, [])
        identifier = f'Get-{scope}-{name}-{len(steps)}'
        read_ids[owner,scope,name] = identifier
        steps.append(_step(identifier, 'basic', config))
        if log:
            steps.append(_step('Log-'+identifier, 'log', dict(operation='write', inputMappings={'message':_ref(identifier,'value')})))
    if plan['headers']:
        senders = [a for a in tasks['Publication']['activities'] if a['type'] in ('http','rest')]
        if len(senders) != 1:
            raise ValueError('Name one publication HTTP endpoint for dynamic headers.')
        config = senders[0]['config']
        for header, (scope,name,path) in plan['headers'].items():
            if header in {key.lower() for key in config.get('headers', {})}:
                raise ValueError(f'Header {header} conflicts with a configured header.')
            expression = (_ref(read_ids['Publication',scope.lower(),name], 'value') if scope
                          else '${input.request.' + path + '}')
            config.setdefault('inputMappings', {})['headers.' + header] = expression
    for owner, nodes in changes.items():
        task = tasks[owner]
        start = task['activities'][0]
        # A read must not replace the stage's previous-output binding.
        if owner != 'Main':
            from .ai_build_stages import _replace
            successor = next(e['target'] for e in task['transitions'] if e['source'] == start['id'] and e['type']=='success')
            step = next(a for a in task['activities'] if a['id'] == successor)
            step['config'] = _replace(step['config'], 'last', _ref(start['id'])[2:-1])
        splice(task, start, nodes)


def named_step(plan, name):
    matches = [n for n in plan['steps'] if n.casefold()==name.casefold()]
    if not matches:
        def normalized(n):
            return re.sub('[-_]','',n.casefold())
        matches = [n for n in plan['steps'] if normalized(n)==normalized(name)]
    if len(matches)!=1:
        raise ValueError('Unknown lookup step: '+name)
    if name!=matches[0]:
        correction = f'Resolved {name} to {matches[0]}.'
        if correction not in plan['fixes']:
            plan['fixes'].append(correction)
    return matches[0]


def checked_fallback(plan, name, code, literal):
    """Check required lookup paths without changing the supplied business values."""
    from copy import deepcopy
    value = deepcopy(literal)
    for source,path,target,field in plan.get('links',[]):
        if source.lower() == 'request' or named_step(plan,source)!=name:
            continue
        node = value
        for key in path.split('.') if path else ():
            if isinstance(node,list) and key.isdecimal() and len(key)<8 and int(key)<len(node):
                node = node[int(key)]
            elif isinstance(node,dict):
                if key not in node:
                    candidates = [k for k in node if k.casefold()==key.casefold()]
                    if len(candidates)!=1:
                        raise ValueError(f'{name} HTTP {code} fallback needs the downstream field {path}.')
                    node[key] = node[candidates[0]]
                    plan['fixes'].append(f'Added {key} from {candidates[0]} in the {name} HTTP {code} fallback.')
                node = node[key]
            else:
                raise ValueError(f'{name} HTTP {code} fallback needs the downstream field {path}.')
        if node is None or (isinstance(node,(dict,list)) and field != 'body'):
            raise ValueError(f'Provide a scalar {path} for the {name} HTTP {code} fallback.')
    return value


def schedule_reads(plan, calls):
    """Schedule ready reads in layers, retaining all write barriers."""
    if not plan.get('autoParallel'):
        return [([named_step(plan,n) for n in names],limit) for names,limit in plan.get('blocks',[])]
    nodes = {a['name'][5:]:a for a in calls}
    dependencies = {name:set() for name in nodes}
    for source, _, target, _ in plan.get('links',[]):
        target = named_step(plan,target)
        if target in nodes and source.lower() != 'request':
            dependencies[target].add(named_step(plan,source))
    ordered, blocks, pending = [], [], []
    def flush():
        while pending:
            ready = [n for n in pending if dependencies[n].issubset(ordered)]
            if not ready:
                raise ValueError('Circular dependencies, unavailable result or a lookup would cross a write: '+', '.join(pending))
            if len(ready)>1:
                blocks.append((ready,min(plan['autoParallel'],len(ready))))
            ordered.extend(ready)
            pending[:] = [n for n in pending if n not in ready]
    for name in nodes:
        if (plan['steps'][name] or ('',))[0] in ('GET','HEAD','SELECT'):
            pending.append(name)
        else:
            flush()
            ordered.append(name)
    flush()
    if ordered != list(nodes):
        plan['fixes'].append('Reordered dependent reads: '+' → '.join(ordered))
    calls[:] = [nodes[n] for n in ordered]
    return blocks


def parallel_reads(plan, tasks, project, enrichment, calls, names, limit, suffix):
    """Keep group outputs in route declaration order, then expose named fields."""
    from .ai_build_stages import _step
    by_name = {item['name'][5:]:item for item in calls}
    if any(name not in by_name or not plan['steps'].get(name)
           or plan['steps'][name][0] not in ('GET','HEAD','SELECT') for name in names):
        raise ValueError('Parallel branches must name independent GET, HEAD or SELECT subtasks outside conditional paths.')
    indices = sorted(calls.index(by_name[name]) for name in names)
    if indices[-1]-indices[0]+1 != len(indices):
        raise ValueError('List the parallel reads together so other steps remain in their requested order.')
    name = 'Parallel-Lookups'+suffix
    if name.casefold() in {n.casefold() for n in tasks}:
        raise ValueError('Choose a subtask name other than Parallel-Lookups.')
    routes = [by_name[n] for n in names]
    start = _step('Start','start')
    end = _step('End','end',dict(inputMappings={'result.'+n:'${last.'+str(i)+'}' for i,n in enumerate(names)}))
    end['position']['x'] = 620
    edges = []
    for i, route in enumerate(routes):
        route['position'].update(x=345,y=120+135*i)
        edges.extend([dict(id='run-'+str(i),source='Start',target=route['id'],type='success'),
                      dict(id='join-'+str(i),source=route['id'],target='End',type='success')])
    group = dict(id='Gather',name='Gather',type='scatter_gather',
                 member_activity_ids=[a['id'] for a in routes], position=dict(x=235,y=40),
                 size=dict(width=260,height=180+135*(len(routes)-1)),
                 config=dict(maxConcurrency=limit,routeTimeoutSeconds=60))
    task = dict(id='ai-parallel-lookups'+suffix,name=name,kind='subtask',package_path=enrichment.get('package_path','Default'),
                activities=[start,*routes,end],transitions=edges,groups=[group])
    project['tasks'].append(task)
    tasks[name]=task
    calls[indices[0]:indices[-1]+1] = [_step('Call-'+name,'call_task',
        dict(taskId=task['id'],inputMappings={'payload':'${input}'}))]
    plan['fixes'].append(f'Gather {", ".join(names)} with concurrency {limit}. A failed route stops publication.')
    plan['waves'][name] = names
    return name


def connect_lookups(plan, tasks, calls, alternatives, outputs):
    """Bind generated parameters and schedule reads without crossing writes."""
    if not plan.get('links'):
        return
    from .ai_build_stages import _ref
    parallel = {n:wave for wave,names in plan['waves'].items() for n in names}
    def unit(name):
        return parallel.get(name,name)
    nodes = {a['name'][5:]:a for a in calls}
    deps = {n:set() for n in nodes}
    used = set()
    for source, path, target, field in plan['links']:
        incoming = source.lower() == 'request'
        target = named_step(plan,target)
        if not incoming:
            source = named_step(plan,source)
            if source not in outputs or not plan['steps'][source]:
                raise ValueError('Choose an unconditional result for '+source)
        if not incoming and unit(source)==unit(target):
            raise ValueError('Dependent steps cannot run in the same parallel block or reference themselves.')
        activity = next((a for a in tasks[target]['activities'] if a['type'] in ('jdbc','http')),None)
        if not activity:
            raise ValueError('Define a SQL or HTTPS step for '+target)
        bindings = activity['config']['inputMappings']
        key = ('parameters.' if activity['type']=='jdbc' else 'pathParameters.')+field
        if activity['type'] == 'http' and field == 'body' and 'body' in bindings:
            key = 'body'
            activity['config']['requireMappedBody'] = True
        if key not in bindings or (target,key) in used:
            raise ValueError(f'Expected one declared URI or SQL parameter for {target}.{field}.')
        used.add((target,key))
        if incoming:
            bindings[key] = '${input.request' + ('.' + path if path else '') + '}'
            continue
        if target not in alternatives:
            deps[unit(target)].add(unit(source))
        call = alternatives[target] if target in alternatives else nodes[unit(target)]
        args = call['config']['inputMappings']
        args.pop('payload',None)
        slot = 'lookup'+str(len(used))
        plan.setdefault('slots', {})[slot] = (source, path, target, field)
        args[slot] = _ref('Call-'+unit(source), '.'.join(filter(None, [source if source in parallel else '', path])))
        bindings[key] = '${input.'+slot+'}'
        origin = source + ('.' + path if path else '')
        plan['fixes'].append(f'Bound {origin} to {target}.{field}.')
        plan.setdefault('dependencies',{}).setdefault(source,set()).add(target)
    # A write (or an incomplete step) is an ordering barrier.
    names = list(nodes)
    for i,name in enumerate(names):
        if name in plan['waves'] or (plan['steps'][name] or ('',))[0] in ('GET','HEAD','SELECT'):
            continue
        deps[name].update(names[:i])
        for later in names[i+1:]:
            deps[later].add(name)
    ordered = []
    while deps:
        ready = next((n for n,required in deps.items() if not required),None)
        if not ready:
            raise ValueError('Circular lookup dependency or a dependency would move a write: '+', '.join(deps))
        ordered.append(ready)
        del deps[ready]
        for required in deps.values():
            required.discard(ready)
    if ordered!=names:
        calls[:] = [nodes[n] for n in ordered]
        plan['fixes'].append('Reordered dependent reads: '+' → '.join(ordered))


def apply(plan, proposal, assets):
    from .ai_build_stages import _step, _ref
    # A provider may retry finalization. Keep inferred URI links local to this attempt.
    plan['dependencies'] = {}
    plan['waves'] = {}
    plan['recoveries'] = {}
    plan['slots'] = {}
    plan['contractChecks'] = []
    plan = {**plan,'links':list(plan.get('links',[]))}
    project = proposal['project']
    tasks = {t['name']:t for t in project['tasks']}
    if 'Main' not in tasks or 'Enrichment' not in tasks:
        raise ValueError('Use one Router entry for automatic variable and subtask planning.')
    resources = project['resources']
    def resource(name, kind):
        item = dict(id='ai-step-'+name, name=name+'-Connection', type=kind, config={})
        resources.append(item)
        return item

    http_steps = [name for name, action in plan['steps'].items() if action and action[0] not in DATABASE]
    if plan.get('recover') and not any(action and action[0] in ('GET','HEAD')
                                      for action in [*plan['steps'].values(),plan.get('endpoint')]):
        plan['issues'].append('Automatic read recovery requires an HTTP GET or HEAD. No write retry was added.')
    auth_target = plan.get('authTarget', 'Publication' if plan.get('endpoint') or not http_steps else http_steps[0])
    if plan.get('authTarget') and auth_target not in ['Publication', *http_steps]:
        raise ValueError('Specify an existing HTTPS subtask for OAuth2.')
    if plan['security'] and not plan.get('endpoint') and len(http_steps) > 1 and not plan.get('authTarget'):
        raise ValueError('Specify one OAuth2 subtask using “for TaskName” so credentials stay on the intended connection.')
    if plan.get('endpoint') or plan['security'] and auth_target == 'Publication':
        calls = [a for a in tasks['Publication']['activities'] if a['type'] in ('http','rest')]
        if len(calls) != 1:
            raise ValueError('Specify one publication HTTP request.')
        step = calls[0]
        conn = next(r for r in resources if r['id'] == step['config']['resourceId'])
        configure_http(plan, conn, step, *plan.get('endpoint', ('POST','')), 'publication', auth_target == 'Publication')
    calls = []
    enrichment = tasks['Enrichment']
    for name, action in plan['steps'].items():
        if name.casefold() in {n.casefold() for n in tasks}:
            raise ValueError('Conflicting subtask name: '+name)
        start = _step('Start','start')
        result = '${input.request}'
        body = []
        if not action:
            plan['issues'].append(f'{name} has no implementation. Supply a method and URL or SELECT query.')
            body.append(_step('Define-'+name, 'throw', dict(operation='throw', message='Configure '+name+' before running.')))
        elif action[0] in DATABASE:
            conn = resource(name,'jdbc')
            bindings = {'parameters.'+field:'${input.request.'+field+'}' for field in re.findall(r'(?<!:):(\w+)', action[1])}
            body.append(_step('Query-'+name, 'jdbc',dict(operation=DATABASE[action[0]], sql=action[1],
                                resourceId=conn['id'],inputMappings=bindings)))
            result = '${last}'
        else:
            conn = resource(name,'http')
            step = _step('Request-'+name, 'http',dict(operation='request',resourceId=conn['id']))
            configure_http(plan,conn,step,*action,name,auth_target == name)
            body.append(step)
            result = '${last}'
        end = _step('End','end',dict(inputMappings={'result':result}))
        child = dict(id='ai-step-'+name, name=name, kind='subtask', package_path=enrichment.get('package_path','Default'),
                     activities=[start,end], transitions=[dict(id='start',source='Start',target='End',type='success')])
        if action:
            splice(child,start,body)
        else:
            child.update(activities=[start,*body], transitions=[dict(id='start',source='Start',target=body[0]['id'],type='success')])
            body[0]['position']['x'] = 275
        project['tasks'].append(child)
        tasks[name] = child
        calls.append(_step('Call-'+name,'call_task',dict(taskId=child['id'], inputMappings={'payload':'${input}'})))
    for reference, code, value in plan.get('handlers',[]):
        name = named_step(plan,reference)
        if (plan['steps'][name] or ('',))[0]!='GET':
            raise ValueError('HTTP fallback requires a named GET lookup.')
        if (name,code) in plan['recoveries']:
            raise ValueError('Duplicate fallback for '+name+' HTTP '+code)
        value = checked_fallback(plan,name,code,value)
        plan['recoveries'][name,code] = value
        task = tasks[name]
        y = 120 + 150 * sum(n==name for n,c in plan['recoveries'])
        catch = _step('Catch-'+code,'catch',dict(operation='catch',catchAll=False,errorCode=code))
        log = _step('Log-'+code,'log',dict(level='WARN',message=f'{name} returned HTTP {code}. Using the configured fallback.'))
        end = _step('Fallback-'+code,'end',dict(inputMappings={'result':'__mina_constant__:'+json.dumps(value)}))
        for i,node in enumerate((catch,log,end)):
            node['position'].update(x=80+i*195,y=y)
            task['activities'].append(node)
        for a,b in ((catch,log),(log,end)):
            task['transitions'].append(dict(id='handle-'+a['id'],source=a['id'],target=b['id'],type='success'))
        plan['fixes'].append(f'{name} recovers HTTP {code} after retries. Other errors propagate.')
    if calls:
        if len(enrichment['activities']) != 2:
            raise ValueError('Name each enrichment step explicitly when combining multiple lookups.')
        branch = plan.get('branch')
        if branch:
            from .ai_build_assets import _check_rule_fields
            condition, yes, no = branch
            if assets and assets.get('source'):
                _check_rule_fields(condition, assets['source'][0], 'Subtask decision')
            alternatives = {a['name'][5:]: a for a in calls if a['name'][5:] in (yes,no)}
            calls = [a for a in calls if a['name'][5:] not in alternatives]
            if '${input.enrichment.' in condition:
                for a in calls:
                    condition = condition.replace('${input.enrichment.' + a['name'][5:] + '.',
                                                  '${activities.' + a['id'] + '.output.')
                if '${input.enrichment.' in condition:
                    raise ValueError('Use an earlier named lookup in the subtask decision.')
        outputs = {a['name'][5:]:_ref(a['id']) for a in calls}
        for number,(names,limit) in enumerate(schedule_reads(plan,calls),1):
            wave = parallel_reads(plan,tasks,project,enrichment,calls,names,limit,'' if number==1 else '-'+str(number))
            for name in names:
                outputs[name] = _ref('Call-'+wave, name)
                if branch:
                    condition = condition.replace('${activities.Call-'+name+'.output.',
                                                  '${activities.Call-'+wave+'.output.'+name+'.')
        connect_lookups(plan,tasks,calls,alternatives if branch else {},outputs)
        splice(enrichment, enrichment['activities'][0], calls)
        output = enrichment['activities'][-1]['config']['inputMappings']
        output.update(value='${input.request}',data=outputs)
        if branch:
            anchor, finish = enrichment['activities'][-2:]
            enrichment['transitions'].pop()
            for i, name in enumerate((yes,no)):
                node = alternatives[name]
                node['position'] = {'x': anchor['position']['x'] + 195, 'y': 80 + 180*i}
                enrichment['activities'].insert(-1, node)
                enrichment['transitions'].extend([
                    dict(id='choose-'+name,source=anchor['id'],target=node['id'],
                         type='success_condition' if i == 0 else 'success_no_match',condition=condition if i == 0 else ''),
                    dict(id='finish-'+name,source=node['id'],target=finish['id'],type='success')])
            finish['position']['x'] += 195
            output['data']['selectedResult'] = '${last}'
        for a in tasks['Main']['activities']:
            if a['name'] in ('Transformation','Publication'):
                inputs = a['config']['inputMappings']
                inputs.pop('payload', None)
                inputs.update(request='${input.request}',original='${input.original}',transactionId='${input.transactionId}',
                              enrichment='${activities.Enrichment.output.data}')
        plan['fixes'].append('Connected named subtasks in Enrichment and exposed their results to downstream mappings.')
    add_variables(plan, project, tasks, assets)
    if calls:
        from .ai_task_contracts import wire_steps
        wire_steps(plan, tasks, named_step)
    # Resolve a sole declared target for legacy Get/Assign suggestions. Do
    # not guess between multiple resources or override dynamic selections.
    for task in tasks.values():
        for item in task['activities']:
            cfg = item['config']
            if item['type'] != 'basic':
                continue
            inputs = cfg.get('inputMappings', {})
            if cfg.get('operation') in ('get_process_variable','assign') and not (cfg.get('variable') or inputs.get('variable')):
                choices = task.get('task_variables', [])
                if len(choices) == 1:
                    cfg['variable'] = choices[0]['name']
                    plan['fixes'].append(f"Bound {item['name']} to the only declared task variable.")
            if cfg.get('operation') in ('get_shared_variable','set_shared_variable') and not (
                    cfg.get('sharedVariableId') or cfg.get('name') or inputs.get('name')):
                choices = project.get('shared_variables', [])
                if len(choices) == 1:
                    cfg.update(sharedVariableId=choices[0]['id'],name=choices[0]['name'],scope=choices[0]['scope'])
                    plan['fixes'].append(f"Bound {item['name']} to the only declared shared variable.")
                else:
                    plan['issues'].append(f"Select a shared variable for {item['name']}.")
    if plan['settings']:
        settings = project.setdefault('properties',Project(id='draft',name='Draft').model_dump()['properties'])
        for rows in settings.values():
            rows.extend(plan['settings'].values())
    proposal.setdefault('planningDecisions',[]).extend(plan['fixes'])


def parallel_tests(project, plan, wave, names):
    tasks = {t['name']: t for t in project['tasks']}
    mocks = []
    for name in names:
        activity = next(a for a in tasks[name]['activities'] if a['type'] in ('http','jdbc'))
        mocks.append(dict(task=tasks[name]['id'],activity=activity['id'],output={'branch':name}))
    healthy = dict(name='Gather all named results', task=tasks[wave]['id'],
                   input={'request':{}}, mocks=mocks,
                   assertions=[{'path':'/'+n+'/branch','equals':n} for n in names])
    cases = [healthy]
    for index, name in enumerate(names):
        mock = mocks[index]
        target = dict(task=mock['task'],activity=mock['activity'])
        if plan.get('recover') and plan['steps'][name][0] in ('GET','HEAD'):
            retry = dict(**target,sequence=[{'fault':dict(type='HTTPFault',code='503',message='Busy')},
                                           {'output':mock['output']}])
            cases.append({**healthy, 'name':'Recover '+name, 'simulateRetryDelays':True,
                          'mocks':[*mocks[:index], retry, *mocks[index+1:]],
                          'verify':[dict(**target,times=2)]})
            break
    project.setdefault('test_suites', {})['AI Parallel checks'+wave[len('Parallel-Lookups'):]] = {'cases':cases}


def dependency_tests(project, plan):
    """A failed prerequisite must stop downstream calls before any side effects."""
    tasks = {t['name']:t for t in project['tasks']}
    mocks = {}
    for name in plan['steps']:
        step = next((a for a in tasks[name]['activities'] if a['type'] in ('http','jdbc')),None)
        if step:
            mocks[name] = dict(task=tasks[name]['id'],activity=step['id'],output={'ok':True})
    cases = []
    for source, dependents in plan['dependencies'].items():
        failed = {**mocks[source]}
        failed.pop('output')
        failed['fault'] = dict(type='LookupFault',code='INVALID_LOOKUP',message='Lookup rejected')
        cases.append(dict(name='Stop after '+source+' fails',task=tasks['Enrichment']['id'],
                          input={'request':{}},expectedStatus='failed',simulateRetryDelays=True,
                          mocks=[failed if n==source else m for n,m in mocks.items()],
                          assertions=[dict(task=failed['task'],activity=failed['activity'],
                                           on='fault',path='/code',equals='INVALID_LOOKUP')],
                          verify=[dict(task=tasks[n]['id'],activity=mocks[n]['activity'],times=0)
                                  for n in sorted(dependents)]))
    project.setdefault('test_suites',{})['AI Lookup dependencies'] = {'cases':cases}


def branch_tests(project, plan):
    from .ai_rule_inference import generate_policy_samples
    from .ai_build_tests import mock_response
    if plan and plan.get('recoveries'):
        tasks = {t['name']:t for t in project['tasks']}
        cases = []
        for (name,code),value in plan['recoveries'].items():
            task = tasks[name]['id']
            target = dict(task=task,activity='Request-'+name)
            for status in (code,'403'):
                fault = dict(code=status,type='HTTP_CLIENT_ERROR' if status.startswith('4') else 'HTTP_SERVER_ERROR',
                             message='Simulated HTTP status '+status)
                case = dict(name=f'{name} HTTP {code} handler · test {status}',task=task,input={'request':{}},
                            simulateRetryDelays=True,mocks=[dict(**target,fault=fault)],
                            verify=[dict(task=task,activity='Fallback-'+code,times=int(status==code))])
                if status==code:
                    case['expected'] = value
                else:
                    case['expectedStatus'] = 'failed'
                cases.append(case)
        project.setdefault('test_suites',{})['AI Lookup recovery'] = {'cases':cases}
    for wave,names in (plan or {}).get('waves',{}).items():
        parallel_tests(project,plan,wave,names)
    if plan and plan.get('dependencies'):
        dependency_tests(project,plan)
        from .ai_task_contracts import contract_tests
        contract_tests(project, plan)
    if not plan or not plan.get('branch'):
        return
    condition, yes, no = plan['branch']
    tasks = {t['name']:t for t in project['tasks']}
    stage = tasks['Enrichment']
    # The policy fixture generator handles scalar paths. Use a temporary
    # scalar alias for a first-row JDBC lookup and restore the real row shape
    # in its mock before executing either path.
    row_paths = {}
    for name, action in plan['steps'].items():
        if action and action[0] == 'SELECT':
            prefix = '${input.enrichment.' + name + '.rows.0.'
            if prefix in condition:
                row_paths[name] = 'row_' + name
                condition = condition.replace(prefix, '${input.enrichment.' + row_paths[name] + '.')
    cases = []
    for expected, reject in ((yes, f'not ({condition})'), (no, condition)):
        samples, _ = generate_policy_samples({'Filters':[(reject, 'Decision fixture')]})
        accepted = next((s for s in samples if s.expected_outcome == 'accepted'), None)
        if not accepted:
            plan['issues'].append(f'Supply an input to verify the {expected} branch.')
            continue
        fixture = json.loads(accepted.content)
        mocks = []
        for name in plan['steps']:
            task = tasks[name]
            for step in task['activities']:
                if step['type'] in ('jdbc','http'):
                    enrichment = fixture.get('enrichment') or {}
                    value = enrichment.get(name)
                    if name in row_paths and row_paths[name] in enrichment:
                        value = {'rows':[enrichment[row_paths[name]]], 'rowCount':1}
                    mocks.append(dict(task=task['id'],activity=step['id'],
                                      output=mock_response(step, fixture['request'], value)))
        cases.append(dict(name='Route to '+expected, task=stage['id'], input=fixture, mocks=mocks,
                          verify=[dict(task=stage['id'],activity='Call-'+name,times=int(name==expected))
                                  for name in (yes,no)]))
    if cases:
        project.setdefault('test_suites', {})['AI Subtask decisions'] = {'cases':cases}

async def verify(proposal, plan):
    """Only run generated isolated tests. Never contact a user's connections."""
    project = Project.model_validate({**proposal['project'], 'id':'ai-preview'})
    issues = list(plan['issues']) if plan else []
    corrections = list(plan['fixes']) if plan else []
    review = proposal['activityReview']
    for item in review['setup']:
        issues.append(f"{item['task']} / {item['activity']} needs " + ', '.join(item['fields']))
    for test in [*proposal.get('sampleResults', []), *proposal.get('generatedRuleTests', []),
                 proposal.get('automaticSampleResult'), proposal.get('sampleVerification')]:
        if test and test.get('status') == 'failed':
            issues.append(f"Sample failed: {test.get('name', 'mapping')}")
    for item in proposal.get('ruleCoverageGaps', []):
        issues.append(str(item.get('message', 'Incomplete rule coverage')))
    props = {v.key:v.value for v in project.properties.get('local',[]) if v.data_type != 'password'}
    total = sum(len(s['cases']) for s in project.test_suites.values())
    passed = attempted = 0
    try:
        async with asyncio.timeout(6):
            for name, suite in project.test_suites.items():
                for case in validate_suite(project, suite):
                    if attempted >= 40:
                        break
                    attempted += 1
                    result = await run_case(project, case, 'local', props, 'Run', 2, mock_only=True)
                    if check_case(case,result)['errors']:
                        issues.append(f"Check {name} / {case['name']} in MYPYUnit.")
                    else:
                        passed += 1
    except (ValueError, KeyError, TypeError, RuntimeError, TimeoutError):
        issues.append('Isolated verification stopped early. Inspect generated tests in MYPYUnit.')
    if not total or passed + sum(s.startswith('Check ') for s in issues) < total:
        issues.append('Review unverified cases in MYPYUnit before running.')
    proposal['verification'] = dict(status='partial' if issues else 'isolated checks passed',
                                    total=total, passed=passed, attempted=attempted,
                                    issues=list(dict.fromkeys(issues)), adjustments=corrections)

