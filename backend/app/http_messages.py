"""Structured request inputs and MIME envelopes for HTTP and REST activities."""
from __future__ import annotations
from .json_exact import dumps_exact
from .text_safety import XML_ILLEGAL, decode_received, header_bytes, header_text, query_pairs, tolerant_xml, utf8_bytes
from decimal import Decimal
import base64, binascii, json, re, urllib.parse, uuid
from email import policy, encoders
from email.message import EmailMessage, Message
from email.parser import BytesParser
from pathlib import Path

STANDARD_HEADERS={'accept','content-type','accept-charset','accept-encoding','cookie','pragma'}


def response_message(config, default_body=None):
    """Normalize legacy and optional structured HTTP Send Response mappings."""
    headers={}
    def header(name,value):
        if not isinstance(name,str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+",name):
            raise ValueError('Invalid response header name')
        values=value if isinstance(value,list) else [value]
        if name.lower()=='content-type':
            if len(values)!=1:raise ValueError('Content-Type is a non-repeating response header')
            value=values[0]
        for item in values:
            if not isinstance(item,(str,int,float,bool,Decimal)):raise ValueError('Response header values must be scalars')
            text=wire_text(item)
            if any(ord(char)<32 and char!='\t' or ord(char)==127 for char in text):raise ValueError('Invalid response header value')
            header_bytes(text)  # Half of an emoji has no form in a header.
        headers[name.lower()]=[wire_text(item) for item in values] if isinstance(value,list) else wire_text(value)
    for name,value in object_value(config.get('headers'),'Response headers').items():header(name,value)
    if config.get('contentType'):header('content-type',config['contentType'])
    standard=object_value(config.get('HTTPHeaders'),'HTTPHeaders')
    if standard.get('Content-Type'):header('content-type',standard['Content-Type'])
    cookies=repeating(standard.get('Cookies'))
    if cookies not in (None,'',[]):header('set-cookie',cookies)
    status=config.get('statusCode',200)
    if status=='':status=200  # a cleared field; a mapping that gives null is still refused
    line=standard.get('StatusLine')
    status_line={}
    if isinstance(line,dict):
        if line.get('statusCode') not in (None,''):status=line['statusCode']
        version=line.get('httpVersion')
        if version not in (None,''):
            if not isinstance(version,str) or not re.fullmatch(r'(?:HTTP/)?(?:1\.[01]|2(?:\.0)?|3(?:\.0)?)',version):
                raise ValueError('StatusLine.httpVersion must be HTTP/1.0, HTTP/1.1, HTTP/2 or HTTP/3 (HTTP/ prefix optional)')
            status_line['httpVersion']=version if version.startswith('HTTP/') else 'HTTP/'+version
        phrase=line.get('reasonPhrase')
        if phrase is not None:
            if not isinstance(phrase,str) or not re.fullmatch(r'[\x20-\x7e\x80-\xff]*',phrase):
                raise ValueError('StatusLine.reasonPhrase must be a Latin-1 string without control characters')
            status_line['reasonPhrase']=phrase
    elif line not in (None,''):
        if not isinstance(line,str) or not re.fullmatch(r'(?:HTTP/(?:1\.[01]|2(?:\.0)?|3(?:\.0)?) )?[1-5][0-9]{2}(?: [\x20-\x7e\x80-\xff]*)?',line):
            raise ValueError('StatusLine must be an object or a legacy status such as HTTP/1.1 201 Created')
        status=line.split()[1 if line.startswith('HTTP/') else 0]
        parts=line.split(' ',2 if line.startswith('HTTP/') else 1)
        if line.startswith('HTTP/'):status_line['httpVersion']=parts.pop(0)
        if len(parts)>1:status_line['reasonPhrase']=parts[1]
    if isinstance(status,bool) or not re.fullmatch(r'[1-5][0-9]{2}',str(status)):
        raise ValueError('HTTP response status must be an integer from 100 to 599')
    dynamic=object_value(config.get('DynamicHTTPHeaders'),'DynamicHTTPHeaders')
    entries=repeating(dynamic.get('Headers')) or []
    if isinstance(entries,dict):entries=[entries]
    if not isinstance(entries,list):raise ValueError('DynamicHTTPHeaders.Headers must be repeating headerName/headerValue entries')
    seen=set()
    for entry in entries:
        if not isinstance(entry,dict):raise ValueError('Each response header must contain headerName and headerValue')
        name=entry.get('headerName');value=entry.get('headerValue')
        if name in (None,'') and value in (None,''):continue
        key=name.lower() if isinstance(name,str) else ''
        if key=='content-type' and key in seen:raise ValueError('Content-Type is a non-repeating response header')
        previous=headers.get(key)
        header(name,value)
        if key in seen or key=='set-cookie' and previous is not None:
            headers[key]=(previous if isinstance(previous,list) else [previous])+(headers[key] if isinstance(headers[key],list) else [headers[key]])
        seen.add(key)
    return {'statusCode':int(status),'headers':headers,'body':config.get('body',default_body),
            **({'statusLine':{**status_line,'statusCode':int(status)}} if isinstance(line,dict) or status_line else {}),
            **{key:config[key] for key in ('fileName','binaryContent','jsonValue') if config.get(key) is not None}}

SOAP11_NAMESPACE='http://schemas.xmlsoap.org/soap/envelope/'
SOAP12_NAMESPACE='http://www.w3.org/2003/05/soap-envelope'


def _soap_root(value):
    """Parse a SOAP document without DTDs; return None for anything else."""
    from xml.etree import ElementTree
    if isinstance(value,(bytes,bytearray,memoryview)):value=bytes(value)
    elif not isinstance(value,str):return None
    # The words can also be ordinary text (CDATA, a comment) and UTF-16 hides them, so the parser decides then.
    unsure=re.search(r'<!\s*(?:DOCTYPE|ENTITY)\b' if isinstance(value,str) else rb'<!\s*(?:DOCTYPE|ENTITY)\b|\x00',value,re.I)
    class NoDoctype(ElementTree.TreeBuilder):
        def doctype(self,name,pubid,system):raise ValueError('A SOAP message cannot have a DTD')
    try:return ElementTree.fromstring(value,ElementTree.XMLParser(target=NoDoctype()) if unsure else None)
    except (ElementTree.ParseError,ValueError,LookupError,RecursionError):
        # Control characters, emoji halves or Windows-1252 bytes; a message with a DTD is still refused.
        document=tolerant_xml(value)
        try:return document.element_tree() if document is not None else None
        except (ElementTree.ParseError,ValueError,RecursionError):return None


def soap_version(envelope):
    root=_soap_root(envelope)
    return '1.2' if root is not None and root.tag=='{%s}Envelope'%SOAP12_NAMESPACE else '1.1'


def soap_request_headers(envelope,headers=None,content_type=None,action=None):
    """SOAP 1.1 sends a quoted SOAPAction header; SOAP 1.2 uses application/soap+xml with an action parameter."""
    result={str(key):value for key,value in object_value(headers,'SOAP headers').items()}
    version=soap_version(envelope)
    if not any(key.lower()=='content-type' for key in result):
        result['Content-Type']=str(content_type) if content_type else 'application/soap+xml; charset=utf-8' if version=='1.2' else 'text/xml; charset=utf-8'
    action=None if action in (None,'') else str(action)
    quoted=None if action is None else action if len(action)>1 and action[0]==action[-1]=='"' else '"'+action.replace('\\','\\\\').replace('"','\\"')+'"'
    if version=='1.2':
        if quoted is not None:
            key=next(key for key in result if key.lower()=='content-type')
            media=str(result[key])
            if media.split(';',1)[0].strip().lower()=='application/soap+xml' and not re.search(r';\s*action\s*=',media,re.I):
                result[key]=media+'; action='+quoted
    elif quoted is not None:
        for key in [key for key in result if key.lower()=='soapaction']:del result[key]
        result['SOAPAction']=quoted
    elif not any(key.lower()=='soapaction' for key in result):
        result['SOAPAction']='""'  # WS-I BP R2744: the header is always present.
    return result


def soap_fault(document):
    """Return the parsed SOAP 1.1/1.2 Fault of a response envelope, or None."""
    from xml.etree import ElementTree
    root=_soap_root(document)
    if root is None or root.tag not in ('{%s}Envelope'%SOAP11_NAMESPACE,'{%s}Envelope'%SOAP12_NAMESPACE):return None
    ns=root.tag[1:].split('}',1)[0]
    body=root.find('{%s}Body'%ns)
    fault=body.find('{%s}Fault'%ns) if body is not None else None
    if fault is None:return None
    def text(element):return ''.join(element.itertext()).strip() if element is not None else ''
    def child(name):
        found=fault.find(name)
        return found if found is not None else fault.find('{%s}%s'%(ns,name))
    def content(element):
        if element is None:return None
        nested=list(element)
        return ''.join(ElementTree.tostring(item,encoding='unicode') for item in nested).strip() if nested else text(element)
    if ns==SOAP11_NAMESPACE:
        return {'soapVersion':'1.1','faultCode':text(child('faultcode')),'faultString':text(child('faultstring')),
                'faultActor':text(child('faultactor')) or None,'detail':content(child('detail'))}
    code=fault.find('{%s}Code'%ns)
    subcodes=[text(value) for value in fault.iterfind('.//{%s}Subcode/{%s}Value'%(ns,ns))]
    return {'soapVersion':'1.2','faultCode':text(code.find('{%s}Value'%ns)) if code is not None else '','subcodes':subcodes,
            'faultString':text(fault.find('{%s}Reason/{%s}Text'%(ns,ns))),'role':text(fault.find('{%s}Role'%ns)) or None,
            'detail':content(fault.find('{%s}Detail'%ns))}


def soap_operation(envelope,headers=None):
    """Name the called operation: the first Body element, or the SOAP action of an empty Body."""
    root=_soap_root(envelope)
    if root is not None and root.tag in ('{%s}Envelope'%SOAP11_NAMESPACE,'{%s}Envelope'%SOAP12_NAMESPACE):
        body=root.find(root.tag.replace('}Envelope','}Body'))
        if body is not None and len(body):return body[0].tag.rsplit('}',1)[-1]
    headers=headers or {}
    action=str(headers.get('soapaction') or '').strip().strip('"')
    if not action:
        media=Message();media['content-type']=re.sub(r'[\r\n]+',' ',str(headers.get('content-type') or ''))
        found=media.get_param('action')
        action=str(found[2] if isinstance(found,tuple) else found or '').strip()
    return action or None


def soap_fault_envelope(message,soap12=False,client=False):
    """Render a transport or execution failure as the SOAP Fault a SOAP client can read."""
    from xml.sax.saxutils import escape
    # XML 1.0 has no control characters or lone surrogates, not even escaped: show their number.
    text=escape(XML_ILLEGAL.sub(lambda found:f'\\u{ord(found[0]):04x}',str(message)))
    if soap12:
        return (f'<?xml version="1.0" encoding="UTF-8"?><env:Envelope xmlns:env="{SOAP12_NAMESPACE}"><env:Body><env:Fault>'
                f'<env:Code><env:Value>env:{"Sender" if client else "Receiver"}</env:Value></env:Code>'
                f'<env:Reason><env:Text xml:lang="en">{text}</env:Text></env:Reason></env:Fault></env:Body></env:Envelope>').encode()
    return (f'<?xml version="1.0" encoding="UTF-8"?><soap:Envelope xmlns:soap="{SOAP11_NAMESPACE}"><soap:Body><soap:Fault>'
            f'<faultcode>soap:{"Client" if client else "Server"}</faultcode><faultstring>{text}</faultstring>'
            '</soap:Fault></soap:Body></soap:Envelope>').encode()


def soap_multipart(content_type,raw):
    """Split an MTOM or SOAP-with-attachments message into its envelope and attachments."""
    message=parse_mime_entity(content_type,raw);parts=list(message.iter_parts())
    if not parts or len(parts)>256:raise ValueError('A multipart SOAP message requires 1 to 256 parts')
    def content_id(part):return str(part.get('Content-ID') or '').strip().strip('<>')
    start=str(message.get_param('start') or '').strip().strip('<>')
    root=next((part for part in parts if start and content_id(part)==start),parts[0])
    payload=root.get_payload(decode=True) or b''
    try:envelope=payload.decode(root.get_content_charset() or xml_encoding(payload,'text/xml') or 'utf-8')
    except (LookupError,UnicodeError):raise ValueError('The SOAP envelope part has an invalid encoding') from None
    attachments=[]
    for part in parts:
        if part is root:continue
        name=re.sub(r'[\x00-\x1f\x7f]','',(part.get_filename() or '').replace('\\','/').rsplit('/',1)[-1])
        attachments.append({'contentId':content_id(part),'contentType':part.get_content_type(),
                            **({'fileName':name} if name not in ('','.','..') else {}),
                            'binaryContent':base64.b64encode(part.get_payload(decode=True) or b'').decode()})
    return envelope,attachments


def xml_encoding(raw,media):
    """Encoding an XML document declares itself (RFC 7303), for a message without a charset parameter."""
    import codecs
    if not media.split(';',1)[0].strip().lower().endswith(('/xml','+xml')):return None
    if raw.startswith(b'\xef\xbb\xbf'):return 'utf-8-sig'
    if raw.startswith((b'\xff\xfe',b'\xfe\xff')):return 'utf-16'
    found=re.match(rb'\s*<\?xml[^>]*?encoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']',raw[:256])
    if not found:return None
    name=found[1].decode()
    try:return name if codecs.lookup(name)._is_text_encoding else None
    except LookupError:return None


def wire_text(value):
    """Header and form text: true/false as in JSON, never Python's True/False; no text for null."""
    if isinstance(value,bool):return 'true' if value else 'false'
    if isinstance(value,(dict,list)):return dumps_exact(value,ensure_ascii=False)
    return '' if value is None else str(value)


def multi_values(pairs):
    result={}
    for key,value in pairs:
        if key not in result:result[key]=value
        elif isinstance(result[key],list):result[key].append(value)
        else:result[key]=[result[key],value]
    return result

def repeating(value):
    if isinstance(value,dict) and value and all(str(key).isdecimal() for key in value):return [value[key] for key in sorted(value,key=lambda item:int(item))]
    return value

def object_value(value, label):
    if value in (None, ''):
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError(f'{label} must be a JSON object') from None
    if not isinstance(value, dict):
        raise ValueError(f'{label} must be a JSON object')
    return value

def header_values(values):
    if not isinstance(values,dict):raise ValueError('Headers must be an object')
    result={str(key).lower():value for key,value in values.items() if key.lower()!='dynamicheaders'}
    dynamic=repeating(values.get('DynamicHeaders',values.get('dynamicHeaders',[]))) or []
    if isinstance(dynamic,dict):dynamic=[dynamic]
    if not isinstance(dynamic,list):raise ValueError('DynamicHeaders must be a repeating name/value structure')
    seen={}
    for item in dynamic:
        if not isinstance(item,dict):raise ValueError('Each dynamic header requires a name/value pair')
        name=str(item.get('name',item.get('Name','')));value=item.get('value',item.get('Value'))
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+",name) or value is None:raise ValueError('Each dynamic header requires a valid name and value')
        entries = value if isinstance(value, list) else [value]
        if any(not isinstance(entry, (str, int, float, bool, Decimal)) for entry in entries):
            raise ValueError('Dynamic header values must be scalars or a list of scalars')
        key = name.lower()
        for entry in entries:
            text = wire_text(entry)
            if '\r' in text or '\n' in text or '\x00' in text:
                raise ValueError('Dynamic header values cannot contain newlines')
            header_bytes(text)  # Half of an emoji has no form in a header.
            seen[key] = seen.get(key, 0) + 1
            if key in STANDARD_HEADERS and key != 'cookie' and seen[key] > 1:
                raise ValueError(f'Header {name} is non-repeating')
            if seen[key] == 1 and key != 'cookie':
                result[key] = text
            else:
                existing = result.get(key, [])
                result[key] = (existing if isinstance(existing, list) else [existing]) + [text]
    if isinstance(result.get('cookie'),list):result['cookie']='; '.join(str(value) for value in result['cookie'])
    return result

def request_config(cfg):
    root=cfg.get('RestInputRequest')
    if root is None:return cfg
    if not isinstance(root,dict):raise ValueError('RestInputRequest must be an object')
    result=dict(cfg);config=root.get('Config') or {}
    if not isinstance(config,dict):raise ValueError('RestInputRequest.Config must be an object')
    aliases={'host':'host','Host':'host','port':'port','Port':'port','scheme':'scheme','requestURI':'url','RequestURI':'url','Method':'method','method':'method','RequestBody':'body','PostData':'body','bodyFormat':'bodyType','URIParameters':'pathParameters','timeout':'socketTimeoutMs','Timeout':'socketTimeoutMs','activityTimeoutSeconds':'activityTimeoutSeconds','followRedirects':'followRedirects','sendBodyMode':'sendBodyMode','requestEntityProcessing':'requestEntityProcessing','successStatusCodes':'successStatusCodes','raiseForStatus':'raiseForStatus','FilePath':'body'}
    aliases.update({key:key for key in ('openApiDocument','openApiBaseUrl','openApiReferenceDocuments','openApiAllowedRefOrigins','operationId','validateRequest','requestSchema','validateResponse','responseSchema')})
    aliases.update({key:key for key in ('maxEvents','lastEventId','currentETag','currentLastModified','representationExists','requireWritePrecondition','multipartPartHeaders','callbackUrl')})
    for key,target in aliases.items():
        if key in config:result[target]=config[key]
    for key in ('streamRequest','responseFile','overwriteResponseFile','responseBodyMode'):
        if key in config:result[key]=config[key]
    if 'FilePath' in config:result['bodyType']='file'
    if 'PostData' in config and 'bodyFormat' not in config:result['bodyType']='text'
    if 'timeout' in config or 'Timeout' in config:result.pop('timeout',None)
    if 'QueryParameters' in config:
        result['query'] = {**object_value(result.get('query'), 'Default query'),
                           **object_value(config['QueryParameters'], 'Query parameters')}
    if 'QueryString' in config:
        result['query']={**object_value(result.get('query'), 'Query parameters'),**multi_values(query_pairs(str(config['QueryString'] or '').lstrip('?')))}
    if any(key in config for key in ('host','Host','port','Port','scheme')):
        endpoint=urllib.parse.urlsplit(str(result.get('url') or ''))
        shared=urllib.parse.urlsplit(str(result.get('baseUrl') or ''))
        base=endpoint if endpoint.scheme else shared
        host=str(config.get('host') or config.get('Host') or base.hostname or result.get('host') or 'localhost')
        port=config.get('port',config.get('Port',base.port or result.get('port')))
        if port is not None:
            if isinstance(port,bool) or not str(port).isdecimal() or not 1<=int(port)<=65535:raise ValueError('Port must be an integer between 1 and 65535')
        scheme=str(config.get('scheme') or base.scheme or ('https' if str(result.get('tlsEnabled')).lower()=='true' else result.get('scheme') or 'http'))
        if ':' in host and not host.startswith('['):host='['+host+']'
        netloc=host+(f':{int(port)}' if port else '')
        if endpoint.scheme and 'requestURI' not in config and 'RequestURI' not in config:
            # Rewrite the authority of the saved absolute URL and keep its path.
            result['url']=urllib.parse.urlunsplit(endpoint._replace(scheme=scheme, netloc=netloc))
        else:
            result['baseUrl']=urllib.parse.urlunsplit(shared._replace(scheme=scheme, netloc=netloc))
    if 'Headers' in root or 'CustomHeaders' in root:
        mapped_headers = root.get('Headers') or {}
        if 'CustomHeaders' in root:
            if not isinstance(mapped_headers, dict):
                raise ValueError('Headers must be an object')
            mapped_headers = {**mapped_headers, 'DynamicHeaders': root['CustomHeaders']}
        headers = {str(key).lower(): value for key, value in (result.get('headers') or {}).items()}
        headers.update(header_values(mapped_headers))
        result['headers'] = headers
        # Explicit mapped headers take precedence over inherited shorthand settings.
        for key in ('accept','contentType'):
            if ('content-type' if key=='contentType' else key) in headers:result.pop(key,None)
    if root.get('mimeEnvelopeElement') is not None:result['_mimeEnvelope']=root['mimeEnvelopeElement']
    result['_structuredRequest']=True
    return result

def set_content_type(part,value):
    """The media type as written. Message.set_type rejects a parameter value with a slash."""
    value=str(value)
    if '\r' in value or '\n' in value:raise ValueError('Invalid MIME header')
    if not re.match(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+/[!#$%&'*+.^_`|~0-9A-Za-z-]+\s*(?:;|$)",value.strip()):raise ValueError('Invalid MIME content type: '+value[:80])
    del part['MIME-Version'];part['MIME-Version']='1.0'
    del part['Content-Type'];part['Content-Type']=value.strip()

def set_multipart_type(message,value):
    """A multipart type with its parameters, such as type and start of multipart/related, and this message's own boundary."""
    if not str(value).strip().lower().startswith('multipart/'):raise ValueError('A MIME envelope requires a multipart content type')
    boundary=message.get_boundary()
    media=re.sub(r';\s*boundary\s*=\s*(?:"[^"]*"|[^;]*)','',str(value),flags=re.I).strip().rstrip('; ')
    set_content_type(message,f'{media}; boundary="{boundary}"')

def mime_message(envelope,limit,depth=0,budget=None):
    if depth>8:raise ValueError('MIME nesting exceeds 8 levels')
    if not isinstance(envelope,dict):raise ValueError('mimeEnvelopeElement must be an object')
    budget=budget if budget is not None else [0,0,{}]
    parts=repeating(envelope.get('mimePart')) or []
    if isinstance(parts,dict):parts=[parts]
    if not isinstance(parts,list) or not parts:raise ValueError('mimeEnvelopeElement requires at least one mimePart')
    message=Message(policy=policy.SMTP);set_content_type(message,'multipart/mixed; boundary="mina-'+uuid.uuid4().hex+'"')
    for part in parts:
        budget[0]+=1
        if budget[0]>256 or not isinstance(part,dict):raise ValueError('MIME envelope requires valid parts (maximum 256)')
        alternatives=[key for key in ('binaryContent','textContent','fileName','mimeEnvelopeElement') if key in part and part[key] is not None]
        if len(alternatives)!=1:raise ValueError('Each mimePart requires exactly one of binaryContent, textContent, fileName or mimeEnvelopeElement')
        choice=alternatives[0];headers=header_values(part.get('mimeHeaders') or {})
        if choice=='mimeEnvelopeElement':
            child=mime_message(part[choice],limit,depth+1,budget)
            if headers.get('content-type'):set_multipart_type(child,headers['content-type'])
            headers.pop('content-type',None)
        else:
            value=part[choice]
            if choice=='fileName':
                with Path(str(value)).expanduser().open('rb') as source:raw=source.read(limit+1)
            elif choice=='binaryContent':raw=bytes(value) if isinstance(value,(bytes,bytearray,list)) else base64.b64decode(str(value),validate=True)
            else:raw=utf8_bytes(str(value),'The MIME text part')
            budget[1]+=len(raw)
            if budget[1]>limit:raise ValueError('MIME attachment body limit exceeded')
            child=Message(policy=policy.SMTP);set_content_type(child,headers.pop('content-type',None) or ('text/plain; charset=utf-8' if choice=='textContent' else 'application/octet-stream'));child.set_payload(raw)
            transfer=str(headers.pop('content-transfer-encoding','base64')).lower()
            if transfer=='base64':encoders.encode_base64(child)
            elif transfer in ('quoted-printable','binary','8bit','7bit'):
                # The email writer rewrites line ends and drops 8-bit bytes. Write a mark, and put the exact content in its place.
                if transfer=='quoted-printable':raw=binascii.b2a_qp(raw,quotetabs=True,istext=False).replace(b'=\n',b'=\r\n')
                mark='mina-part-'+uuid.uuid4().hex
                budget[2][mark.encode()]=raw
                child.set_payload(mark);child['Content-Transfer-Encoding']=transfer
            else:raise ValueError('Unsupported MIME content-transfer-encoding')
        for key,value in headers.items():
            if '\r' in key+str(value) or '\n' in key+str(value):raise ValueError('Invalid MIME header')
            for text in value if isinstance(value,list) else [value]:
                text=wire_text(text)
                if not text.isascii():
                    # HTTP receivers expect the UTF-8 name as browsers send it, not the =?utf-8?...?= form of e-mail.
                    mark='mina-part-'+uuid.uuid4().hex
                    budget[2][mark.encode()]=utf8_bytes(text,f'MIME header {key}')
                    text=mark
                child[key]=text
        message.attach(child)
    return message

def mime_body(envelope,limit,body=None,body_type='application/json'):
    marks={}
    message=mime_message(envelope,limit,budget=[0,0,marks])
    if body_type.strip().lower().startswith('multipart/'):
        set_multipart_type(message,body_type)
        root=message.get_param('type')
        body_type=root if isinstance(root,str) and '/' in root and not root.lower().startswith('multipart/') else 'application/json'
    if body is not None:
        part=Message(policy=policy.SMTP);set_content_type(part,body_type);part.set_payload(bytes(body) if isinstance(body,(bytes,bytearray)) else dumps_exact(body).encode() if isinstance(body,(dict,list,bool,int,float,Decimal)) else str(body).encode());encoders.encode_base64(part);message.set_payload([part,*message.get_payload()])
    raw=message.as_bytes().split(b'\r\n\r\n',1)[1]
    if marks:raw=re.sub(rb'mina-part-[0-9a-f]{32}',lambda found:marks.get(found[0],found[0]),raw)
    if len(raw)>limit:raise ValueError('MIME request body limit exceeded')
    return raw,message['Content-Type']

class _WirePolicy(policy.EmailPolicy):
    """Header bytes above ASCII are read (UTF-8, else Latin-1) instead of becoming U+FFFD: a file name of a browser form."""
    def header_source_parse(self, sourcelines):
        name, value = super().header_source_parse(sourcelines)
        if not value.isascii():
            value = header_text(value.encode('ascii', 'surrogateescape'))
        return name, value


class _Part(EmailMessage):
    """A part whose attached message (message/rfc822) stays the bytes that were sent, not a parsed copy."""
    opaque = True

    def get_content_type(self):
        media = super().get_content_type()
        return 'application/octet-stream' if self.opaque and media.startswith('message/') else media


def parse_mime_entity(content_type, raw):
    message = BytesParser(_Part, policy=_WirePolicy()).parsebytes(
        ('Content-Type: ' + content_type + '\r\nMIME-Version: 1.0\r\n\r\n').encode() + raw
    )
    for part in message.walk(): part.opaque = False
    return message


def response_encoding(response,raw):
    return (response.charset_encoding and response.encoding) or xml_encoding(raw,response.headers.get('content-type',''))


def response_tree(response,raw,*,mime=None,has_body=True):
    headers=response.headers;group={key.lower():headers.get_list(key) if len(headers.get_list(key))>1 else value for key,value in headers.items()}
    for name in ('Allow','Content-Type','Content-Length','Content-Encoding','Date','Location','Set-Cookie','Pragma'):
        if name.lower() in group:group[name]=headers.get_list(name) if name in ('Allow','Set-Cookie') else group[name.lower()]
    group['DynamicHeaders']=[{'name':key,'value':value} for key,value in headers.multi_items()]
    result={'statusLine':{'httpVersion':response.http_version,'statusCode':response.status_code,'reasonPhrase':response.reason_phrase},'Headers':group,'body':None}
    if raw is None:
        return result
    result.update(asciiContent=decode_received(raw,response_encoding(response,raw)),binaryContent=base64.b64encode(raw).decode())
    if has_body and 'multipart/' in headers.get('content-type','').lower():
        message=mime if mime is not None else parse_mime_entity(headers['content-type'],raw);count=[0]
        def unpack(message,depth=0):
            if depth>8:raise ValueError('MIME response nesting exceeds 8 levels')
            parts=[]
            for part in message.iter_parts():
                count[0]+=1
                if count[0]>256:raise ValueError('MIME response exceeds 256 parts')
                value={'mimeHeaders':{key.lower():value for key,value in part.items()}}
                # Attachment names are remote metadata, never local filesystem paths.
                filename = part.get_filename()
                if filename:
                    filename = re.sub(r'[\x00-\x1f\x7f]', '', filename.replace('\\', '/').rsplit('/', 1)[-1])
                    if filename not in ('', '.', '..'):
                        value['fileName'] = filename
                if part.is_multipart():value['mimeEnvelopeElement']=unpack(part,depth+1)
                else:
                    payload=part.get_payload(decode=True) or b''
                    if part.get_content_maintype()=='text':value['textContent']=decode_received(payload,part.get_content_charset())
                    else:value['binaryContent']=base64.b64encode(payload).decode()
                parts.append(value)
            return {'mimePart':parts}
        result['mimeEnvelopeElement']=unpack(message)
    return result
