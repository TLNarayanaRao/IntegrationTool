"""Protocol handling for dedicated listeners; shared by Studio and archives."""
from __future__ import annotations
import asyncio, base64, gzip, hashlib, ipaddress, json, os, re, stat, tempfile, urllib.parse
from decimal import Decimal
from pathlib import Path
from http import HTTPStatus
from xml.etree import ElementTree
from .http_contracts import (response_schema, schema_errors, request_schema, media_schema, response_content,
                             parse_json, hosted_response_content, media_family, media_name, negotiate_media,
                             negotiates_hosted_response)
from .http_messages import multi_values, soap_fault_envelope, soap_multipart, xml_encoding
from .http_security import api_key
from .json_exact import dumps_exact
from .http_policy import client_address, cors_headers, rate_limit, read_precondition_status, trace_context, trace_headers
from .openapi_xml import mapped_response_xml
from .api_consumer_policy import admit as admit_api_request
from .text_safety import decode_received, element_tree, header_bytes, header_text, percent_decoded, query_pairs, received_text, text_bytes
from .rest_contract import authorize_contract, decode_multipart_form, multipart_contract, validate_parameters,typed_form_body

class HashedBody:
    def __init__(self,digest):self.sha256=digest


def _response_json(value, media=''):
    # Decimal values are written as exact JSON numbers (never rounded through
    # a float), the same encoding the Studio HTTP receiver uses.
    return text_bytes(dumps_exact(value, ensure_ascii=False, allow_nan=False), media)


def decompressed(cfg, headers, raw):
    """Undo gzip or deflate Content-Encoding, within the body size limit."""
    import zlib
    from .http_transport import HTTPFault, number
    codings = [item.strip().lower() for item in str(headers.get('content-encoding') or '').split(',') if item.strip().lower() not in ('', 'identity')]
    if not codings or not raw:
        return raw
    if len(codings) > 1 or codings[0] not in ('gzip', 'x-gzip', 'deflate'):
        error = HTTPFault('Unsupported request content encoding', 'REST_UNSUPPORTED_MEDIA', 415)
        error.headers = {'Accept-Encoding': 'gzip, deflate'}
        raise error
    limit = int(number(cfg, 'maxRequestBodyBytes', 64 * 1024 ** 2, 1))
    result, data = b'', raw
    try:
        while data:  # gzip allows several members
            decoder = zlib.decompressobj(31 if codings[0] != 'deflate' else 15 if data[0] & 15 == 8 and (data[0] * 256 + (data[1] if len(data) > 1 else 0)) % 31 == 0 else -15)
            result += decoder.decompress(data, limit + 1 - len(result))
            if len(result) > limit:
                raise HTTPFault('Request body too large', 'HTTP_BAD_REQUEST', 413)
            if not decoder.eof:
                raise zlib.error('incomplete')
            data = decoder.unused_data.lstrip(b'\0')
    except zlib.error:
        raise HTTPFault('Invalid compressed request body', 'HTTP_BAD_REQUEST', 400) from None
    return result


def accepts_gzip(value):
    """Whether Accept-Encoding allows gzip."""
    weights = {}
    for item in (', '.join(value) if isinstance(value, list) else str(value or '')).lower().split(','):
        name, *parameters = [part.strip() for part in item.split(';')]
        try:
            weights[name] = float(next((part[2:] for part in parameters if part.startswith('q=')), 1))
        except ValueError:
            weights[name] = 0
    return weights.get('gzip', weights.get('x-gzip', weights.get('*', 0))) > 0


COMPRESSIBLE = re.compile(r'text/|application/(?:.*\+)?(?:json|xml)$|application/(?:javascript|x-ndjson|graphql|yaml)$|image/svg\+xml$')


def soap_input(cfg, headers, raw, text):
    """Documented SOAP Service outputs: the envelope, the called operation and MTOM attachments."""
    from .http_security import check_ws_security
    from .soap_contract import inbound
    from .http_transport import HTTPFault
    media = str(headers.get('content-type') or '')
    result = {'envelope': text}
    if media.split(';', 1)[0].strip().lower() == 'multipart/related' and raw:
        try:
            result['envelope'], result['attachments'] = soap_multipart(media, raw)
        except ValueError as error:
            raise HTTPFault(str(error), 'HTTP_BAD_REQUEST', 400) from None
    result['envelope'], user = check_ws_security(cfg, result['envelope'])
    result['operation'] = inbound(cfg, result['envelope'], headers)
    if user is not None:  # never hand the password to the flow
        result.update(body=result['envelope'], auth={'subject': user})
    return result


