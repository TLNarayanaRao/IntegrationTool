"""Shared Python HTTP transport and authentication for Studio and both exports."""
from __future__ import annotations
from .json_exact import dumps_exact
import atexit, base64, gzip, hashlib, heapq, hmac, json, math, os, re, ssl, tempfile, threading, time, urllib.parse, uuid
from pathlib import Path
import httpx
from .rest_contract import encode_reserved_query, multipart_contract, multipart_form_bytes, operation_config, reserved_query_keys, validate_parameters, wire_parameters
from .http_messages import request_config, mime_body, response_encoding, response_tree, soap_multipart, wire_text, multi_values, object_value as message_object_value
from .text_safety import decode_received, header_bytes, query_pairs, text_bytes, unencodable
from .http_security import api_key, apply_api_key, sign_aws, supplied_api_keys, validate_aws
from .http_contracts import schema_errors, response_schema,request_schema,media_schema,response_content,parse_json
from .http_policy import (cache_only_request, cached_http_response, circuit_enter, circuit_result, invalidate_shared_cache, outbound_trace,
                          retry_delay, retryable, shared_cache_request, store_http_response)

class HTTPFault(ValueError):
    def __init__(self, message, fault_type='HTTP_SECURITY', status=401, *, retry_after=None):
        super().__init__(message); self.fault_type=fault_type; self.status=status; self.retry_after=retry_after


def http_status_fault(status, headers):
    retry_after = None
    if status in (429, 503):
        try:
            retry_after = headers.get('retry-after')
        except LookupError:
            # An ambiguous multi-value header cannot provide a retry time.
            pass
    fault = HTTPFault(
        f'HTTP response status {status}',
        'HTTP_CLIENT_ERROR' if status < 500 else 'HTTP_SERVER_ERROR',
        status,
        retry_after=retry_after,
    )
    # Catch-by-code must distinguish upstream responses from local transport errors.
    fault.code = str(status)
    return fault

def boolean(value, default=False):
    if value is None or value == '': return default
    return str(value).lower() in ('true','1','yes','on')

def number(cfg,key,default,minimum=0,maximum=1000000000):
    try: value=float(default if cfg.get(key) in (None,'') else cfg[key])
    except (ValueError,TypeError): raise HTTPFault(f'{key} must be a number','HTTP_CONFIGURATION',400)
    if not math.isfinite(value) or not minimum <= value <= maximum: raise HTTPFault(f'{key} must be between {minimum} and {maximum}','HTTP_CONFIGURATION',400)
    return value

def object_value(value,label):
    try:
        return message_object_value(value, label)
    except ValueError as error:
        raise HTTPFault(str(error), 'HTTP_CONFIGURATION', 400) from None

def merged(connection,activity):
    result={**(connection or {}),**(activity or {})}
    result['headers']={**object_value((connection or {}).get('headers'),'Default headers'),**object_value((activity or {}).get('headers'),'Headers')}
    result['query']={**object_value((connection or {}).get('query'),'Default query'),**object_value((activity or {}).get('query'),'Query')}
    return result

