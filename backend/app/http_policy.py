"""HTTP resilience, JWT rotation and optional distributed request policies."""
from __future__ import annotations
import hashlib, heapq, ipaddress, json, math, random, re, secrets, threading, time, urllib.parse
from collections import OrderedDict
from dataclasses import dataclass
from .retry_policy import ActivityCircuits, CircuitCapacityError, CircuitOpenError
from contextvars import ContextVar
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.request import parse_http_list

_LOCK=threading.RLock();_RATES={};_JWKS={};_REDIS={}
_RATE_EXPIRY=[]  # heap of (deadline, _RATES key)
# Per-JWKS-URL fetch locks, so a slow key endpoint never blocks the global lock.
_JWKS_FETCH={}
_HTTP_CIRCUITS = ActivityCircuits()
trace_context = ContextVar('mina_http_trace', default=None)
_HTTP_CACHE = OrderedDict()
_HTTP_CACHE_GENERATION = {}


def _cache_directives(value):
    directives = {}
    for item in parse_http_list(value):
        key, _, argument = item.partition('=')
        key = key.strip().lower()
        if key:
            directives[key] = None if key in directives else argument.strip().strip('"')
    return directives


def cache_only_request(headers):
    value = headers.get('cache-control', '')
    return 'only-if-cached' in _cache_directives(','.join(value) if isinstance(value, list) else value)


def _cache_seconds(value):
    return int(value) if isinstance(value, str) and re.fullmatch(r'[0-9]{1,10}', value) else None


def shared_cache_request(cfg, request, network):
    """Cache only explicitly public, unconditional GETs. No stale serving."""
    from .http_transport import boolean
    if not boolean(cfg.get('sharedHttpCache')) or boolean(cfg.get('enableCookies')):
        return None
    if (str(cfg.get('authentication') or 'none').lower() != 'none' or boolean(cfg.get('followRedirects'))
            or any(cfg.get(key) for key in ('identityStoreFile', 'certificateFile', 'clientCertificateFile'))):
        return None
    prohibited = ('authorization', 'cookie', 'range', 'if-match', 'if-none-match',
                  'if-modified-since', 'if-unmodified-since', 'if-range', 'transfer-encoding')
    directives = _cache_directives(request.headers.get('cache-control', ''))
    if (request.method != 'GET' or cfg.get('responseFile') or request.headers.get('content-length', '0') != '0'
            or any(name in request.headers for name in prohibited)
            or {'no-store', 'no-cache'} & directives.keys() or request.headers.get('pragma')):
        return None
    scope = _http_cache_scope(cfg, request)
    with _LOCK:
        generation = _HTTP_CACHE_GENERATION.get(scope, '')
    # A new trace id on every call would make each request a different one.
    headers = [(key, value) for key, value in request.headers.multi_items()
               if key not in ('cache-control', 'traceparent', 'tracestate')]
    headers.sort(key=lambda pair: pair[0])
    fingerprint = json.dumps([scope, str(generation), str(request.url), network, headers])
    return hashlib.sha256(fingerprint.encode()).hexdigest()


def _http_cache_scope(cfg, request):
    return hashlib.sha256(json.dumps([cfg.get('_httpScope'), request.url.scheme, request.url.host,
                                      request.url.port], default=str).encode()).hexdigest()


def invalidate_shared_cache(cfg, request):
    from .http_transport import boolean
    if not boolean(cfg.get('sharedHttpCache')):
        return
    scope = _http_cache_scope(cfg, request)
    generation = secrets.token_hex(16)
    with _LOCK:
        if len(_HTTP_CACHE_GENERATION) >= 256 and scope not in _HTTP_CACHE_GENERATION:
            _HTTP_CACHE.clear()
            _HTTP_CACHE_GENERATION.clear()
        _HTTP_CACHE_GENERATION[scope] = generation