def wsdl_requested(method, query_string):
    return method in ('GET', 'HEAD') and any(name.lower() == 'wsdl' for name, _ in urllib.parse.parse_qsl(query_string, keep_blank_values=True))


def wsdl_document(cfg):
    """WSDL bytes and media type of a SOAP service, from its text or its file."""
    from .http_transport import HTTPFault
    source = str(cfg.get('wsdl') or '').strip()
    text = cfg.get('wsdlContent') or (source if source.startswith('<') else '')
    if text:
        return str(text).encode(), 'text/xml; charset=utf-8'
    try:
        if source:
            return Path(source).expanduser().read_bytes(), 'text/xml'
    except (OSError, ValueError):
        pass
    raise HTTPFault('WSDL is not configured for this SOAP service', 'HTTP_NOT_FOUND', 404)


def error_response(cfg, status, message, request_media=''):
    if cfg.get('operation') == 'service':
        soap12 = str(request_media).split(';', 1)[0].strip().lower() == 'application/soap+xml'
        return (soap_fault_envelope(message, soap12, status < 500),
                'application/soap+xml; charset=utf-8' if soap12 else 'text/xml; charset=utf-8')
    if cfg.get('httpErrorFormat') != 'problem':
        return json.dumps({'error': message}).encode(), 'application/json'
    title = HTTPStatus(status).phrase if status in HTTPStatus._value2member_map_ else 'HTTP error'
    detail = title if status >= 500 else message
    return json.dumps({'type': 'about:blank', 'title': title, 'status': status, 'detail': detail}).encode(), 'application/problem+json'


def wire_status_line(response,scope):
    """Apply only transport-advertised capabilities, before committing bytes."""
    from .http_messages import response_message
    from .http_transport import HTTPFault
    supplied=response.get('statusLine')
    if supplied is None:return {}
    try:
        line=response_message({'statusCode':response.get('statusCode',200),'HTTPHeaders':{'StatusLine':supplied}}).get('statusLine',{})
    except (ValueError,TypeError) as error:raise HTTPFault(str(error),'HTTP_RESPONSE',500) from None
    capability=scope.get('extensions',{}).get('mina.http.response.status_line',{})
    version=line.get('httpVersion','').removeprefix('HTTP/')
    version={'2.0':'2','3.0':'3'}.get(version,version)
    actual=scope.get('http_version','1.1')
    if version=='1.0' and version not in capability.get('versions',[]):
        raise HTTPFault('StatusLine.httpVersion HTTP/1.0 requires the native HTTP/1 listener','HTTP_RESPONSE',500)
    if version and version not in capability.get('versions',[]) and version!=actual:
        raise HTTPFault(f'StatusLine.httpVersion HTTP/{version} is unsupported on this HTTP/{actual} connection; protocol switching requires a separately configured listener','HTTP_RESPONSE',500)
    phrase=line.get('reasonPhrase')
    if phrase is not None and not capability.get('reason_phrase') and (phrase or actual not in ('2','3')):
        raise HTTPFault(f'StatusLine.reasonPhrase is unsupported on this HTTP/{actual} transport; omit it or use the native HTTP/1 listener','HTTP_RESPONSE',500)
    if version:line['httpVersion']='HTTP/'+version
    return line


def requested_byte_range(headers, response_headers, size):
    """Return byte offsets, None for a full response, or an empty tuple for 416."""
    value = headers.get('range')
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'bytes=([0-9]{0,20})-([0-9]{0,20})', value.strip(), re.IGNORECASE)
    if not match or not any(match.groups()):
        return None
    validator = headers.get('if-range')
    if validator is not None:
        etag = response_headers.get('etag')
        if not isinstance(validator, str) or not re.fullmatch(r'"[^"\s]*"', validator) or validator != etag:
            return None
    first, last = match.groups()
    if not first:
        suffix = int(last)
        return (max(0, size - suffix), size - 1) if size and suffix else ()
    start = int(first)
    end = int(last) if last else size - 1
    if last and end < start:
        return None
    return (start, min(end, size - 1)) if start < size else ()