def _store(path,kind,password,alias=''):
    if not path: return b'',b'',b''
    raw=Path(path).expanduser().read_bytes()
    if kind.upper() in ('PKCS12','P12','PFX'):
        from cryptography.hazmat.primitives.serialization import pkcs12, Encoding, PrivateFormat, NoEncryption
        key,cert,chain=pkcs12.load_key_and_certificates(raw,password.encode() if password else None)
        return (cert.public_bytes(Encoding.PEM) if cert else b'')+b''.join(item.public_bytes(Encoding.PEM) for item in chain or []), key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption()) if key else b'', b''.join(item.public_bytes(Encoding.PEM) for item in ([cert] if cert else [])+list(chain or []))
    if kind.upper() == 'JKS':
        import shutil, subprocess
        executable=shutil.which('keytool')
        if not executable and os.environ.get('JAVA_HOME'):
            candidate=Path(os.environ['JAVA_HOME'])/'bin'/('keytool.exe' if os.name=='nt' else 'keytool')
            if candidate.is_file():executable=str(candidate)
        if not executable:raise HTTPFault('JKS stores require Java keytool or convert the store to PKCS12','HTTP_CONFIGURATION',400)
        with tempfile.TemporaryDirectory(prefix='mina-jks-') as directory:
            target=Path(directory)/'converted.p12';destination_password=uuid.uuid4().hex
            arguments=[executable,'-importkeystore','-srckeystore',str(Path(path).expanduser()),'-srcstoretype','JKS','-srcstorepass:env','MINA_SOURCE_STORE_PASS','-destkeystore',str(target),'-deststoretype','PKCS12','-deststorepass:env','MINA_DEST_STORE_PASS','-noprompt']
            if alias:arguments+=['-srcalias',alias]
            result=subprocess.run(arguments,env={**os.environ,'MINA_SOURCE_STORE_PASS':password,'MINA_DEST_STORE_PASS':destination_password},stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
            if result.returncode:raise HTTPFault('JKS conversion failed; check store password and alias','HTTP_CONFIGURATION',400)
            return _store(target,'PKCS12',destination_password)
    if kind.upper() != 'PEM': raise HTTPFault('Store type must be PEM, PKCS12 or JKS','HTTP_CONFIGURATION',400)
    return raw,b'',raw

def certificate_files(folder):
    """Read ordinary certificate files; OpenSSL hash-directory names are unnecessary."""
    directory=Path(str(folder)).expanduser()
    try:
        if not directory.is_dir():raise ValueError()
        files=sorted((path for path in directory.iterdir() if path.is_file() and path.suffix.lower() in ('.pem','.crt','.cer','.der')),key=lambda path:path.name.lower())
        if not files:raise HTTPFault('Trusted certificate folder contains no PEM/CRT/CER/DER certificates','HTTP_CONFIGURATION',400)
        if len(files)>256:raise HTTPFault('Trusted certificate folder exceeds 256 certificate files','HTTP_CONFIGURATION',400)
        return files
    except HTTPFault:raise
    except (OSError,ValueError):raise HTTPFault('Trusted certificate folder does not exist or cannot be read','HTTP_CONFIGURATION',400) from None

def load_certificate_folder(ctx,folder):
    total=0
    for path in certificate_files(folder):
        try:
            with path.open('rb') as source:raw=source.read(8*1024**2+1)
            total+=len(raw)
            if len(raw)>8*1024**2 or total>32*1024**2:raise HTTPFault('Trusted certificate folder exceeds certificate size limits','HTTP_CONFIGURATION',400)
            if b'-----BEGIN' in raw:
                if b'PRIVATE KEY-----' in raw:raise ValueError()
                certificates=re.findall(rb'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----',raw,re.S)
                if not certificates:raise ValueError()
                pem=b'\n'.join(certificates).decode('ascii')
            else:pem=ssl.DER_cert_to_PEM_cert(raw)
            ctx.load_verify_locations(cadata=pem)
        except HTTPFault:raise
        except (OSError,ValueError,ssl.SSLError):raise HTTPFault(f'Cannot load trusted certificate file: {path.name}','HTTP_CONFIGURATION',400) from None
    # Intermediates assist path building; a chain must still reach a trusted root.
    if hasattr(ssl,'VERIFY_X509_PARTIAL_CHAIN'):ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN

def tls_context(cfg,server=False):
    """TLS settings as an SSLContext; every unusable file, password or option is a configuration fault."""
    try:return _tls_context(cfg,server)
    except HTTPFault:raise
    except ssl.SSLError as error:
        reason=str(getattr(error,'reason','') or '').replace('_',' ').lower() or ' '.join(str(error).split())[:160]
        raise HTTPFault(f'TLS certificate, private key, password or cipher setting cannot be used: {reason}','HTTP_CONFIGURATION',400) from None
    except OSError as error:
        name=f': {Path(str(error.filename)).name}' if error.filename else ''
        raise HTTPFault(f'A TLS certificate, private key or store file cannot be read{name}','HTTP_CONFIGURATION',400) from None
    except (ValueError,TypeError):
        raise HTTPFault('A TLS store cannot be opened; check its type, password and contents','HTTP_CONFIGURATION',400) from None

def _tls_context(cfg,server):
    verify=boolean(cfg.get('verifyTls'),True)
    if boolean(cfg.get('defaultConfidentiality')) and not verify:raise HTTPFault('Default confidentiality requires server certificate and hostname verification','HTTP_CONFIGURATION',400)
    ctx=ssl.create_default_context(ssl.Purpose.CLIENT_AUTH if server else ssl.Purpose.SERVER_AUTH)
    if not server and not verify: ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_NONE
    version=str(cfg.get('tlsVersion') or 'TLSv1.2')
    versions={'TLSv1.2':ssl.TLSVersion.TLSv1_2,'TLSv1.3':ssl.TLSVersion.TLSv1_3}
    if version not in versions: raise HTTPFault('Only TLSv1.2 and TLSv1.3 are supported','HTTP_CONFIGURATION',400)
    ctx.minimum_version=versions[version]
    if cfg.get('maximumTlsVersion'):
        if cfg['maximumTlsVersion'] not in versions: raise HTTPFault('Only TLSv1.2 and TLSv1.3 are supported','HTTP_CONFIGURATION',400)
        ctx.maximum_version=versions[cfg['maximumTlsVersion']]
        if ctx.maximum_version<ctx.minimum_version: raise HTTPFault('Maximum TLS version precedes minimum','HTTP_CONFIGURATION',400)
    if cfg.get('cipherSuites'): ctx.set_ciphers(str(cfg['cipherSuites']))
    ca=cfg.get('trustStoreFile') or cfg.get('certificateAuthorityFile')
    if ca:
        _,_,trust=_store(ca,str(cfg.get('trustStoreType') or 'PEM'),str(cfg.get('trustStorePassword') or ''))
        if not trust: raise HTTPFault('Trust store contains no certificates','HTTP_CONFIGURATION',400)
        ctx.load_verify_locations(cadata=trust.decode())
    if cfg.get('trustedCertificateFolder'):load_certificate_folder(ctx,cfg['trustedCertificateFolder'])
    if cfg.get('crlFile'):
        ctx.load_verify_locations(cafile=str(cfg['crlFile']));ctx.verify_flags|=ssl.VERIFY_CRL_CHECK_CHAIN
    identity=cfg.get('identityStoreFile');cert=cfg.get('certificateFile') or cfg.get('clientCertificateFile');key=cfg.get('privateKeyFile') or cfg.get('clientKeyFile')
    if identity:
        cert_data,key_data,_=_store(identity,str(cfg.get('identityStoreType') or 'PKCS12'),str(cfg.get('identityStorePassword') or ''),str(cfg.get('keyAlias') or ''))
        if not cert_data or not key_data: raise HTTPFault('Identity store needs a private key and certificate','HTTP_CONFIGURATION',400)
        with tempfile.TemporaryDirectory(prefix='mina-tls-') as folder:
            cp=Path(folder)/'cert.pem';kp=Path(folder)/'key.pem';cp.write_bytes(cert_data);kp.write_bytes(key_data);os.chmod(kp,0o600);ctx.load_cert_chain(cp,kp)
    elif cert:
        ctx.load_cert_chain(str(cert),str(key) if key else None,cfg.get('privateKeyPassword') or cfg.get('clientKeyPassword') or '')  # None would make OpenSSL ask on the console
    elif server: raise HTTPFault('HTTPS server requires an identity store or certificate and private key','HTTP_CONFIGURATION',400)
    if server:
        mode=str(cfg.get('clientAuthentication') or 'none').lower()
        if mode not in ('none','optional','required'): raise HTTPFault('Invalid client certificate authentication mode','HTTP_CONFIGURATION',400)
        ctx.verify_mode={'none':ssl.CERT_NONE,'optional':ssl.CERT_OPTIONAL,'required':ssl.CERT_REQUIRED}[mode]
    return ctx

def validate_authentication(cfg,server=False):
    scheme=str(cfg.get('authentication') or 'None').lower()
    allowed={'none','basic','bearer','jwt','hmac','oauth2','certificate','api key'}|({'ldap'} if server else {'digest','ntlm','aws signature v4'})
    if scheme not in allowed:raise HTTPFault('Authentication is not supported for this connection role','HTTP_CONFIGURATION',400)
    def require(key,label):
        if not cfg.get(key):raise HTTPFault(label+' is required','HTTP_CONFIGURATION',400)
    if scheme in ('basic','digest','ntlm'):require('username','Username');require('password','Password')
    elif scheme=='bearer':require('bearerToken','Bearer token')
    elif scheme=='api key':api_key(cfg)
    elif scheme=='aws signature v4':validate_aws(cfg)
    elif scheme=='hmac':require('hmacSecret','HMAC secret')
    elif scheme=='jwt' and not (not server and cfg.get('jwtToken')):
        if server and cfg.get('jwtJwksUrl'):
            secure_url(str(cfg['jwtJwksUrl']),{**cfg,'confidentiality':True})
            if str(cfg.get('jwtAlgorithm') or 'HS256').startswith('HS'):raise HTTPFault('JWKS requires an asymmetric JWT algorithm','HTTP_CONFIGURATION',400)
        elif not _jwt_key(cfg,sign=not server):raise HTTPFault('JWT key is required','HTTP_CONFIGURATION',400)
    elif scheme=='oauth2':
        require('oauthClientId','OAuth client ID')
        client_auth = str(cfg.get('oauthClientAuthentication') or 'basic')
        if client_auth not in ('basic', 'body', 'private_key_jwt'):
            raise HTTPFault('Unsupported OAuth client authentication method','HTTP_CONFIGURATION',400)
        if client_auth == 'private_key_jwt':
            require('oauthClientPrivateKeyFile', 'OAuth client signing key')
            if str(cfg.get('oauthClientAssertionAlgorithm') or 'RS256') not in ('RS256', 'RS384', 'RS512', 'ES256', 'ES384', 'ES512'):
                raise HTTPFault('OAuth client assertions require a supported asymmetric algorithm','HTTP_CONFIGURATION',400)
        secure_url(str(cfg.get('oauthIntrospectionUrl' if server else 'oauthTokenUrl') or ''),{**cfg,'confidentiality':True})
        if not server and cfg.get('oauthGrantType')=='password':require('oauthUsername','OAuth user name');require('oauthPassword','OAuth user password')
    elif scheme=='ldap':
        require('ldapUrl','LDAP URL')
        if not cfg.get('ldapUserDnTemplate') and not cfg.get('ldapBaseDn'):raise HTTPFault('LDAP user DN template or search base is required','HTTP_CONFIGURATION',400)
        if not str(cfg['ldapUrl']).startswith('ldaps://') and not boolean(cfg.get('ldapStartTls'),True):raise HTTPFault('LDAP requires LDAPS or StartTLS','HTTP_CONFIGURATION',400)
    elif scheme=='certificate' and not server and not (cfg.get('identityStoreFile') or cfg.get('clientCertificateFile') or cfg.get('certificateFile')):raise HTTPFault('Client identity certificate is required','HTTP_CONFIGURATION',400)

def split_http_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
        # urlsplit validates the port lazily.
        _ = parts.port
        return parts
    except ValueError:
        raise HTTPFault('HTTP URL contains an invalid host or port','HTTP_CONFIGURATION',400) from None

def secure_url(url,cfg):
    parts=split_http_url(url)
    if parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password or parts.fragment: raise HTTPFault('HTTP URL must have a host, no embedded credentials or fragment','HTTP_CONFIGURATION',400)
    if (str(cfg.get('authentication') or '').lower()=='certificate' or boolean(cfg.get('defaultConfidentiality')) or boolean(cfg.get('confidentiality')) or boolean(cfg.get('tlsEnabled'))) and parts.scheme!='https': raise HTTPFault('Confidentiality requires HTTPS','HTTP_CONFIGURATION',400)
    return url

def _origin(url):
    return url.scheme, url.host, url.port or (443 if url.scheme == 'https' else 80)

def _validate_redirect_target(request):
    policy = request.extensions.get('mina_redirect_policy')
    if policy is None:
        return
    initial, protected, previous_scheme = policy
    target = _origin(request.url)
    if request.url.scheme not in ('http','https') or request.url.userinfo or not request.url.host:
        raise HTTPFault('HTTP redirect target is not a valid HTTP endpoint','HTTP_SECURITY',403)
    if previous_scheme == 'https' and target[0] != 'https':
        raise HTTPFault('HTTPS requests cannot redirect to an insecure endpoint','HTTP_SECURITY',403)
    if protected and target != initial:
        raise HTTPFault('Cross-origin redirect blocked for a protected HTTP request','HTTP_SECURITY',403)
    request.extensions['mina_redirect_policy'] = initial, protected, target[0]

def _seconds(cfg,ms,seconds,default):
    value=number(cfg,ms,default*1000)/1000 if ms in cfg and cfg[ms] not in ('',None) else number(cfg,seconds,default)
    return value or None

_POOL={};_POOL_LOCK=threading.RLock();_TOKENS={};_TOKEN_SCOPES={};_NONCES={};_SECURITY_LOCK=threading.RLock()
_NONCE_EXPIRY=[]  # heap of (deadline, _NONCES key)

def close_clients(scope=None):
    with _POOL_LOCK:
        keys=[key for key,client in _POOL.items() if scope is None or client._mina_scope==scope]
        clients=[_POOL.pop(key) for key in keys]
    first_error=None
    for client in clients:
        try:client.close()
        except Exception as error:
            if first_error is None:first_error=error
    with _SECURITY_LOCK:
        for key in list(_TOKENS):
            if scope is None or _TOKEN_SCOPES.get(key)==scope:_TOKENS.pop(key,None);_TOKEN_SCOPES.pop(key,None)
    if first_error is not None:raise first_error
atexit.register(close_clients)


def _release_route(client, route, gate, acquired=True):
    with client._mina_lock:
        if acquired:gate.release()
        users=client._mina_route_users
        users[route]-=1
        if not users[route]:
            del users[route]
            del client._mina_routes[route]


def _connection_detail(url, error):
    """': host:port (reason)'. Never the path, the query or credentials in the URL."""
    try:
        target = urllib.parse.urlsplit(url)
        port = target.port or (443 if target.scheme == 'https' else 80)
        host = f'[{target.hostname}]' if ':' in (target.hostname or '') else target.hostname
    except ValueError:
        return ''
    reason = ' '.join(str(error).split())[:200] or ('timed out' if isinstance(error, httpx.TimeoutException) else '')
    return f': {host}:{port}' + (f' ({reason})' if reason else '')


def _acquire_route(client, route, timeout):
    # Count both executing requests and waiters before releasing the map lock.
    # Idle destinations must not accumulate when URLs are supplied dynamically.
    with client._mina_lock:
        if not hasattr(client,'_mina_route_users'):client._mina_route_users={}
        gate=client._mina_routes.get(route)
        if gate is None:
            gate=threading.BoundedSemaphore(client._mina_route_limit)
            client._mina_routes[route]=gate
        client._mina_route_users[route]=client._mina_route_users.get(route,0)+1
    try:
        if not gate.acquire(timeout=timeout):raise _local_limit(HTTPFault('HTTP pool timeout','HTTP_TIMEOUT',504))
    except BaseException:
        _release_route(client,route,gate,False)
        raise
    return gate

_NETWORK=('defaultConfidentiality','confidentiality','tlsEnabled','verifyTls','tlsVersion','maximumTlsVersion','cipherSuites','certificateAuthorityFile','trustStoreFile','trustStoreType','trustStorePassword','identityStoreFile','identityStoreType','identityStorePassword','keyAlias','certificateFile','privateKeyFile','privateKeyPassword','clientCertificateFile','clientKeyFile','clientKeyPassword','crlFile','proxyHost','proxyPort','proxyUrl','proxyUsername','proxyPassword','httpVersion','maximumTotalConnections','maximumConnectionsPerHost','idleConnectionTimeoutMs','disableConnectionPooling','usePersistentConnections','authentication','username','password','bearerToken','oauthClientId','oauthClientSecret','oauthTokenUrl','oauthScope','oauthGrantType','oauthRefreshToken','oauthAuthorizationCode','oauthRedirectUri','jwtSecret','jwtToken','hmacSecret','hmacKeyId','enableCookies','resourceId','_httpScope','baseUrl','oauthCodeVerifier','oauthClientAuthentication','jwtPrivateKeyFile','jwtPublicKeyFile','apiKeySecret','awsAccessKeyId','oauthUsername','oauthAudience','oauthResource')
_TLS_FILES=('certificateAuthorityFile','trustStoreFile','identityStoreFile','certificateFile','privateKeyFile','clientCertificateFile','clientKeyFile','crlFile')
def _fingerprint(cfg,files=True):
    """Identity of a client. `files`: a certificate renewed on disk needs a new client."""
    values={key:cfg.get(key) for key in _NETWORK}
    for key in _TLS_FILES if files else ():
        if cfg.get(key):
            try:status=os.stat(os.path.expanduser(str(cfg[key])));values['_'+key]=(status.st_mtime_ns,status.st_size)
            except (OSError,ValueError):pass  # reported when the client is created
    if str(cfg.get('httpVersion')) == '3':
        values.update({key:cfg.get(key) for key in ('_inboundHttp','maxRequestBodyBytes','maxResponseBodyBytes','activityTimeoutSeconds')})
    folder=cfg.get('trustedCertificateFolder');values['trustedCertificateFolder']=folder
    if folder and files:
        try:values['_certificateFiles']=[(str(path),path.stat().st_mtime_ns,path.stat().st_size) for path in certificate_files(folder)]
        except OSError:raise HTTPFault('Trusted certificate folder cannot be read','HTTP_CONFIGURATION',400) from None
    return hashlib.sha256(json.dumps(values,sort_keys=True,default=str).encode()).hexdigest()

def client_for(cfg):
    key=_fingerprint(cfg)
    with _POOL_LOCK:
        if key in _POOL:
            _POOL[key]._mina_used=time.monotonic()
            return _POOL[key]
        if len(_POOL)>=128:
            # Over weeks, renewed certificates and changing settings leave clients that nobody uses.
            unused=[item for item,client in _POOL.items() if not getattr(client,'_mina_route_users',None) and time.monotonic()-getattr(client,'_mina_used',0)>=600]
            if unused:_POOL.pop(min(unused,key=lambda item:getattr(_POOL[item],'_mina_used',0))).close()
        if len(_POOL)>=128: raise HTTPFault('HTTP shared client limit reached; close unused clients','HTTP_CONFIGURATION',400)
        total=int(number(cfg,'maximumTotalConnections',200,1,100000));per=int(number(cfg,'maximumConnectionsPerHost',20,1,total))
        persistent=boolean(cfg.get('usePersistentConnections'),True) and not boolean(cfg.get('disableConnectionPooling'))
        proxy=cfg.get('proxyUrl')
        if not proxy and cfg.get('proxyHost'):
            credentials=urllib.parse.quote(str(cfg.get('proxyUsername') or ''),safe='')+':'+urllib.parse.quote(str(cfg.get('proxyPassword') or ''),safe='')+'@' if cfg.get('proxyUsername') else ''
            proxy=f'http://{credentials}{cfg["proxyHost"]}:{int(number(cfg,"proxyPort",8080,1,65535))}'
        version=str(cfg.get('httpVersion') or '1.1')
        if version == '3' and cfg.get('_inboundHttp'):
            version = '2'  # Authentication and reference services still use the HTTPS client.
        if version not in ('1.1','2','3'): raise HTTPFault('Client HTTP version must be 1.1, 2 or 3','HTTP_CONFIGURATION',400)
        transport = None
        if version == '3':
            if proxy or not boolean(cfg.get('verifyTls'), True) or cfg.get('clientCertificateFile') or cfg.get('certificateFile') or cfg.get('identityStoreFile') or cfg.get('maximumTlsVersion') == 'TLSv1.2':
                raise HTTPFault('HTTP/3 requires direct HTTPS, verified TLS 1.3 and no client certificate','HTTP_CONFIGURATION',400)
            if cfg.get('crlFile') or cfg.get('cipherSuites'):
                raise HTTPFault('HTTP/3 does not support custom CRLs or cipher suites','HTTP_CONFIGURATION',400)
            try:
                import aioquic  # noqa: F401
            except ImportError:
                raise HTTPFault('Install aioquic to use HTTP/3','HTTP_CONFIGURATION',400) from None
            from .http3_client import HTTP3Transport
            transport = HTTP3Transport(tls_context(cfg), int(number(cfg,'maxRequestBodyBytes',64*1024**2,1)),
                                       int(number(cfg,'maxResponseBodyBytes',64*1024**2,1)), number(cfg,'activityTimeoutSeconds',180,1))
        import http.cookiejar
        class RejectCookies(http.cookiejar.DefaultCookiePolicy):
            def set_ok(self,cookie,request):return False
        cookies=None if boolean(cfg.get('enableCookies')) else http.cookiejar.CookieJar(policy=RejectCookies())
        client=httpx.Client(cookies=cookies,verify=tls_context(cfg),proxy=proxy or None,http2=version=='2',transport=transport,trust_env=False,limits=httpx.Limits(max_connections=total,max_keepalive_connections=total if persistent else 0,keepalive_expiry=number(cfg,'idleConnectionTimeoutMs',30000)/1000),timeout=30,event_hooks={'request':[_validate_redirect_target]})
        client._mina_route_limit=per;client._mina_routes={};client._mina_lock=threading.Lock();client._mina_scope=cfg.get('_httpScope');client._mina_used=time.monotonic();_POOL[key]=client
        client._mina_network_fingerprint = key
        return client

def _jwt_key(cfg,sign=False):
    key=cfg.get('jwtPrivateKeyFile') if sign else cfg.get('jwtPublicKeyFile')
    if not key:return str(cfg.get('jwtSecret') or '')
    try:return Path(key).expanduser().read_text(encoding='utf-8')
    except (OSError,UnicodeError):raise HTTPFault('The JWT key file cannot be read','HTTP_CONFIGURATION',400) from None

def jwt_token(cfg):
    if cfg.get('jwtToken'):return str(cfg['jwtToken'])
    import jwt
    algorithm=str(cfg.get('jwtAlgorithm') or 'HS256')
    if algorithm not in ('HS256','HS384','HS512','RS256','RS384','RS512','ES256','ES384'):raise HTTPFault('Unsupported JWT algorithm','HTTP_CONFIGURATION',400)
    key=_jwt_key(cfg,True)
    if not key:raise HTTPFault('JWT signing key is required','HTTP_CONFIGURATION',400)
    now=int(time.time());claims=object_value(cfg.get('jwtClaims'),'JWT claims');claims={**claims,'iat':now,'exp':now+int(number(cfg,'jwtLifetimeSeconds',300,1,86400))}
    if cfg.get('jwtIssuer'):claims['iss']=cfg['jwtIssuer']
    if cfg.get('jwtAudience'):claims['aud']=cfg['jwtAudience']
    try:return jwt.encode(claims,key,algorithm=algorithm)
    except (ValueError,TypeError,jwt.PyJWTError):raise HTTPFault('The JWT key cannot sign with the selected algorithm','HTTP_CONFIGURATION',400) from None

def oauth_client_auth(cfg, endpoint, data):
    client_id = str(cfg.get('oauthClientId') or '')
    secret = str(cfg.get('oauthClientSecret') or '')
    method = cfg.get('oauthClientAuthentication') or 'basic'
    if method == 'basic':
        return (client_id, secret)
    if method == 'body':
        data.update(client_id=client_id, client_secret=secret)
        return None
    import jwt
    now = int(time.time())
    claims = {'iss':client_id, 'sub':client_id, 'aud':endpoint, 'iat':now, 'exp':now + 60, 'jti':uuid.uuid4().hex}
    key_id = cfg.get('oauthClientAssertionKeyId')
    try:
        assertion = jwt.encode(claims, Path(cfg['oauthClientPrivateKeyFile']).expanduser().read_bytes(),
                               algorithm=cfg.get('oauthClientAssertionAlgorithm') or 'RS256',
                               headers={'kid': str(key_id)} if key_id else None)
    except (OSError, KeyError, ValueError, jwt.PyJWTError):
        raise HTTPFault('Could not sign the OAuth client assertion','HTTP_CONFIGURATION',400) from None
    data.update(client_id=client_id, client_assertion=assertion,
                client_assertion_type='urn:ietf:params:oauth:client-assertion-type:jwt-bearer')
    return None


def _session_value(document, path):
    for key in path.split('.'):
        if not isinstance(document,dict) or key not in document:
            raise ValueError('Missing authentication response field')
        document = document[key]
    return document


def authentication_script(script, token=None, document=None):
    """Validate at design time, then interpret the same bounded pipeline after login."""
    if not isinstance(script,str) or len(script)>1024 or script.count('|')>=12:
        raise ValueError('Use up to 12 authentication script instructions within 1024 characters.')
    for instruction in script.split('|'):
        operation, _, argument = instruction.strip().partition(' ')
        operation = operation.lower()
        if operation in ('fallback','json'):
            if not re.fullmatch(r'[\w-]+(?:\.[\w-]+)*',argument):
                raise ValueError('Provide a dotted field path for fallback or json.')
        elif operation in ('prefix','remove-prefix'):
            if not re.fullmatch(r'[A-Za-z0-9._~-]{1,64}',argument):
                raise ValueError('Use a short token scheme name for prefix or remove-prefix.')
        elif operation not in ('trim','base64','decode-base64','urlencode') or argument:
            raise ValueError('Use fallback, json, trim, base64, decode-base64, urlencode, prefix or remove-prefix.')
        if document is None:
            continue
        if operation=='fallback':
            if not token:
                try:
                    token=_session_value(document,argument)
                except ValueError:
                    pass
            continue
        if not isinstance(token,str) or len(token)>16384:
            raise ValueError('Invalid login token.')
        if operation=='trim':
            token=token.strip()
        elif operation=='base64':
            token=base64.b64encode(token.encode()).decode()
        elif operation=='decode-base64':
            token=base64.b64decode(token,validate=True).decode()
        elif operation=='urlencode':
            token=urllib.parse.quote(token,safe='')
        elif operation=='json':
            token=_session_value(json.loads(token),argument)
        elif operation=='prefix':
            token=argument+' '+token
        elif operation=='remove-prefix':
            token=token.removeprefix(argument+' ')
    if document is not None and (not isinstance(token,str) or len(token)>16384):
        raise ValueError('Invalid login token.')
    return token


def _session_header(cfg, token):
    header = (cfg.get('sessionExchange') or {}).get('header')
    if header:
        if not re.fullmatch(r'X-[a-z0-9_-]+',header,re.I):
            raise HTTPFault('Invalid custom authentication header','HTTP_CONFIGURATION',400)
        return header.lower(),token
    return 'authorization','Bearer '+token


def _oauth_key(cfg):
    if cfg.get('sessionExchange'):
        # Both the response path and the receiving origin are part of token identity.
        cfg = {**cfg, 'oauthScope': json.dumps([cfg['sessionExchange'],cfg.get('url')],sort_keys=True)}
    # Without the file stamps: a renewed certificate must not lose the refresh token.
    return hashlib.sha256((_fingerprint(cfg,False)+json.dumps({k:cfg.get(k) for k in ('oauthTokenUrl','oauthClientId','oauthClientSecret','oauthScope','oauthGrantType','oauthRefreshToken','oauthAuthorizationCode','oauthRedirectUri','oauthClientPrivateKeyFile','oauthClientAssertionAlgorithm','oauthClientAssertionKeyId','oauthUsername','oauthPassword','oauthAudience','oauthResource')},sort_keys=True)).encode()).hexdigest()


_OAUTH_LOCKS=tuple(threading.RLock() for _ in range(64))
def _oauth_lock(key):
    # One slow token service must not stop the requests to all other systems.
    return _OAUTH_LOCKS[int(key[:2],16)%64]


def _oauth(cfg,client):
    token_url=secure_url(str(cfg.get('oauthTokenUrl') or ''),{**cfg,'confidentiality':True})
    key=_oauth_key(cfg)
    # Lock prevents simultaneous refreshes and authorization-code re-use.
    with _oauth_lock(key):
        cached=_TOKENS.get(key)
        if cached and cached[1]>time.time()+5:return cached[0]
        grant=str(cfg.get('oauthGrantType') or 'client_credentials');data={'grant_type':grant}
        if cached and grant in ('authorization_code','refresh_token'):
            if not cached[2]:raise HTTPFault('OAuth token expired; reauthorize or supply a refresh token','HTTP_SECURITY',401)
            grant='refresh_token';data={'grant_type':grant,'refresh_token':cached[2]}
        if cfg.get('oauthScope'):data['scope']=cfg['oauthScope']
        if grant=='refresh_token':data.setdefault('refresh_token',cfg.get('oauthRefreshToken'))
        elif grant=='authorization_code':data.update(code=cfg.get('oauthAuthorizationCode'),redirect_uri=cfg.get('oauthRedirectUri'))
        elif grant=='password':data.update(username=cfg.get('oauthUsername'),password=cfg.get('oauthPassword'))
        elif grant!='client_credentials':raise HTTPFault('Unsupported OAuth grant','HTTP_CONFIGURATION',400)
        for setting,name in (('oauthAudience','audience'),('oauthResource','resource')):
            if cfg.get(setting):data[name]=cfg[setting]
        if cfg.get('oauthCodeVerifier'):data['code_verifier']=cfg['oauthCodeVerifier']
        cid=str(cfg.get('oauthClientId') or '')
        if not cid:raise HTTPFault('OAuth client ID is required','HTTP_CONFIGURATION',400)
        exchange = cfg.get('sessionExchange')
        if exchange:
            if (not isinstance(exchange,dict) or grant!='client_credentials' or not cfg.get('oauthClientSecret')
                    or not all(isinstance(exchange.get(k),str) and exchange[k] for k in ('clientField','secondField','tokenPath'))
                    or exchange['clientField']==exchange['secondField']):
                raise HTTPFault('Configure custom authentication fields and credentials','HTTP_CONFIGURATION',400)
            kwargs={'json':{exchange['clientField']:cid,exchange['secondField']:cfg['oauthClientSecret']}}
        else:
            kwargs={'data':data,'auth':oauth_client_auth(cfg, token_url, data)}
        try:
            response=client.post(token_url,**kwargs,timeout=number(cfg,'oauthTimeoutSeconds',30,1,300),follow_redirects=False)
            response.raise_for_status()
            body=response.json()
            if exchange:
                try:
                    token=_session_value(body,exchange['tokenPath'])
                except ValueError:
                    if not exchange.get('script'):
                        raise
                    token=None
                if exchange.get('script'):
                    token=authentication_script(exchange['script'],token,body)
                expires=float(_session_value(body,exchange['expiryPath'])) if exchange.get('expiryPath') else 60
                body={}
            else:
                token=body['access_token'];expires=float(body.get('expires_in',60))
            if (not isinstance(token,str) or not token.strip() or not token.isascii() or not token.isprintable()
                    or str(body.get('token_type','Bearer')).lower()!='bearer' or not math.isfinite(expires) or expires<=0):
                raise ValueError()
        except Exception:raise HTTPFault('OAuth token exchange failed','HTTP_SECURITY',401) from None
        if len(_TOKENS)>=1024:_TOKENS.clear();_TOKEN_SCOPES.clear()
        _TOKEN_SCOPES[key]=cfg.get('_httpScope');_TOKENS[key]=(str(token),time.time()+expires,body.get('refresh_token') or (cached[2] if cached else cfg.get('oauthRefreshToken')));return str(token)

def hmac_signature(cfg,method,target,body,timestamp,nonce):
    algorithm=str(cfg.get('hmacAlgorithm') or 'SHA256').upper()
    if algorithm not in ('SHA256','SHA384','SHA512'):raise HTTPFault('Unsupported HMAC algorithm','HTTP_CONFIGURATION',400)
    secret=str(cfg.get('hmacSecret') or '')
    if not secret:raise HTTPFault('HMAC secret is required','HTTP_CONFIGURATION',400)
    canonical='\n'.join((method.upper(),target,str(timestamp),nonce,body.sha256 if hasattr(body,'sha256') else hashlib.sha256(body).hexdigest()))
    return base64.b64encode(hmac.new(secret.encode(),canonical.encode(),getattr(hashlib,algorithm.lower())).digest()).decode()

class NonPreemptiveBasic(httpx.Auth):
    requires_request_body=True
    def __init__(self,username,password):
        self.header='Basic '+base64.b64encode((username+':'+password).encode()).decode()
    def auth_flow(self,request):
        response=yield request
        if response.status_code==401 and 'basic' in response.headers.get('www-authenticate','').lower():
            request.headers['Authorization']=self.header
            yield request

def success_status_ranges(value):
    ranges = []
    for item in str(value or '200-299').split(','):
        match = re.fullmatch(r'\s*([1-5][0-9]{2})(?:\s*-\s*([1-5][0-9]{2}))?\s*', item)
        if not match:
            raise HTTPFault('Success status codes must contain HTTP codes or ranges such as 200-299,404','HTTP_CONFIGURATION',400)
        start, end = int(match[1]), int(match[2] or match[1])
        if end < start:
            raise HTTPFault('A success status range must start at or below its end','HTTP_CONFIGURATION',400)
        ranges.append((start, end))
    return ranges


def request(cfg,connection=None):
    cfg=merged(connection,cfg)
    if cfg.get('pagination') and cfg.get('operation') in (None,'','request','invoke'):
        from .http_paging import paged, paging_mode
        if paging_mode(cfg):return paged(cfg,_dispatch)
    return _dispatch(cfg)

def _dispatch(cfg):
    if cfg.get('backupUrls') and cfg.get('operation') != 'write_precondition':
        from .http_failover import balanced, endpoints
        urls=endpoints(cfg)
        if urls:return balanced(cfg,urls,_request)
    try:return _request(cfg)
    except UnicodeEncodeError as error:  # form fields, query and path values are UTF-8
        raise HTTPFault(unencodable(error.object,error.encoding,error,'An HTTP request value'),'HTTP_CONFIGURATION',400) from None

def _not_sent(fault):
    """The endpoint certainly did not receive the request, so another one may process it."""
    fault.not_sent=True
    return fault

def _local_limit(fault):
    """All connections of this runtime are busy: nothing was sent and the endpoint is not at fault."""
    fault.local_limit=True
    return _not_sent(fault)

def _request(cfg):
    cfg=dict(cfg)
    try:cfg=request_config(cfg)
    except (ValueError,TypeError,KeyError) as error:raise HTTPFault(str(error),'HTTP_CONFIGURATION',400) from None
    operation = cfg.get('operation')
    if operation == 'write_precondition':
        from .http_policy import write_precondition
        return write_precondition(cfg)
    try:cfg=operation_config(cfg)
    except (ValueError,KeyError,TypeError) as error:raise HTTPFault('Invalid REST contract: '+str(error),'HTTP_CONFIGURATION',400) from None
    validate_authentication(cfg)
    if cfg.get('connectorMode')=='server':raise HTTPFault('Outbound call requires a client shared connection','HTTP_CONFIGURATION',400)
    if str(cfg.get('httpVersion')) == '3' and (cfg.get('streamRequest') or cfg.get('responseFile') or cfg.get('bodyType') == 'file' or operation in ('sse_read','websocket_exchange')):
        raise HTTPFault('HTTP/3 client currently supports buffered HTTP requests only','HTTP_CONFIGURATION',400)
    url=str(cfg.get('url') or cfg.get('path') or '')
    parts=split_http_url(url)
    if not parts.scheme:
        if parts.netloc:
            raise HTTPFault('Use an absolute HTTP URL or a relative path','HTTP_CONFIGURATION',400)
        effective_scheme='https' if boolean(cfg.get('defaultConfidentiality')) or boolean(cfg.get('confidentiality')) or boolean(cfg.get('tlsEnabled')) else cfg.get('scheme') or 'http'
        host=str(cfg.get('host') or 'localhost')
        if ':' in host and not host.startswith('['):host=f'[{host}]'
        base=split_http_url(str(cfg.get('baseUrl') or f'{effective_scheme}://{host}:{cfg.get("port") or (443 if effective_scheme=="https" else 80)}'))
        base_path=str(cfg.get('basePath') or '').strip('/')
        relative_path=parts.path.lstrip('/')
        path='/'+('/'.join(part for part in (base.path.strip('/'),base_path,relative_path) if part))
        if path != '/' and not base_path and not relative_path:path+='/'
        query='&'.join(part for part in (base.query,parts.query) if part)
        parts=base._replace(path=path,query=query,fragment=parts.fragment or base.fragment)
        url=urllib.parse.urlunsplit(parts)
    path_parameters = {name: value for name, value in object_value(cfg.get('pathParameters'), 'URI parameters').items()
                       if value is not None}
    path = parts.path
    for name, value in wire_parameters(cfg, 'path', path_parameters).items():
        style = next((p.get('style') for p in cfg.get('_restParameters', [])
                      if p.get('in') == 'path' and p.get('name') == name), None)
        path = path.replace('{' + name + '}', urllib.parse.quote(str(value), safe=';=,.' if style in ('matrix', 'label') else ''))
    if re.search(r'\{[^}]+\}', path):
        raise HTTPFault('Required URI parameter is missing', 'HTTP_CONFIGURATION', 400)
    if any(character in parts.netloc for character in '{}'):
        raise HTTPFault('URI parameters may only be used in the request path', 'HTTP_CONFIGURATION', 400)
    url = urllib.parse.urlunsplit(parts._replace(path=path))
    mapped_query = object_value(cfg.get('query'), 'Query parameters')
    url_query = multi_values(query_pairs(parts.query))
    if operation != 'websocket_exchange':
        secure_url(url,cfg)
    method='GET' if operation == 'sse_read' else str(cfg.get('method') or 'GET').upper()
    if method not in ('GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS','TRACE'):raise HTTPFault('Unsupported HTTP method','HTTP_CONFIGURATION',400)
    headers={str(k).lower():([wire_text(item) for item in v if item is not None] if isinstance(v,list) else wire_text(v)) for k,v in cfg['headers'].items() if v is not None}
    if boolean(cfg.get('propagateTraceContext')) and 'traceparent' not in headers:
        outbound_trace(headers)
    if cfg.get('accept'):headers.setdefault('accept',str(cfg['accept']))
    if cfg.get('contentType'):headers.setdefault('content-type',str(cfg['contentType']))
    # Check every item of a repeated header; str() of a list escapes CR/LF.
    if any(any(c in k+item for c in '\r\n\x00') for k,v in headers.items() for item in (v if isinstance(v,list) else [v])) or any(c in str(cfg.get('lastEventId') or '') for c in '\r\n\x00'):raise HTTPFault('HTTP headers cannot contain newlines','HTTP_CONFIGURATION',400)
    for value in headers.values():
        for item in value if isinstance(value,list) else [value]:
            try:header_bytes(item)
            except ValueError as error:raise HTTPFault(str(error),'HTTP_CONFIGURATION',400) from None
    if operation == 'websocket_exchange':
        from .http_streams import websocket_exchange
        query = httpx.QueryParams(parts.query).merge(mapped_query)
        events = websocket_exchange(cfg, urllib.parse.urlunsplit(parts._replace(path=path, query=str(query))), headers)
        return {'events':events,'eventCount':len(events)}
    if operation == 'sse_read':
        headers['accept'] = 'text/event-stream'
        if cfg.get('lastEventId'):
            headers['last-event-id'] = str(cfg['lastEventId'])
    accepted_status_ranges = success_status_ranges(cfg.get('successStatusCodes')) if operation != 'sse_read' else ()
    body=None if operation == 'sse_read' else cfg.get('body')
    mode=str(cfg.get('sendBodyMode') or 'ALWAYS').upper()
    if mode not in ('ALWAYS','AUTO','NEVER'):raise HTTPFault('Invalid send body mode','HTTP_CONFIGURATION',400)
    send_body=operation!='sse_read' and not (mode=='NEVER' or mode=='AUTO' and method in ('GET','HEAD','OPTIONS'))
    mime_envelope=cfg.get('_mimeEnvelope') if send_body else None
    if not send_body:body=None
    errors=validate_parameters(cfg,path_parameters,{**url_query, **mapped_query},headers,body)
    if errors:raise HTTPFault('; '.join(errors),'REST_VALIDATION',400)
    headers=wire_parameters(cfg,'header',headers)
    query_parameters = wire_parameters(cfg, 'query', mapped_query)
    query = httpx.QueryParams(parts.query).merge(query_parameters) if query_parameters else None
    reserved = reserved_query_keys(cfg, mapped_query)
    if reserved and query is not None:
        url = urllib.parse.urlunsplit(parts._replace(path=path, query=encode_reserved_query(query.multi_items(), reserved)))
        query = None
    request_type=str(headers.get('content-type') or '')
    if body is not None and cfg.get('_restRequestSchemas') and media_schema(cfg['_restRequestSchemas'],request_type)[0] is None:raise HTTPFault('Unsupported request content type','REST_UNSUPPORTED_MEDIA',415)
    schema=request_schema(cfg,request_type)
    if body is not None and boolean(cfg.get('validateRequest'),bool(cfg.get('openApiDocument'))) and schema is not None:
        if schema_errors(body,schema):raise HTTPFault('Request schema validation failed','REST_VALIDATION',400)
    media_type=request_type.split(';',1)[0].lower()
    inferred_type='form' if media_type=='application/x-www-form-urlencoded' else 'bytes' if isinstance(body,(bytes,bytearray,memoryview)) else 'text' if media_type.startswith('text/') or media_type.endswith(('/xml','+xml')) else 'json'
    body_type=str(cfg.get('bodyType') or inferred_type).lower()
    content_factory=None
    if mime_envelope is not None and boolean(cfg.get('streamRequest')):
        from .http_streams import multipart_stream
        content_factory,mime_type=multipart_stream(mime_envelope,int(number(cfg,'maxRequestBodyBytes',64*1024**2,1)),body,str(headers.get('content-type') or 'application/json'))
        raw=b'';headers['content-type']=mime_type
    elif mime_envelope is not None:
        try:raw,mime_type=mime_body(mime_envelope,int(number(cfg,'maxRequestBodyBytes',64*1024**2,1)),body,str(headers.get('content-type') or headers.get('Content-Type') or cfg.get('contentType') or 'application/json'))
        except (ValueError,TypeError,OSError) as error:raise HTTPFault(str(error),'HTTP_CONFIGURATION',400) from None
        headers={key:value for key,value in headers.items() if key.lower()!='content-type'};headers['content-type']=mime_type
    elif body is None:raw=b''
    elif multipart_contract(cfg, media_type) and body_type == 'json':
        try:
            raw, headers['content-type'] = multipart_form_bytes(cfg, body, int(number(cfg,'maxRequestBodyBytes',64*1024**2,1)))
        except (ValueError, TypeError) as error:
            raise HTTPFault(str(error),'REST_VALIDATION',400) from None
    elif body_type=='form':raw=urllib.parse.urlencode({key:[wire_text(item) for item in value] if isinstance(value,(list,tuple)) else wire_text(value) for key,value in object_value(body,'Form body').items()},doseq=True).encode();headers.setdefault('content-type','application/x-www-form-urlencoded')
    elif body_type=='file':
        source=Path(str(body)).expanduser()
        try:
            if not source.is_file():raise OSError()
            size=source.stat().st_size
        except OSError:
            raise HTTPFault('HTTP upload source must be a readable file','HTTP_CONFIGURATION',400) from None
        if size>number(cfg,'maxRequestBodyBytes',64*1024**2,1):raise HTTPFault('HTTP request body limit exceeded','HTTP_BAD_REQUEST',413)
        from .http_streams import file_chunks
        content_factory=lambda:file_chunks(source,int(number(cfg,'maxRequestBodyBytes',64*1024**2,1)))
        raw=b''
    elif isinstance(body,(bytes,bytearray,memoryview)):raw=bytes(body)
    elif body_type=='json':
        try:raw=dumps_exact(body,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
        except (ValueError,TypeError):raise HTTPFault('Request body is not valid JSON','HTTP_CONFIGURATION',400) from None
        headers.setdefault('content-type','application/json')
    else:
        try:raw=text_bytes(str(body),request_type,cfg.get('encoding'))
        except ValueError as error:raise HTTPFault(f'HTTP request body cannot be represented in the selected encoding: {error}','HTTP_CONFIGURATION',400) from None
    if len(raw)>number(cfg,'maxRequestBodyBytes',64*1024**2,1):raise HTTPFault('HTTP request body limit exceeded','HTTP_BAD_REQUEST',413)
    if boolean(cfg.get('compressRequest')) and (raw or content_factory) and 'content-encoding' not in headers:
        if content_factory:raise HTTPFault('Request compression needs a buffered request body','HTTP_CONFIGURATION',400)
        raw=gzip.compress(raw,mtime=0);headers['content-encoding']='gzip'
    scheme=str(cfg.get('authentication') or 'None').lower()
    use_shared_cache = boolean(cfg.get('sharedHttpCache'))
    cache_only = use_shared_cache and cache_only_request(headers)
    if cache_only and scheme != 'none':
        raise HTTPFault('No fresh cached response is available','HTTP_CACHE_MISS',504)
    client=client_for(cfg);auth=None
    if scheme in ('basic','digest'):
        if not cfg.get('username') or not cfg.get('password'):raise HTTPFault('Authentication credentials are required','HTTP_CONFIGURATION',400)
        auth=(NonPreemptiveBasic(str(cfg['username']),str(cfg['password'])) if boolean(cfg.get('nonPreemptiveAuthentication')) else httpx.BasicAuth(str(cfg['username']),str(cfg['password']))) if scheme=='basic' else httpx.DigestAuth(str(cfg['username']),str(cfg['password']))
    elif scheme in ('bearer','jwt','oauth2'):
        token=_oauth(cfg,client) if scheme=='oauth2' else jwt_token(cfg) if scheme=='jwt' else str(cfg.get('bearerToken') or '')
        if not token:raise HTTPFault('Bearer token is required','HTTP_CONFIGURATION',400)
        auth_field,auth_value = _session_header(cfg if scheme=='oauth2' else {},token)
        headers[auth_field]=auth_value
    elif scheme=='api key':url,query=apply_api_key(cfg,headers,url,query)
    elif scheme=='ntlm':
        from httpx_ntlm import HttpNtlmAuth
        auth=HttpNtlmAuth(str(cfg.get('username') or ''),str(cfg.get('password') or ''))
    elif scheme not in ('none','certificate','hmac','aws signature v4'):raise HTTPFault('Unsupported outbound authentication','HTTP_CONFIGURATION',400)
    if content_factory and auth is not None and getattr(auth,'requires_request_body',False):raise HTTPFault('Streaming uploads require authentication that does not buffer the request body; use preemptive Basic, Bearer, OAuth2, JWT, HMAC or certificates','HTTP_CONFIGURATION',400)
    if scheme=='certificate' and not (cfg.get('identityStoreFile') or cfg.get('certificateFile') or cfg.get('clientCertificateFile')):raise HTTPFault('Certificate authentication requires an identity','HTTP_CONFIGURATION',400)
    timeout=httpx.Timeout(connect=_seconds(cfg,'connectionTimeoutMs','connectTimeoutSeconds',30),read=_seconds(cfg,'socketTimeoutMs','timeoutSeconds',60),write=_seconds(cfg,'writeTimeoutMs','writeTimeoutSeconds',60),pool=_seconds(cfg,'poolTimeoutMs','poolTimeoutSeconds',30))
    if cfg.get('timeout') not in (None,''):timeout=httpx.Timeout(number(cfg,'timeout',30) or None,connect=timeout.connect)
    activity_limit=number(cfg,'activityTimeoutSeconds',180,1)
    if cfg.get('_remainingSeconds'):activity_limit=min(activity_limit,cfg['_remainingSeconds'])  # part of it was spent on another endpoint
    for phase in ('connect','read','write','pool'):
        value=getattr(timeout,phase)
        if value is None or value>activity_limit:setattr(timeout,phase,activity_limit)
    started=time.monotonic();maximum=int(number(cfg,'maxResponseBodyBytes',64*1024**2,1));retries=int(number(cfg,'retryCount',0,0,10))
    deadline=started+activity_limit
    # 401 means that the server refused the token and did not process the request: any method can be sent again.
    renew_once = scheme=='oauth2' and boolean(cfg.get('renewRejectedSession'),True)
    # A kept connection can close in the moment it is used again. Reading once more is safe; a write is not.
    # A server that breaks a new connection is reported at once.
    opened = []
    def note_connection(event, _info):
        if event == 'connection.connect_tcp.started': opened.append(True)
    reconnect_once = method in ('GET','HEAD','OPTIONS') and body is None
    # Per-route gates complement HTTPX's global connection limit.
    route=urllib.parse.urlsplit(url).netloc
    gate=_acquire_route(client,route,timeout.pool)
    circuit=None;failed=False
    try:
        attempt = 0
        for send_index in range(retries+1+int(renew_once)+int(reconnect_once)):
            received=False
            try:
                if time.monotonic()>=deadline:raise HTTPFault('HTTP activity timeout','HTTP_TIMEOUT',504)
                pairs=[(key,item if item.isascii() else header_bytes(item)) for key,value in headers.items() for item in (value if isinstance(value,list) else [value])]
                from .http_streams import ReplayStream
                content=ReplayStream(content_factory) if content_factory else raw if body is not None or mime_envelope is not None else None
                req=client.build_request(method,url,params=query,headers=pairs,content=content,timeout=timeout)
                req.extensions['mina_remaining']=max(0.001,deadline-time.monotonic())
                if reconnect_once:opened.clear();req.extensions['trace']=note_connection
                if not boolean(cfg.get('enableCookies')) and not any(key.lower()=='cookie' for key in headers):req.headers.pop('cookie',None)
                if scheme in ('hmac','aws signature v4'):
                    if boolean(cfg.get('followRedirects')):raise HTTPFault(('Signed HMAC' if scheme=='hmac' else 'AWS signed')+' requests cannot follow redirects','HTTP_CONFIGURATION',400)
                    stamp=str(int(time.time()));nonce=uuid.uuid4().hex;signing_body=raw
                    if content_factory:
                        from .http_listener import HashedBody
                        digest=hashlib.sha256()
                        for chunk in content_factory():digest.update(chunk)
                        signing_body=HashedBody(digest.hexdigest())
                if scheme=='aws signature v4':
                    # AWS canonicalizes a space as %20; the plus sign of form encoding would break the signature.
                    if b'+' in req.url.query:req.url=req.url.copy_with(query=req.url.query.replace(b'+',b'%20'))
                    req.headers.update(sign_aws(cfg,method,str(req.url),req.headers,signing_body.sha256 if hasattr(signing_body,'sha256') else hashlib.sha256(signing_body).hexdigest()))
                elif scheme=='hmac':
                    req.headers['X-MINA-Timestamp']=stamp;req.headers['X-MINA-Nonce']=nonce;req.headers['X-MINA-Key-Id']=str(cfg.get('hmacKeyId') or 'default');req.headers['Authorization']='HMAC '+hmac_signature(cfg,method,req.url.raw_path.decode('ascii'),signing_body,stamp,nonce)
                follow=boolean(cfg.get('followRedirects'))
                if follow:
                    protected=(scheme!='none' or boolean(cfg.get('enableCookies')) or bool(req.url.query) or content is not None
                               or any(key not in ('accept','content-type') for key in headers)
                               or any(cfg.get(key) for key in ('identityStoreFile','certificateFile','clientCertificateFile')))
                    req.extensions['mina_redirect_policy']=(_origin(req.url),protected,req.url.scheme)
                if str(cfg.get('requestEntityProcessing') or 'BUFFERED').upper()=='CHUNKED' and str(cfg.get('httpVersion') or '1.1')=='1.1' and content is not None:
                    req.headers.pop('content-length',None);req.headers['Transfer-Encoding']='chunked'
                temporary=None
                cache = None
                if use_shared_cache and operation != 'sse_read':
                    network = getattr(client, '_mina_network_fingerprint', None) or _fingerprint(cfg)
                    cache = shared_cache_request(cfg, req, network)
                cached = cached_http_response(cache, req)
                if cached is None and cache_only:
                    raise HTTPFault('No fresh cached response is available','HTTP_CACHE_MISS',504)
                if cached is None:
                    if send_index == 0:
                        circuit=circuit_enter(cfg,route)
                        if circuit is not None and circuit.ticket.probe:
                            retries = 0
                            renew_once = reconnect_once = False
                    elif circuit is not None and not circuit.allows_retry():
                        raise HTTPFault('HTTP circuit opened during retry', 'HTTP_CIRCUIT_OPEN', 503)
                    response=client.send(req,auth=auth,follow_redirects=follow,stream=True)
                else:
                    response=cached
                received=True
                try:
                    if response.status_code == 401 and scheme == 'oauth2':
                        # Force renewal without discarding the refresh token or a newer concurrent token.
                        key = _oauth_key(cfg)
                        with _oauth_lock(key):
                            rejected = _TOKENS.get(key)
                            if rejected and rejected[0] == token:
                                _TOKENS[key] = (token, 0, rejected[2])
                        # A redirect was answered by a server that did accept the write. Without a grant
                        # that can be repeated there is no new token: report the 401 itself.
                        repeatable = method in ('GET','HEAD') or not response.history and bool(
                            (rejected and rejected[2]) or str(cfg.get('oauthGrantType') or 'client_credentials') in ('client_credentials','password'))
                        if renew_once and repeatable and attempt <= retries:
                            renew_once = False
                            response.close()
                            token = _oauth(cfg,client)
                            headers[auth_field] = _session_header(cfg,token)[1]
                            continue
                    if operation == 'sse_read':
                        from .http_streams import read_sse
                        if response.status_code >= 400:
                            raise http_status_fault(response.status_code, response.headers)
                        if response.status_code != 200 or response.headers.get('content-type','').split(';',1)[0].strip().lower() != 'text/event-stream':
                            raise HTTPFault('Endpoint did not return a successful SSE stream','HTTP_BAD_RESPONSE',502)
                        events = read_sse(response, int(number(cfg,'maxEvents',1,1,1000)), maximum, deadline)
                        failed = False
                        return {'statusCode':200,'events':events,'eventCount':len(events)}
                    if method not in ('GET','HEAD','OPTIONS','TRACE') and response.status_code < 400:
                        invalidate_shared_cache(cfg, req)
                    if attempt<retries and retryable(cfg,method,headers,response.status_code):
                        delay=retry_delay(cfg,attempt,response)
                        if delay is not None:
                            response.close()
                            if time.monotonic()+delay>=deadline:raise HTTPFault('HTTP retry exceeds activity timeout','HTTP_TIMEOUT',504)
                            attempt += 1
                            time.sleep(delay)
                            continue
                    accepted = any(start <= response.status_code <= end for start, end in accepted_status_ranges)
                    if boolean(cfg.get('raiseForStatus'), True) and not accepted:
                        raise http_status_fault(response.status_code, response.headers)
                    if cfg.get('_sentRequest') is not None:cfg['_sentRequest']['url']=str(response.url if cached is None else req.url)
                    has_body=method!='HEAD' and response.status_code not in (204,205,304)
                    destination=cfg.get('responseFile') if has_body else None
                    temporary=None;sink=None
                    if destination:
                        if response.status_code == 206 and 'range' not in req.headers:
                            raise HTTPFault('HTTP provider returned partial content without a Range request','HTTP_BAD_RESPONSE',502)
                        if cfg.get('responseSchema') or cfg.get('_restResponseSchemas'):raise HTTPFault('File download mode cannot bypass configured response schemas','HTTP_CONFIGURATION',400)
                        target=Path(destination).expanduser()
                        if target.exists() and not boolean(cfg.get('overwriteResponseFile')):raise HTTPFault('Response file already exists','HTTP_CONFIGURATION',400)
                        try:
                            sink=tempfile.NamedTemporaryFile(prefix='.mina-download-',dir=target.parent,delete=False)
                            temporary=Path(sink.name)
                        except OSError:
                            raise HTTPFault('HTTP download destination directory is unavailable','HTTP_CONFIGURATION',400) from None
                    chunks=[];size=0
                    try:
                        for chunk in response.iter_bytes(chunk_size=int(number(cfg,'responseBufferSize',65536,1024,1024**2))) if has_body else ():
                            size+=len(chunk)
                            if size>maximum:raise HTTPFault('HTTP response body limit exceeded','HTTP_BAD_RESPONSE',502)
                            if time.monotonic()>deadline:raise HTTPFault('HTTP activity timeout','HTTP_TIMEOUT',504)
                            if sink:
                                try:sink.write(chunk)
                                except OSError:raise HTTPFault('HTTP download could not write to disk','HTTP_FILE_IO',500) from None
                            else:chunks.append(chunk)
                    except BaseException:
                        if sink:sink.close();temporary.unlink(missing_ok=True)
                        raise
                    finally:
                        if sink:sink.close()
                    data=b''.join(chunks);text=decode_received(data,response_encoding(response,data))
                    actual_media = response.headers.get('content-type', '')
                    response_type=actual_media.split(';',1)[0].strip().lower()
                    value=text
                    if str(cfg.get('responseBodyMode') or '')!='binary' and (not response_type or response_type.endswith(('/json','+json'))):
                        try:value=parse_json(text.removeprefix('\ufeff'))
                        except ValueError:
                            if data and response_type:raise HTTPFault('Invalid JSON response body','HTTP_BAD_RESPONSE',502) from None
                    if str(cfg.get('responseBodyMode') or '')=='binary' or response_type=='application/octet-stream':value=data
                    attachments=None
                    if operation=='request_reply' and response_type=='multipart/related' and data:
                        try:value,attachments=soap_multipart(actual_media,data)
                        except ValueError as error:raise HTTPFault(str(error),'HTTP_BAD_RESPONSE',502) from None
                    schema=response_schema(cfg,response.status_code,actual_media)
                    if has_body and boolean(cfg.get('validateResponse'),bool(cfg.get('openApiDocument'))) and response_content(cfg,response.status_code) and media_schema(response_content(cfg,response.status_code),actual_media)[0] is None:raise HTTPFault('Undeclared response content type','REST_VALIDATION',502)
                    if has_body and boolean(cfg.get('validateResponse'),bool(cfg.get('openApiDocument'))) and schema is not None and schema_errors(value,schema):raise HTTPFault('Response schema validation failed','REST_VALIDATION',502)
                    if temporary:
                        try:
                            if boolean(cfg.get('overwriteResponseFile')):temporary.replace(target)
                            elif os.name == 'nt':temporary.rename(target)
                            else:os.link(temporary,target)
                        except FileExistsError:
                            raise HTTPFault('Response file already exists','HTTP_CONFIGURATION',400) from None
                        except OSError:
                            raise HTTPFault('HTTP download could not publish the destination file','HTTP_FILE_IO',500) from None
                        value={'fileName':str(target),'size':size}
                    result={'statusCode':response.status_code,'headers':{key:response.headers.get_list(key) if len(response.headers.get_list(key))>1 else val for key,val in response.headers.items()},'body':value,'elapsedMs':round((time.monotonic()-started)*1000),'httpVersion':response.http_version}
                    if attachments is not None:result['attachments']=attachments
                    if cfg.get('_structuredRequest') or cfg.get('requestModel')=='tree':
                        try:tree=response_tree(response,None if destination else data,has_body=has_body)
                        except (ValueError,LookupError) as error:raise HTTPFault(str(error),'HTTP_BAD_RESPONSE',502) from None
                        tree['body']=value;result['RestOutputResponse']=tree
                    failed=response.status_code>=500
                    if cached is None:
                        store_http_response(cache, response, data)
                    return result
                finally:
                    response.close()
                    if temporary:temporary.unlink(missing_ok=True)
            except (httpx.ConnectError,httpx.ConnectTimeout) as error:
                fault=HTTPFault('HTTP connection failed'+_connection_detail(url,error),'HTTP_CONNECTIVITY',502)
                # After a redirect the first host did receive the request: only a repeatable one is sent again.
                redirected=follow and (error._request is None or error._request.url!=req.url)
                repeatable=method in ('GET','HEAD','OPTIONS','PUT','DELETE') or str(headers.get('idempotency-key') or '').strip() or boolean(cfg.get('retryNonIdempotent'))
                if redirected and (attempt>=retries or not repeatable):raise fault from None
                if attempt>=retries:raise _not_sent(fault) from None
                delay=retry_delay(cfg,attempt)
                attempt += 1
                if time.monotonic()+delay>=deadline:raise HTTPFault('HTTP retry exceeds activity timeout','HTTP_TIMEOUT',504)
                time.sleep(delay)
            except (httpx.RemoteProtocolError,httpx.ReadError,httpx.WriteError) as error:
                if received or opened or not reconnect_once or time.monotonic()>=deadline:
                    raise HTTPFault('HTTP transport failed'+_connection_detail(url,error),'HTTP_CONNECTIVITY',502) from None
                reconnect_once = False
            except httpx.PoolTimeout:raise _local_limit(HTTPFault('HTTP pool timeout','HTTP_TIMEOUT',504)) from None
            except httpx.TimeoutException:raise HTTPFault('HTTP request timed out','HTTP_TIMEOUT',504) from None
            except httpx.LocalProtocolError:raise HTTPFault('The HTTP request cannot be sent; check its header names and values','HTTP_CONFIGURATION',400) from None
            except httpx.DecodingError:raise HTTPFault('HTTP response content encoding could not be decoded','HTTP_BAD_RESPONSE',502) from None
            except httpx.HTTPError as error:raise HTTPFault('HTTP transport failed'+_connection_detail(url,error),'HTTP_CONNECTIVITY',502) from None
            finally:
                if 'content' in locals() and hasattr(content,'close'):content.close()
    except HTTPFault as error:
        failed=error.status>=500;raise
    finally:
        try:circuit_result(cfg,circuit,failed)
        finally:_release_route(client,route,gate)

def claim_once(cfg,identity,nonce,window):
    """Accept a nonce once within a time window, across replicas with a Redis policy store."""
    if str(cfg.get('policyStore') or 'memory')=='redis':
        from .http_policy import claim_nonce
        if not claim_nonce({**cfg,'hmacSecret':identity},nonce,window):raise HTTPFault('Authentication failed')
        return
    with _SECURITY_LOCK:
        now=time.time()
        # Expire through a deadline heap: sweeping every nonce on every
        # request held _SECURITY_LOCK for milliseconds per HMAC request.
        if len(_NONCE_EXPIRY)>2*len(_NONCES)+1024:
            _NONCE_EXPIRY[:]=[(deadline,key) for key,deadline in _NONCES.items()];heapq.heapify(_NONCE_EXPIRY)
        while _NONCE_EXPIRY and _NONCE_EXPIRY[0][0]<now:
            _,key=heapq.heappop(_NONCE_EXPIRY)
            if _NONCES.get(key,now)<now:del _NONCES[key]
        key=hashlib.sha256((identity+nonce).encode()).hexdigest()
        if key in _NONCES:
            if _NONCES[key]>=now:raise HTTPFault('Authentication failed')
            del _NONCES[key]
        if len(_NONCES)>=100000:raise HTTPFault('Authentication capacity exceeded','HTTP_SECURITY',503)
        _NONCES[key]=now+window;heapq.heappush(_NONCE_EXPIRY,(now+window,key))

def _same_secret(supplied,expected):
    """Constant-time text comparison. ``hmac.compare_digest`` raises TypeError for
    non-ASCII ``str``, which turned a caller's non-ASCII credential into HTTP 500."""
    return hmac.compare_digest(str(supplied).encode('utf-8','surrogatepass'),str(expected).encode('utf-8','surrogatepass'))

def _bearer(authorization):
    """The token of a Bearer credential; the scheme name is case-insensitive (RFC 9110)."""
    scheme,_,token=authorization.partition(' ')
    if scheme.lower()!='bearer' or not token:raise HTTPFault('Authentication failed')
    return token

def _basic(headers):
    try:
        kind,value=headers.get('authorization','').split(' ',1)
        if kind.lower()!='basic':raise ValueError()
        username,password=base64.b64decode(value,validate=True).decode().split(':',1)
        if not username or not password:raise ValueError()
        return username,password
    except Exception:raise HTTPFault('Authentication failed') from None

def ldap_authenticate(cfg,username,password):
    import ldap3
    from .ldap_tls import ldap_tls
    if not username or not password:raise HTTPFault('Authentication failed')
    url=urllib.parse.urlsplit(str(cfg.get('ldapUrl') or ''))
    if url.scheme not in ('ldap','ldaps') or not url.hostname:raise HTTPFault('LDAP URL must use ldap or ldaps','HTTP_CONFIGURATION',400)
    if url.scheme=='ldap' and not boolean(cfg.get('ldapStartTls'),True):raise HTTPFault('LDAP requires LDAPS or StartTLS','HTTP_CONFIGURATION',400)
    tls=ldap_tls(url.hostname,validate=ssl.CERT_REQUIRED,ca_certs_file=cfg.get('ldapCaFile') or None,version=ssl.PROTOCOL_TLS_CLIENT)
    server=ldap3.Server(url.hostname,port=url.port or (636 if url.scheme=='ldaps' else 389),use_ssl=url.scheme=='ldaps',tls=tls,connect_timeout=number(cfg,'ldapTimeoutSeconds',10,1,60))
    connections=[]
    def connect(user,pwd):
        conn=ldap3.Connection(server,user=user,password=pwd,receive_timeout=int(number(cfg,'ldapTimeoutSeconds',10,1,60)),raise_exceptions=True);connections.append(conn);conn.open()
        if url.scheme=='ldap' and not conn.start_tls():raise HTTPFault('Authentication failed')
        if not conn.bind():raise HTTPFault('Authentication failed')
        return conn
    try:
        if cfg.get('ldapUserDnTemplate'):
            from ldap3.utils.dn import escape_rdn
            dn=str(cfg['ldapUserDnTemplate']).replace('{username}',escape_rdn(username))
        else:
            from ldap3.utils.conv import escape_filter_chars
            if not cfg.get('ldapBindDn') or not cfg.get('ldapBindPassword') or not cfg.get('ldapBaseDn'):raise HTTPFault('LDAP search requires bind DN, password and base DN','HTTP_CONFIGURATION',400)
            service=connect(cfg['ldapBindDn'],cfg['ldapBindPassword']);query=str(cfg.get('ldapSearchFilter') or '(uid={username})').replace('{username}',escape_filter_chars(username))
            service.search(cfg['ldapBaseDn'],query,attributes=['memberOf'],size_limit=2)
            if len(service.entries)!=1:raise HTTPFault('Authentication failed')
            dn=service.entries[0].entry_dn
            if cfg.get('ldapRequiredGroup') and str(cfg['ldapRequiredGroup']) not in list(service.entries[0].memberOf.values):raise HTTPFault('Authentication failed')
        user_connection=connect(dn,password)
        if cfg.get('ldapRequiredGroup') and cfg.get('ldapUserDnTemplate'):
            user_connection.search(dn,'(objectClass=*)',search_scope=ldap3.BASE,attributes=['memberOf'],size_limit=1)
            if len(user_connection.entries)!=1 or str(cfg['ldapRequiredGroup']) not in list(user_connection.entries[0].memberOf.values):raise HTTPFault('Authentication failed')
        return {'subject':username}
    except HTTPFault:raise
    except Exception:raise HTTPFault('Authentication failed') from None
    finally:
        for conn in connections:
            try:conn.unbind()
            except Exception:pass

def authorize(cfg,method,target,headers,body=b'',peer_verified=False):
    headers={str(k).lower():str(v) for k,v in headers.items()};scheme=str(cfg.get('authentication') or 'None').lower()
    if scheme=='none':return {}
    if scheme in ('basic','ldap'):
        user,pwd=_basic(headers)
        if scheme=='ldap':return ldap_authenticate(cfg,user,pwd)
        if not cfg.get('username') or not cfg.get('password') or not _same_secret(user,str(cfg['username'])) or not _same_secret(pwd,str(cfg['password'])):raise HTTPFault('Authentication failed')
        return {'subject':user}
    if scheme=='certificate':
        if not peer_verified:raise HTTPFault('Verified mutual TLS is required')
        return {'certificateVerified':True}
    if scheme=='api key':
        supplied=supplied_api_keys(cfg,target,headers)
        if len(supplied)!=1 or not _same_secret(supplied[0],api_key(cfg)[2]):raise HTTPFault('Authentication failed')
        return {}
    authorization=headers.get('authorization','')
    if scheme=='bearer':
        token=str(cfg.get('bearerToken') or '')
        if not token or not _same_secret(_bearer(authorization),token):raise HTTPFault('Authentication failed')
        return {}
    if scheme=='jwt':
        import jwt
        token=_bearer(authorization)
        alg=str(cfg.get('jwtAlgorithm') or 'HS256')
        if alg not in ('HS256','HS384','HS512','RS256','RS384','RS512','ES256','ES384'):raise HTTPFault('Unsupported JWT algorithm','HTTP_CONFIGURATION',400)
        if cfg.get('jwtJwksUrl'):
            from .http_policy import jwks_key
            key=jwks_key(cfg,token)
        else:key=_jwt_key(cfg)
        if not key:raise HTTPFault('JWT verification key is required','HTTP_CONFIGURATION',400)
        try:claims=jwt.decode(token,key,algorithms=[alg],issuer=cfg.get('jwtIssuer') or None,audience=cfg.get('jwtAudience') or None,leeway=number(cfg,'jwtClockSkewSeconds',30,0,300),options={'require':['exp'],'verify_aud':bool(cfg.get('jwtAudience'))})
        except Exception:raise HTTPFault('Authentication failed') from None
        required=set(str(cfg.get('jwtRequiredScopes') or '').replace(',',' ').split())
        if required:
            granted=claims.get('scope',claims.get('scp')) or ''
            if not required.issubset(map(str,granted) if isinstance(granted,list) else str(granted).split()):raise HTTPFault('The token does not have the required scope','HTTP_SECURITY',403)
        return claims
    if scheme=='oauth2':
        endpoint=secure_url(str(cfg.get('oauthIntrospectionUrl') or ''),{**cfg,'confidentiality':True})
        token=_bearer(authorization)
        try:
            data = {'token': token}
            auth = oauth_client_auth(cfg, endpoint, data)
            response=client_for(cfg).post(endpoint,data=data,auth=auth,timeout=number(cfg,'oauthTimeoutSeconds',30,1,300),follow_redirects=False);response.raise_for_status();claims=response.json()
            if claims.get('active') is not True or claims.get('exp') is not None and (not math.isfinite(float(claims['exp'])) or float(claims['exp'])<=time.time()):raise ValueError()
            scopes=set(str(claims.get('scope') or '').split())
            if not set(str(cfg.get('oauthRequiredScopes') or '').split()).issubset(scopes):raise ValueError()
            return claims
        except Exception:raise HTTPFault('Authentication failed') from None
    if scheme=='hmac':
        stamp=headers.get('x-mina-timestamp','');nonce=headers.get('x-mina-nonce','');window=number(cfg,'hmacClockSkewSeconds',300,1,3600)
        try:valid=abs(time.time()-int(stamp))<=window
        except ValueError:valid=False
        if not valid or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}',nonce) or headers.get('x-mina-key-id')!=str(cfg.get('hmacKeyId') or 'default'):raise HTTPFault('Authentication failed')
        expected='HMAC '+hmac_signature(cfg,method,target,body,stamp,nonce)
        if not _same_secret(authorization,expected):raise HTTPFault('Authentication failed')
        claim_once(cfg,str(cfg.get('hmacSecret')),nonce,2*window)
        return {'keyId':cfg.get('hmacKeyId') or 'default'}
    raise HTTPFault('Unsupported inbound authentication','HTTP_CONFIGURATION',400)