def cached_http_response(cache, request):
    import httpx
    if cache is None:
        return None
    with _LOCK:
        record = _HTTP_CACHE.get(cache)
    now = time.monotonic()
    if not record or now >= record['expires']:
        return None
    age = now - record['created']
    directives = _cache_directives(request.headers.get('cache-control', ''))
    if 'max-age' in directives:
        max_age = _cache_seconds(directives['max-age'])
        if max_age is None or max_age == 0 or age > max_age:
            return None
    if 'min-fresh' in directives:
        min_fresh = _cache_seconds(directives['min-fresh'])
        if min_fresh is None or record['expires'] - now < min_fresh:
            return None
    headers = [(name, value) for name, value in record['headers'] if name != 'age']
    headers.append(('age', str(max(0, int(age)))))
    return httpx.Response(200, headers=headers, content=record['content'],
                          request=request, extensions=record['extensions'].copy())


def store_http_response(cache, response, content):
    if cache is None or response.status_code != 200 or len(content) > 1024**2:
        return
    directives = _cache_directives(response.headers.get('cache-control', ''))
    vary = {name.strip().lower() for name in response.headers.get('vary', '').split(',')}
    if (('public' not in directives and 's-maxage' not in directives)
            or {'private', 'no-cache', 'no-store'} & directives.keys()
            or {'*', 'cache-control', 'traceparent', 'tracestate'} & vary or 'set-cookie' in response.headers
            or response.headers.get('content-encoding', 'identity').lower() != 'identity'):
        return
    freshness = _cache_seconds(directives.get('s-maxage', directives.get('max-age')))
    age = _cache_seconds(response.headers.get('age', '0'))
    if freshness is None or age is None:
        return
    try:
        if response.headers.get('date'):
            age = max(age, time.time() - parsedate_to_datetime(response.headers['date']).timestamp())
    except (ValueError, TypeError, OverflowError):
        return
    lifetime = min(3600, freshness) - age
    if lifetime <= 0:
        return
    now = time.monotonic()
    extensions = {key: response.extensions[key] for key in ('http_version', 'reason_phrase') if key in response.extensions}
    record = {'created':now - age, 'expires':now + lifetime, 'content':content,
              'extensions':extensions, 'headers':[(name, value) for name, value in response.headers.multi_items()
                  if name not in ('content-encoding', 'transfer-encoding', 'content-length')]}
    with _LOCK:
        _HTTP_CACHE[cache] = record
        _HTTP_CACHE.move_to_end(cache)
        if len(_HTTP_CACHE) > 128:
            _HTTP_CACHE.popitem(last=False)


def trace_headers(headers):
    parent = headers.get('traceparent')
    valid = isinstance(parent, str) and re.fullmatch(r'00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}', parent)
    if valid and int(parent[3:35], 16) and int(parent[36:52], 16):
        return (parent[3:35], parent[53:], headers.get('tracestate'))
    return (secrets.token_hex(16), '00', None)


def outbound_trace(headers):
    trace_id, flags, state = trace_context.get() or trace_headers({})
    headers['traceparent'] = f'00-{trace_id}-{secrets.token_hex(8)}-{flags}'
    if isinstance(state, str) and len(state) <= 512 and state.isascii():
        headers.setdefault('tracestate', state)


def proxy_networks(cfg):
    return tuple(ipaddress.ip_network(item) for item in str(cfg.get('trustedProxyCidrs') or '').replace(',', ' ').split())


def client_address(cfg, peer, headers):
    networks = cfg.get('_trustedProxyNetworks') or ()
    forwarded = headers.get('x-forwarded-for')
    if not networks or not forwarded or not peer:
        return peer
    try:
        address = ipaddress.ip_address(peer)
        if not any(address in network for network in networks):
            return peer
        if isinstance(forwarded, list):
            forwarded = ','.join(forwarded)
        chain = [ipaddress.ip_address(item.strip()) for item in forwarded.split(',')]
    except ValueError:
        raise fault('Invalid forwarded client address', 'HTTP_BAD_REQUEST', 400) from None
    for address in reversed(chain):
        if not any(address in network for network in networks):
            break
    return str(address)