def mapped_xml_response(value, schema):
    """Render a mapped body whose top-level key names a global XSD element."""
    if not isinstance(value, dict) or len(value) != 1 or not isinstance(schema, str) or not schema.lstrip().startswith('<'):
        return None
    from .data_formats import DataFormats, render_xsd_value, xsd_shape
    from .faults import MinaFault
    from .http_transport import HTTPFault
    schema_namespace = '{http://www.w3.org/2001/XMLSchema}'
    try:
        document = ElementTree.fromstring(DataFormats.safe_xml(schema))
        if document.tag != schema_namespace + 'schema':
            return None
        name, payload = next(iter(value.items()))
        if not any(element.get('name') == name for element in document.findall(schema_namespace + 'element')):
            return None
        shape = xsd_shape(schema, name)
        # Match the XML Render activity's ordering, qualified fields, and attributes.
        return render_xsd_value(shape, payload, default_namespace=document.get('elementFormDefault') == 'qualified')
    except (ElementTree.ParseError, MinaFault, ValueError, TypeError) as error:
        raise HTTPFault('Mapped XML response could not be rendered', 'HTTP_RESPONSE', 500) from error

async def handle_request(app,scope,receive,send):
    state={}
    try:await _handle_request(app,scope,receive,send,state)
    finally:
        if state.get('acquired'):app.gate.release()
        if state.get('admitted'):app.queued-=1
        if state.get('response_file'):state['response_file'].close()
        if state.get('upload'):
            state['upload'].close();Path(state['upload'].name).unlink(missing_ok=True)

async def _handle_request(app,scope,receive,send,state):
    from .http_transport import HTTPFault, authorize, boolean, number
    acquired=False;upload=None;stream_path=None;cors={};extra={};response_headers={};method=scope['method'];status=500;body=b''
    stream_offset=0
    api_grant=None
    pairs=[(k.decode('latin1').lower(),header_text(v)) for k,v in scope.get('headers',[])]
    headers=multi_values(pairs)
    try:
        if any(isinstance(headers.get(key),list) for key in ('authorization','host','content-type','content-length','origin')):
            raise HTTPFault('Ambiguous HTTP headers','HTTP_BAD_REQUEST',400)
        if isinstance(headers.get('cookie'),list):headers['cookie']='; '.join(headers['cookie'])
        matches=[]
        matched_shape = None
        # ASGI decodes %2F in scope['path']. Match on the raw segments so an
        # encoded slash stays inside one URI parameter instead of adding a segment.
        match_path=scope['path']
        raw_path=scope.get('raw_path');encoded_slash=False
        if '\ufffd' in match_path and isinstance(raw_path,bytes):
            # %E9 from an old client is é. The server decoded it as broken UTF-8.
            match_path=percent_decoded(raw_path.split(b'?',1)[0].decode('latin1'))
            scope={**scope,'path':match_path}
        if isinstance(raw_path,bytes) and b'%2f' in raw_path.lower():
            try:segments=[percent_decoded(segment) for segment in raw_path.split(b'?',1)[0].decode('ascii').split('/')]
            except UnicodeDecodeError:segments=None
            if segments is not None and '/'.join(segments)==scope['path'] and not any('\x00' in segment for segment in segments):
                match_path='/'.join(segment.replace('/','\x00') for segment in segments);encoded_slash=True
        for pattern,names,shape,metadata,cfg,methods in app.compiled:
            if matched_shape is not None and shape != matched_shape:
                continue
            match=pattern.fullmatch(match_path)
            if match:
                matched_shape = shape
                matches.append((metadata,cfg,{name:value.replace('\x00','/') if encoded_slash else value for name,value in zip(names,match.groups())},methods))
        if not matches:raise HTTPFault('No matching listener','HTTP_NOT_FOUND',404)
        allowed_methods=set().union(*(match[3] for match in matches));allowed_methods.add('OPTIONS')
        if 'GET' in allowed_methods:allowed_methods.add('HEAD')
        requested=headers.get('access-control-request-method') if method=='OPTIONS' else None
        selected=next((item for item in matches if (requested or method) in item[3]),None)
        if (requested or method)=='HEAD' and selected is None:
            selected=next((item for item in matches if 'GET' in item[3]),None)
        wsdl=None
        if wsdl_requested(method,scope.get('query_string',b'').decode('latin1')):
            wsdl=next((item for item in matches if item[1].get('operation')=='service'),None)
            selected=wsdl or selected
        if selected is None and method!='OPTIONS':
            extra['Allow']=', '.join(sorted(allowed_methods));raise HTTPFault('Method not allowed','HTTP_METHOD_NOT_ALLOWED',405)
        metadata,cfg,parameters,methods=selected or matches[0]
        cors=cors_headers(cfg,headers,allowed_methods,preflight=bool(requested))
        if sum(len(k)+len(v)+4 for k,v in scope.get('headers',[]))>number(cfg,'maxHeaderBytes',65536,1024):raise HTTPFault('HTTP headers too large','HTTP_BAD_REQUEST',431)
        allowed=str(cfg.get('allowedIps') or '').replace(',',' ').split()
        remote=client_address(cfg,(scope.get('client') or ('',0))[0],headers)
        if allowed:
            try:permitted=any(ipaddress.ip_address(remote) in ipaddress.ip_network(item,strict=False) for item in allowed)
            except ValueError:permitted=False
            if not permitted:raise HTTPFault('Access denied','HTTP_SECURITY',403)
        rate_limit(cfg,remote)
        if method=='OPTIONS' and (requested or selected is None):
            response_headers={'Allow':', '.join(sorted(allowed_methods)),**cors}
            await send({'type':'http.response.start','status':204,'headers':encoded_headers(response_headers)})
            await send({'type':'http.response.body','body':b''});return
        # Consumer API keys, plans and lifecycle; None (no change) without an API policy file.
        api_grant=admit_api_request(cfg,method,headers,pairs)
        # Reserve bounded admission capacity before yielding to the event loop.
        capacity=int(number(app.connection,'maximumQtpThreads',75,1,10000))+int(number(app.connection,'maxQueueSize',100,0,100000))
        if app.queued>=capacity:
            error=HTTPFault('HTTP execution queue is full','HTTP_CAPACITY',503);error.headers={'Retry-After':'1'};raise error
        app.queued+=1;state['admitted']=True
        await asyncio.wait_for(app.gate.acquire(),number(cfg,'queueTimeoutMs',30000,1)/1000);acquired=True;state['acquired']=True
        file_mode=str(cfg.get('requestBodyMode') or 'memory')=='file'
        if file_mode:
            if not cfg.get('uploadDirectory'):raise HTTPFault('Upload directory is required for file-backed requests','HTTP_CONFIGURATION',400)
            if cfg.get('requestSchema') is not None and boolean(cfg.get('validateRequest'),bool(cfg.get('openApiDocument'))):raise HTTPFault('Use buffered mode for schema-validated request bodies','HTTP_CONFIGURATION',400)
            upload=tempfile.NamedTemporaryFile(prefix='mina-upload-',dir=Path(cfg['uploadDirectory']).expanduser(),delete=False)
            state['upload']=upload
        chunks=[];size=0;digest=hashlib.sha256()
        while True:
            event=await asyncio.wait_for(receive(),number(cfg,'readTimeoutMs',30000,1)/1000)
            if event['type']=='http.disconnect':return
            chunk=event.get('body',b'');size+=len(chunk)
            if size>number(cfg,'maxRequestBodyBytes',64*1024**2,1):raise HTTPFault('Request body too large','HTTP_BAD_REQUEST',413)
            digest.update(chunk)
            if upload:await asyncio.to_thread(upload.write,chunk)
            else:chunks.append(chunk)
            if not event.get('more_body'):break
        raw=b''.join(chunks)
        if upload:upload.close()
        target=(scope.get('raw_path') or scope['path'].encode()).decode('ascii','backslashreplace')+('?' + scope['query_string'].decode('ascii','backslashreplace') if scope.get('query_string') else '')
        claims = {}
        if str(cfg.get('authentication') or 'none').lower() != 'none':
            claims=await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(app.executor,lambda:authorize(cfg,method,target,headers,HashedBody(digest.hexdigest()) if upload else raw,app.verified_mtls)),number(cfg,'activityTimeoutSeconds',180,1))
        query=multi_values(query_pairs(decode_received(scope.get('query_string',b''),'utf-8')))
        authorize_contract(cfg, headers, query, claims, app.verified_mtls)
        if wsdl:
            document,media=await asyncio.to_thread(wsdl_document,cfg)
            response_headers={'content-type':media,'content-length':str(len(document)),**cors}
            if api_grant is not None:api_grant.apply(response_headers)
            await send({'type':'http.response.start','status':200,'headers':encoded_headers(response_headers)})
            await send({'type':'http.response.body','body':b'' if method=='HEAD' else document})
            if api_grant is not None:api_grant.finish(200)
            return
        actual_media = str(headers.get('content-type', ''))
        if raw and headers.get('content-encoding') and (media_family(media_name(actual_media)) in ('json','xml') or re.match(r'\s*(?:text/|multipart/|application/(?:x-www-form-urlencoded|[\w.-]*\+?(?:json|xml))\s*(?:;|$)|$)',actual_media,re.I)):
            # Text is read for the flow. Other content keeps its bytes and its Content-Encoding header.
            raw=await asyncio.to_thread(decompressed,cfg,headers,raw);size=len(raw)
            headers.pop('content-encoding');pairs=[pair for pair in pairs if pair[0]!='content-encoding']
        content_type=actual_media.split(';',1)[0].strip().lower();expected=str(cfg.get('contentType') or '').split(';')[0].strip().lower()
        formats=cfg.get('_restRequestSchemas') or {}
        if size and (media_schema(formats,actual_media)[0] is None if formats else expected and content_type!=expected):raise HTTPFault('Unsupported content type','REST_UNSUPPORTED_MEDIA',415)
        textual=not content_type or content_type.startswith('text/') or content_type.endswith(('/json','+json','/xml','+xml')) or content_type=='application/x-www-form-urlencoded'
        text=''
        if textual and not upload:
            from email.message import Message
            mime=Message();mime['content-type']=str(headers.get('content-type',''))
            try:text=received_text(raw,mime.get_content_charset() or xml_encoding(raw,content_type),cfg.get('encoding'))
            except ValueError as error:raise HTTPFault(f'Invalid body encoding: {error}','HTTP_BAD_REQUEST',400) from None
        if upload:body_value={'fileName':upload.name,'size':size}
        elif content_type.endswith(('/json','+json')) and raw:
            try:body_value=parse_json(text.removeprefix('\ufeff'))
            except ValueError:raise HTTPFault('Invalid JSON body','HTTP_BAD_REQUEST',400)
        elif content_type=='application/x-www-form-urlencoded':body_value=multi_values(query_pairs(text))
        else:body_value=text if textual else raw
        mime = None
        if size and content_type.startswith('multipart/') and not upload:
            import httpx
            from .http_messages import parse_mime_entity, response_tree
            try:
                entity = parse_mime_entity(headers['content-type'], raw)
                mime = response_tree(httpx.Response(200,headers=pairs),raw,mime=entity)['mimeEnvelopeElement']
                if multipart_contract(cfg, content_type):
                    body_value = decode_multipart_form(cfg, entity)
            except (ValueError, KeyError, TypeError, LookupError):
                raise HTTPFault('Invalid multipart request body','REST_VALIDATION',400) from None
        try:body_value=typed_form_body(cfg,body_value,content_type)
        except (ValueError,TypeError,KeyError):raise HTTPFault('Form fields violate their declared types','REST_VALIDATION',400) from None
        decoded = {'path': {}, 'query': {}, 'header': {}}
        errors=validate_parameters(cfg,parameters,query,headers,body_value if size else None,decoded)
        if errors:raise HTTPFault('; '.join(errors),'REST_VALIDATION',400)
        schema=request_schema(cfg,actual_media)
        validate_request = boolean(cfg.get('validateRequest'), bool(cfg.get('openApiDocument')))
        if size and validate_request and schema is not None and schema_errors(body_value,schema):raise HTTPFault('Request schema validation failed','REST_VALIDATION',400)
        payload={'body':body_value,'headers':{**headers, **decoded['header']},'headerPairs':[{'name':k,'value':v} for k,v in pairs],
                 'method':method,'path':scope['path'],'pathParameters':{**parameters, **decoded['path']},
                 'query':{**query, **decoded['query']},'remote':scope.get('client'),'clientIp':remote,'auth':claims}
        secret_headers = set()
        for _, _, keys in cfg.get('_restSecurityAlternatives', []):
            for _, location, field in keys:
                if location == 'header':
                    secret_headers.add(field.lower())
                elif location == 'query':
                    payload['query'].pop(field, None)
                else:
                    secret_headers.add('cookie')
        if str(cfg.get('authentication') or '').lower()=='api key':
            location,name,_=api_key(cfg)
            if location=='query':payload['query'].pop(name,None)
            else:secret_headers.add(name.lower() if location=='header' else 'cookie')
        for key in secret_headers:
            payload['headers'].pop(key, None)
        if secret_headers:
            payload['headerPairs'] = [pair for pair in payload['headerPairs'] if pair['name'] not in secret_headers]
        if size and not upload and (isinstance(schema, str) and schema.lstrip().startswith('<')
                                    or cfg.get('requestContentTypes') and media_family(content_type) == 'xml'):
            from .data_formats import DataFormats
            try:
                root = element_tree(DataFormats.safe_xml(raw))
                payload['xmlBody'] = {root.tag.rsplit('}', 1)[-1]: DataFormats.xml_element_value(root, local_names=True)}
            except (ElementTree.ParseError, ValueError, RecursionError) as error:
                if validate_request or cfg.get('requestContentTypes'):
                    raise HTTPFault('Could not map the XML request body', 'HTTP_BAD_REQUEST', 400) from error
        if not textual and not upload:payload['binaryContent']=base64.b64encode(raw).decode()
        # Opt-in exact request text, for webhook signature checks over the bytes the sender signed.
        if textual and not upload and boolean(cfg.get('keepRawBody')):payload['rawBody']=text
        if upload:payload.update(fileName=upload.name,size=size)
        if mime is not None:
            payload['mimeEnvelopeElement'] = mime
        if cfg.get('operation')=='service':
            soap=await asyncio.to_thread(soap_input,cfg,headers,raw,text)
            if 'auth' in soap:
                soap['auth']={**claims,**soap['auth']}
                for key in ('binaryContent','mimeEnvelopeElement','xmlBody','rawBody'):payload.pop(key,None)
            payload.update(soap)
        trace_token = None
        if boolean(cfg.get('propagateTraceContext')):
            trace = trace_headers(headers)
            trace_token = trace_context.set(trace)
            payload['traceId'] = trace[0]
        try:
            output=await asyncio.wait_for(app.handler(metadata,payload),number(cfg,'activityTimeoutSeconds',180,1))
        finally:
            if trace_token is not None:
                trace_context.reset(trace_token)
        response=output if isinstance(output,dict) and any(key in output for key in ('__httpResponse','statusCode','sent','fileName','binaryContent')) else {'body':output}
        original_status=status=int(200 if response.get('statusCode') in (None,'') else response['statusCode']);value=response.get('body')
        wire_line=wire_status_line(response,scope)
        if not 200<=status<=599:raise HTTPFault('Invalid response status','HTTP_RESPONSE',500)
        bodyless = status in (204, 205, 304)
        explicit_media = next((str(value) for key,value in (response.get('headers') or {}).items() if str(key).lower()=='content-type'), None)
        offered = hosted_response_content(cfg, status)
        if response.get('fileName') or 'binaryContent' in response or isinstance(value, (bytes, bytearray, memoryview)):
            inferred_media = 'application/octet-stream'
        elif isinstance(value, (dict, list, bool, int, float)):
            inferred_media = 'application/json'
        elif cfg.get('operation') == 'service':
            # A SOAP service answers in the envelope media type of its request version.
            inferred_media = ('application/soap+xml; charset=utf-8' if content_type == 'application/soap+xml'
                              else 'text/xml; charset=utf-8')
        else:
            inferred_media = 'text/plain; charset=utf-8'
        negotiated = negotiates_hosted_response(cfg, status)
        if negotiated:
            if explicit_media:
                if '*' in media_name(explicit_media) or media_schema(offered, explicit_media)[0] is None:
                    raise HTTPFault('Response content type is not configured for this endpoint','HTTP_RESPONSE',500)
                available = [explicit_media]
            else:
                available = [name for name in offered if '*' not in media_name(name)]
                if not available and media_schema(offered, inferred_media)[0] is not None:
                    available = [inferred_media]
                if not available:
                    raise HTTPFault('Map a concrete response content type declared for this status','HTTP_RESPONSE',500)
            response_media = negotiate_media(available, headers.get('accept'))
            if not response_media:
                error = HTTPFault('None of the available response content types match Accept','HTTP_NOT_ACCEPTABLE',406)
                error.headers = {'Vary': 'Accept'}
                raise error
        else:
            response_media = explicit_media or str(cfg.get('responseType') or inferred_media)
        match, schema = media_schema(offered, response_media)
        if match is None:
            schema = response_schema(cfg,status,response_media)
        rendered_xml = None
        validate_response = boolean(cfg.get('validateResponse'), bool(cfg.get('openApiDocument')))
        validation_value = value
        if not bodyless and not response.get('fileName') and 'binaryContent' not in response:
            rendered_xml = mapped_xml_response(value, schema)
            if rendered_xml is None and media_family(response_media) == 'xml':
                try:
                    mapped_xml = mapped_response_xml(value, schema)
                except (ValueError, TypeError, KeyError) as error:
                    raise HTTPFault('Mapped OpenAPI XML response could not be rendered', 'HTTP_RESPONSE', 500) from error
                if mapped_xml is not None:
                    rendered_xml, validation_value = mapped_xml
            if rendered_xml is None and negotiated and media_family(response_media) == 'xml' and value is not None:
                from .data_formats import DataFormats
                if isinstance(value, dict):
                    if len(value) != 1:
                        raise HTTPFault('Map one XML root element or provide an XML document','HTTP_RESPONSE',500)
                    root, content = next(iter(value.items()))
                    rendered_xml = DataFormats().render_xml(content, root)
                else:
                    try:
                        ElementTree.fromstring(DataFormats.safe_xml(value))
                    except (ElementTree.ParseError, ValueError, TypeError) as error:
                        raise HTTPFault('Response body is not an XML document','HTTP_RESPONSE',500) from error
            if rendered_xml is not None:
                value = rendered_xml
                if isinstance(schema, str):
                    validation_value = value
        if not bodyless and validate_response and response_content(cfg,status) and media_schema(response_content(cfg,status),response_media)[0] is None:raise HTTPFault('Undeclared response content type','REST_VALIDATION',500)
        if bodyless:
            size = 0
        elif response.get('fileName'):
            if schema is not None and validate_response:raise HTTPFault('File responses cannot bypass configured schema validation','REST_VALIDATION',500)
            stream_path=Path(response['fileName']).expanduser()
            try:
                if not stream_path.is_file():
                    raise OSError('Expected a regular file')
                if method == 'HEAD':
                    size = stream_path.stat().st_size
                else:
                    source = state['response_file'] = stream_path.open('rb')
                    details = os.fstat(source.fileno())
                    if not stat.S_ISREG(details.st_mode):
                        raise OSError('Expected a regular file')
                    size = details.st_size
            except OSError:
                raise HTTPFault('HTTP response file must be a readable regular file','HTTP_RESPONSE',500) from None
        else:
            if 'binaryContent' in response:
                try:body=base64.b64decode(response['binaryContent'],validate=True)
                except Exception:raise HTTPFault('Invalid base64 response content','HTTP_RESPONSE',500) from None
                validation_value=body
            elif isinstance(value,(bytes,bytearray,memoryview)):body=bytes(value)
            elif media_family(response_media) == 'json' and boolean(response.get('jsonValue'), isinstance(schema, dict)):
                body = _response_json(value, response_media)
            elif isinstance(value,(dict,list,bool,int,float)):body=_response_json(value, response_media)
            else:
                try:body=text_bytes('' if value is None else str(value),response_media)
                except ValueError as error:
                    raise HTTPFault(f'HTTP response text cannot be represented in the selected charset: {error}','HTTP_RESPONSE',500) from None
            if cfg.get('operation')=='service' and boolean(cfg.get('validateSoap')) and body:
                from .soap_contract import check_reply
                problems=await asyncio.to_thread(check_reply,cfg,body)
                if problems:
                    import logging
                    logging.getLogger('mina.http').error('SOAP reply rejected: %s','; '.join(problems[:5]))
                    raise HTTPFault('The service reply does not conform to its WSDL','HTTP_RESPONSE',500)
            if schema is not None and validate_response and schema_errors(validation_value,schema):raise HTTPFault('Response schema validation failed','REST_VALIDATION',500)
            size=len(body)
        response_headers={str(k).lower():v for k,v in (response.get('headers') or {}).items() if str(k).lower() not in ('content-length','transfer-encoding','connection')}
        if status == 200 and method in ('GET', 'HEAD') and boolean(cfg.get('conditionalResponses')):
            status = read_precondition_status(headers, response_headers)
            if status != original_status:
                body = b''
                size = 0
                stream_path = None
                response_headers.pop('content-range', None)
                if status == 412:
                    response_headers.pop('content-encoding', None)
        if (status == 200 and stream_path and method in ('GET','HEAD') and boolean(cfg.get('fileByteRanges'))
                and str(response_headers.get('content-encoding') or 'identity').lower() == 'identity'):
            response_headers['accept-ranges'] = 'bytes'
            byte_range = requested_byte_range(headers, response_headers, size) if method == 'GET' else None
            if byte_range == ():
                status = 416
                response_headers['content-range'] = f'bytes */{size}'
                size = 0
                stream_path = None
            elif byte_range is not None:
                status = 206
                stream_offset, end = byte_range
                response_headers['content-range'] = f'bytes {stream_offset}-{end}/{size}'
                size = end - stream_offset + 1
        if size>number(cfg,'maxResponseBodyBytes',64*1024**2,1) and method!='HEAD':raise HTTPFault('Response body too large','HTTP_BAD_RESPONSE',500)
        if status != original_status:
            wire_line.pop('reasonPhrase', None)
        if negotiated:
            vary = ', '.join(map(str, response_headers['vary'])) if isinstance(response_headers.get('vary'), list) else str(response_headers.get('vary') or '')
            if not {'accept', '*'}.intersection(item.strip().lower() for item in vary.split(',')):
                response_headers['vary'] = ', '.join(filter(None, (vary, 'Accept')))
        xml_response = rendered_xml is not None or (
            isinstance(schema, str) and schema.lstrip().startswith('<')
            and isinstance(value, str) and value.lstrip().startswith('<')
        )
        response_headers.setdefault('content-type', 'application/xml' if xml_response and not (negotiated or explicit_media or cfg.get('responseType')) else response_media)
        media=media_name(str(response_headers['content-type'][0] if isinstance(response_headers['content-type'],list) else response_headers['content-type']))
        if boolean(cfg.get('compressResponses')) and status not in (204,206,304) and not stream_path and 'content-encoding' not in response_headers and COMPRESSIBLE.match(media):
            vary=', '.join(map(str,response_headers['vary'])) if isinstance(response_headers.get('vary'),list) else str(response_headers.get('vary') or '')
            if not {'accept-encoding','*'}.intersection(item.strip().lower() for item in vary.split(',')):
                response_headers['vary']=', '.join(filter(None,(vary,'Accept-Encoding')))
            if len(body)>=1024 and accepts_gzip(headers.get('accept-encoding')):
                body=await asyncio.to_thread(gzip.compress,body,6,mtime=0);size=len(body)
                response_headers['content-encoding']='gzip'
                tag=response_headers.get('etag')
                if isinstance(tag,str) and tag.startswith('"'):response_headers['etag']='W/'+tag  # other bytes, same meaning
        if not boolean(cfg.get('usePersistentConnections'),True) and scope.get('http_version')!='2':response_headers['connection']='close'
        response_headers['content-length']=str(size)
        if wire_line.get('httpVersion')=='HTTP/1.0':response_headers['connection']='close'
        if method=='HEAD':body=b'';stream_path=None
        encoded_headers(response_headers)  # Validate before committing any response.
    except HTTPFault as error:
        wire_line={}
        if error.fault_type=='HTTP_RESPONSE':
            import logging
            logging.getLogger('mina.http').error('HTTP response rejected: %s',error)
        status=error.status;body,media=error_response(locals().get('cfg') or app.connection,status,str(error),headers.get('content-type',''));stream_path=None;response_headers={'content-type':media,**extra,**getattr(error,'headers',{})}
        if status==401:response_headers['WWW-Authenticate']='Basic realm="MINA"' if str((locals().get('cfg') or app.connection).get('authentication') or '').lower() in ('basic','ldap') else 'ApiKey' if str((locals().get('cfg') or app.connection).get('authentication') or '').lower()=='api key' else 'Bearer'
    except asyncio.TimeoutError:
        wire_line={}
        status=504;body,media=error_response(locals().get('cfg') or app.connection,status,'HTTP execution or read timeout',headers.get('content-type',''));stream_path=None;response_headers={'content-type':media}
    except Exception:
        wire_line={}
        import logging
        logging.getLogger('mina.http').exception('HTTP listener request failed')
        status=500;body,media=error_response(locals().get('cfg') or app.connection,status,'HTTP request failed',headers.get('content-type',''));stream_path=None;response_headers={'content-type':media}
    if 'Vary' in cors and any(key.lower() == 'vary' for key in response_headers):
        key = next(key for key in response_headers if key.lower() == 'vary')
        response_headers[key] = str(response_headers[key]) + ', ' + cors.pop('Vary')
    response_headers.update(cors)
    if api_grant is not None:api_grant.apply(response_headers)
    if 'content-length' not in response_headers:response_headers['content-length']=str(len(body))
    if status in (204,304):response_headers.pop('content-length',None)
    start={'type':'http.response.start','status':status,'headers':encoded_headers(response_headers)}
    if wire_line and scope.get('extensions',{}).get('mina.http.response.status_line'):
        start['mina.http.response.status_line']=wire_line
    await send(start)
    if stream_path:
        source=state['response_file']
        source.seek(stream_offset)
        remaining=int(response_headers['content-length'])
        while remaining:
            chunk=await asyncio.to_thread(source.read,min(65536,remaining))
            if not chunk:raise RuntimeError('HTTP response file changed while streaming')
            remaining-=len(chunk)
            await asyncio.wait_for(send({'type':'http.response.body','body':chunk,'more_body':True}),number(cfg,'writeTimeoutMs',60000,1)/1000)
    await send({'type':'http.response.body','body':b'' if stream_path or method=='HEAD' else body})
    if api_grant is not None:api_grant.finish(status)


def encoded_headers(headers):
    import re
    from .http_messages import wire_text
    result=[]
    for key,value in headers.items():
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+",key):raise ValueError('Invalid HTTP header name')
        for item in value if isinstance(value,list) else [value]:
            text=wire_text(item)
            if any(ord(char)<32 and char!='\t' or ord(char)==127 for char in text):raise ValueError('Invalid HTTP header value')
            result.append((key.lower().encode('ascii'),header_bytes(text)))
    return result