def _entity_tags(condition):
    value = ','.join(map(str, condition)) if isinstance(condition, list) else str(condition)
    if value.strip() == '*':
        return ['*']
    pattern = r'(?:W/)?"[\x21\x23-\x7e\x80-\xff]*"'
    if not re.fullmatch(rf'\s*{pattern}(?:\s*,\s*{pattern})*\s*', value):
        return []
    return re.findall(pattern, value)


def _http_date(value):
    if not isinstance(value, str):
        return None
    try:
        date = parsedate_to_datetime(value)
        return date if date.tzinfo is not None else date.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def read_precondition_status(request_headers, response_headers):
    """Evaluate validators for an existing GET or HEAD representation in HTTP order."""
    headers = {str(name).lower(): value for name, value in response_headers.items()}
    tag = headers.get('etag')
    if_match = request_headers.get('if-match')
    if if_match is not None:
        candidates = _entity_tags(if_match)
        if '*' not in candidates and (not isinstance(tag, str) or tag.startswith('W/') or tag not in candidates):
            return 412
    else:
        limit = _http_date(request_headers.get('if-unmodified-since'))
        modified = _http_date(headers.get('last-modified')) if limit is not None else None
        if modified is not None and modified > limit:
            return 412
    none_match = request_headers.get('if-none-match')
    if none_match is not None:
        candidates = _entity_tags(none_match)
        if '*' in candidates or isinstance(tag, str) and tag.removeprefix('W/') in [value.removeprefix('W/') for value in candidates]:
            return 304
    else:
        limit = _http_date(request_headers.get('if-modified-since'))
        modified = _http_date(headers.get('last-modified')) if limit is not None else None
        if modified is not None and modified <= limit:
            return 304
    return 200


def write_precondition(cfg):
    from .http_transport import boolean, object_value
    headers = {str(name).lower(): value for name, value in object_value(cfg.get('headers'), 'Headers').items()}
    exists = boolean(cfg.get('representationExists'), True)
    tag = str(cfg.get('currentETag') or '')
    if_match = headers.get('if-match')
    none_match = headers.get('if-none-match')
    since = headers.get('if-unmodified-since')
    def result(status):
        return {'allowed': status == 200, 'statusCode': status}
    if all(value is None for value in (if_match, none_match, since)) and boolean(cfg.get('requireWritePrecondition')):
        return result(428)
    if if_match is not None:
        candidates = _entity_tags(if_match)
        if not exists or ('*' not in candidates and (not tag or tag.startswith('W/') or tag not in candidates)):
            return result(412)
    elif since is not None and exists:
        limit = _http_date(since)
        if limit is not None:
            modified = _http_date(cfg.get('currentLastModified'))
            if modified is None or modified > limit:
                return result(412)
    if none_match is not None and exists:
        candidates = _entity_tags(none_match)
        if not candidates or '*' in candidates or tag and tag.removeprefix('W/') in [value.removeprefix('W/') for value in candidates]:
            return result(412)
    return result(200)

def validate_listener_policy(cfg):
    from .http_transport import number, boolean
    if str(cfg.get('policyStore') or 'memory') not in ('memory','redis'):raise fault('Policy storage must be memory or redis')
    if str(cfg.get('requestBodyMode') or 'memory') not in ('memory','file'):raise fault('Request body storage must be memory or file')
    if str(cfg.get('httpErrorFormat') or 'json') not in ('json','problem'):
        raise fault('HTTP error format must be json or problem')
    try:
        cfg['_trustedProxyNetworks'] = proxy_networks(cfg)
    except ValueError:
        raise fault('Trusted proxy networks must be valid IP addresses or CIDRs') from None
    origins=str(cfg.get('corsAllowedOrigins') or '').replace(',',' ').split()
    if '*' in origins and boolean(cfg.get('corsAllowCredentials')):raise fault('Credentialed CORS requires explicit origins')
    for origin in origins:
        if origin=='*':continue
        parsed=urllib.parse.urlsplit(origin)
        if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.path or parsed.query or parsed.fragment or parsed.username:raise fault('CORS origins must be exact HTTP/HTTPS origins')
    for key,default,minimum,maximum in [('rateLimitRequests',0,0,10000000),('rateLimitWindowSeconds',60,1,86400),('corsMaxAgeSeconds',600,0,86400)]:number(cfg,key,default,minimum,maximum)
    if cfg.get('policyStore')=='redis' and not str(cfg.get('policyRedisUrl') or '').startswith(('redis://','rediss://')):raise fault('Redis policy storage requires a Redis connection URL')

def fault(message,kind='HTTP_CONFIGURATION',status=400,headers=None):
    from .http_transport import HTTPFault
    error=HTTPFault(message,kind,status);error.headers=headers or {};return error

def key_for(cfg, suffix=''):
    identity=[cfg.get('_httpScope'),cfg.get('resourceId'),cfg.get('baseUrl'),cfg.get('host'),cfg.get('port'),cfg.get('path'),suffix]
    return hashlib.sha256(json.dumps(identity,default=str).encode()).hexdigest()

def redis_client(cfg):
    url=str(cfg.get('policyRedisUrl') or '')
    if not url.startswith(('redis://','rediss://')):raise fault('A Redis policy URL is required')
    from .http_transport import number
    try:
        with _LOCK:
            from .retry_policy import reconnecting_redis
            return reconnecting_redis(url,number(cfg,'policyTimeoutSeconds',3,1,30),_REDIS,url)
    except Exception:raise fault('Distributed HTTP policy unavailable','HTTP_SECURITY',503) from None

def claim_nonce(cfg, nonce, ttl):
    identity='mina:http:nonce:'+hashlib.sha256((str(cfg.get('hmacSecret'))+nonce).encode()).hexdigest()
    try:return bool(redis_client(cfg).set(identity,'1',nx=True,ex=max(1,math.ceil(ttl))))
    except Exception:raise fault('Distributed replay protection unavailable','HTTP_SECURITY',503) from None

def _expire_rates(now):
    """Drop expired windows (caller holds _LOCK). Heap entries whose key was
    cleared or replaced are skipped; the heap is rebuilt if it drifts far
    from _RATES (for example after _RATES.clear())."""
    if len(_RATE_EXPIRY)>2*len(_RATES)+1024:
        _RATE_EXPIRY[:]=[(record[1],key) for key,record in _RATES.items()];heapq.heapify(_RATE_EXPIRY)
    while _RATE_EXPIRY and _RATE_EXPIRY[0][0]<=now:
        _,key=heapq.heappop(_RATE_EXPIRY);record=_RATES.get(key)
        if record is not None and record[1]<=now:del _RATES[key]

def rate_limit(cfg, remote):
    from .http_transport import number
    limit=int(number(cfg,'rateLimitRequests',0,0,10000000))
    if not limit:return
    window=number(cfg,'rateLimitWindowSeconds',60,1,86400)
    # Fixed windows have bounded state and work with atomic Redis INCR/EXPIRE.
    now=time.time();bucket=int(now//window);identity=key_for(cfg,str(remote))
    ttl=max(1,math.ceil((bucket+1)*window-now))
    if str(cfg.get('policyStore') or 'memory')=='redis':
        try:
            count=redis_client(cfg).eval("local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",1,f'mina:http:rate:{identity}:{bucket}',ttl+1)
        except Exception:raise fault('Distributed throttling unavailable','HTTP_SECURITY',503) from None
    else:
        with _LOCK:
            # Expire through a deadline heap: sweeping every client on every
            # request held _LOCK for milliseconds and serialised all listeners.
            _expire_rates(now)
            key=(identity,bucket)
            if key not in _RATES:
                if len(_RATES)>=100000:raise fault('Rate limiter capacity exceeded','HTTP_SECURITY',503)
                deadline=(bucket+1)*window;_RATES[key]=(0,deadline);heapq.heappush(_RATE_EXPIRY,(deadline,key))
            count,deadline=_RATES[key];count+=1;_RATES[key]=(count,deadline)
    if count>limit:raise fault('HTTP request rate limit exceeded','HTTP_RATE_LIMIT',429,{'Retry-After':str(ttl)})

@dataclass(frozen=True)
class _HttpAttempt:
    key: str
    ticket: object
    threshold: int
    cooldown: float

    def allows_retry(self):
        return _HTTP_CIRCUITS.allows_retry(self.ticket)


def circuit_enter(cfg, route):
    from .http_transport import number
    threshold = number(cfg, 'circuitFailureThreshold', 0, 0, 10000)
    if not threshold:
        return None
    if not threshold.is_integer():
        raise fault('Circuit failure threshold must be a whole number')
    cooldown = number(cfg, 'circuitResetSeconds', 30, 1, 86400)
    key = key_for(cfg, route)
    try:
        return _HttpAttempt(key, _HTTP_CIRCUITS.begin(key), int(threshold), cooldown)
    except CircuitCapacityError:
        raise fault('Circuit breaker capacity exceeded') from None
    except CircuitOpenError:
        raise fault('HTTP circuit is open', 'HTTP_CIRCUIT_OPEN', 503) from None


def circuit_result(cfg, attempt, failed):
    if attempt is not None:
        _HTTP_CIRCUITS.finish(attempt.key, attempt.ticket, attempt, failed)


def retry_delay(cfg,attempt,response=None):
    from .http_transport import number, boolean
    maximum=number(cfg,'maxRetryDelayMs',30000,0,300000)/1000
    delay=min(maximum,number(cfg,'retryDelayMs',100,0,300000)/1000*2**attempt)
    if response is not None and boolean(cfg.get('respectRetryAfter'),True):
        raw=response.headers.get('retry-after')
        if raw:
            try:wait=float(raw)
            except ValueError:
                try:wait=parsedate_to_datetime(raw).timestamp()-time.time()
                except (ValueError,TypeError,OverflowError,OSError):wait=0
            # A server-specified minimum must never be shortened to our local cap.
            if wait > maximum:
                return None
            if math.isfinite(wait):return max(delay,wait,0)
    return random.uniform(delay/2,delay) if boolean(cfg.get('retryJitter'),True) else delay

def retryable(cfg,method,headers,status):
    from .http_transport import boolean
    safe=method in ('GET','HEAD','OPTIONS','PUT','DELETE') or bool(headers.get('idempotency-key')) or boolean(cfg.get('retryNonIdempotent'))
    statuses={int(s.strip()) for s in str(cfg.get('retryStatusCodes') or '').split(',') if s.strip().isdigit()}
    return safe and status in statuses

def jwks_key(cfg,token):
    import jwt
    from .http_transport import client_for, number, secure_url
    url=secure_url(str(cfg.get('jwtJwksUrl') or ''),{**cfg,'confidentiality':True})
    algorithm=str(cfg.get('jwtAlgorithm') or 'RS256')
    if algorithm.startswith('HS'):raise fault('JWKS verification requires an asymmetric algorithm')
    header=jwt.get_unverified_header(token);kid=header.get('kid')
    if header.get('alg')!=algorithm or not isinstance(kid,str) or len(kid)>256:raise fault('JWT key/algorithm not accepted','HTTP_SECURITY',401)
    key=key_for(cfg,url+algorithm)
    def cached_key():
        """Return (verification key, None) from cache, or (None, fetch lock) when a refresh is needed.

        The global lock only guards the cache; it is never held during network I/O.
        """
        now=time.monotonic()
        with _LOCK:
            cached=_JWKS.get(key);fresh=cached and cached['until']>now
            keys=cached['keys'] if fresh else {}
            if kid in keys:return keys[kid],None
            # Unknown key IDs can trigger one refresh per cooldown, not per attacker token.
            if cached and now-cached['fetched']<number(cfg,'jwtJwksRefreshSeconds',10,1,300):raise fault('JWT signing key not found','HTTP_SECURITY',401)
            if len(_JWKS)>=128 and key not in _JWKS:raise fault('JWT key cache capacity exceeded','HTTP_SECURITY',503)
            if key not in _JWKS_FETCH and len(_JWKS_FETCH)>=256:_JWKS_FETCH.pop(next(iter(_JWKS_FETCH)))
            return None,_JWKS_FETCH.setdefault(key,threading.Lock())
    found,fetch_lock=cached_key()
    if fetch_lock is None:return found
    timeout=number(cfg,'jwtJwksTimeoutSeconds',5,1,60)
    # One fetch per JWKS URL at a time; concurrent requests wait for it, then reuse its result.
    if not fetch_lock.acquire(timeout=timeout+5):raise fault('JWT key discovery unavailable','HTTP_SECURITY',503)
    try:
        found,_=cached_key()
        if found is not None:return found
        now=time.monotonic()
        try:
            with client_for(cfg).stream('GET',url,timeout=timeout,follow_redirects=False) as response:
                response.raise_for_status();chunks=[];size=0
                for chunk in response.iter_bytes():
                    size+=len(chunk)
                    if size>1024**2:raise ValueError()
                    chunks.append(chunk)
            document=json.loads(b''.join(chunks));keys={}
            # RFC 7517: keys of another type or curve are ignored; they never stop the usable ones.
            kind='EC' if algorithm.startswith('ES') else 'RSA';curve={'ES256':'P-256','ES384':'P-384','ES512':'P-521'}.get(algorithm)
            if len(document.get('keys',[]))>128:raise ValueError()
            for definition in document.get('keys',[]):
                if definition.get('use','sig')!='sig' or definition.get('alg',algorithm)!=algorithm or definition.get('kty')!=kind or not isinstance(definition.get('kid'),str):continue
                if curve and definition.get('crv')!=curve:continue
                if 'key_ops' in definition and 'verify' not in definition['key_ops']:continue
                if definition.get('kid') in keys:raise ValueError()
                try:keys[definition['kid']]=jwt.PyJWK.from_dict(definition,algorithm=algorithm).key
                except (jwt.PyJWTError,ValueError,TypeError,KeyError):continue
        except Exception:raise fault('JWT key discovery unavailable','HTTP_SECURITY',503) from None
        with _LOCK:_JWKS[key]={'keys':keys,'until':now+number(cfg,'jwtJwksCacheSeconds',300,1,86400),'fetched':now}
        if kid not in keys:raise fault('JWT signing key not found','HTTP_SECURITY',401)
        return keys[kid]
    finally:fetch_lock.release()

def cors_headers(cfg,headers,methods,preflight=False):
    from .http_transport import boolean, number
    origins=str(cfg.get('corsAllowedOrigins') or '').replace(',',' ').split();origin=headers.get('origin')
    if isinstance(origin,list):raise fault('Multiple Origin headers are not accepted','HTTP_SECURITY',400)
    if not origin or not origins:return {}
    credentials=boolean(cfg.get('corsAllowCredentials'))
    if '*' in origins and credentials:raise fault('Credentialed CORS requires explicit origins')
    if origin not in origins and '*' not in origins:raise fault('CORS origin is not allowed','HTTP_SECURITY',403)
    result={'Access-Control-Allow-Origin':'*' if '*' in origins else origin,'Vary':'Origin'}
    if credentials:result['Access-Control-Allow-Credentials']='true'
    if preflight:
        requested=headers.get('access-control-request-method','').upper()
        if requested not in methods:raise fault('CORS method is not allowed','HTTP_SECURITY',403)
        allowed={s.lower() for s in str(cfg.get('corsAllowedHeaders') or 'content-type,authorization').replace(',',' ').split()}
        wanted={s.strip().lower() for s in headers.get('access-control-request-headers','').split(',') if s.strip()}
        if not wanted.issubset(allowed) and '*' not in allowed:raise fault('CORS headers are not allowed','HTTP_SECURITY',403)
        result.update({'Access-Control-Allow-Methods':', '.join(sorted(methods)),'Access-Control-Allow-Headers':', '.join(sorted(wanted)),'Access-Control-Max-Age':str(int(number(cfg,'corsMaxAgeSeconds',600,0,86400)))})
        result['Vary']='Origin, Access-Control-Request-Method, Access-Control-Request-Headers'
    elif cfg.get('corsExposeHeaders'):result['Access-Control-Expose-Headers']=str(cfg['corsExposeHeaders'])
    return result
