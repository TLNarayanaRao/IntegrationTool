"""Security activities: JWT sign/verify, payload encryption and detached signatures.

Keys, secrets and passphrases arrive in resolved Configuration fields that
Studio binds to protected environment properties (``${properties.name}``).
Configuration values are not recorded as activity input, so the runtime
refuses inline literals and input mappings for those fields. Outputs, faults
and logs never contain key material, and a failed decryption never returns
partial plaintext.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from decimal import Decimal

from .faults import MinaFault
from .json_exact import canonical_json, dumps_exact, loads_exact

OPERATIONS = frozenset({'jwt_sign', 'jwt_verify', 'encrypt_payload', 'decrypt_payload', 'sign_payload', 'verify_signature'})
CONFIGURATION = 'SECURITY_CONFIGURATION'
MAX_BYTES = 64 * 1024 * 1024
MAX_TOKEN_BYTES = 64 * 1024
MIN_HMAC_BYTES = 32
JWT_ALGORITHMS = ('HS256', 'HS384', 'HS512', 'RS256', 'RS384', 'RS512', 'PS256', 'ES256', 'ES384', 'EdDSA')
SIGNATURE_ALGORITHMS = ('HMAC-SHA256', 'HMAC-SHA512', 'RSA-PSS-SHA256', 'RSA-PSS-SHA512',
                        'ECDSA-SHA256', 'ECDSA-SHA384', 'Ed25519')
ENVELOPE_ALGORITHMS = {'A256GCM': 'AES-256-GCM', 'RSA-OAEP-256+A256GCM': 'RSA-OAEP-256'}
CONTENT_TYPES = ('json', 'text', 'binary')
# Configuration fields that carry secrets. They must be bound to a property.
SECRET_FIELDS = {
    'jwt_sign': ('jwtSecret', 'privateKey', 'privateKeyPassphrase'),
    'jwt_verify': ('jwtSecret',),
    'encrypt_payload': ('encryptionSecret',),
    'decrypt_payload': ('encryptionSecret', 'privateKey', 'privateKeyPassphrase'),
    'sign_payload': ('signingSecret', 'privateKey', 'privateKeyPassphrase'),
    'verify_signature': ('signingSecret',),
}


def _fault(message, fault_type=CONFIGURATION, **details):
    return MinaFault(message, fault_type=fault_type, details=details)


def check_secret_bindings(operation, raw_config):
    """Reject inline secrets and secrets supplied through recorded input mappings."""
    raw_config = raw_config or {}
    mappings = raw_config.get('inputMappings') or {}
    for field in SECRET_FIELDS.get(operation, ()):
        if isinstance(mappings, dict) and field in mappings:
            raise _fault(f'{field} must be set in Configuration, not Input: mapped inputs are recorded with the activity',
                         field=field)
        value = raw_config.get(field)
        if value in (None, ''):
            continue
        if not isinstance(value, str) or '${' not in value:
            raise _fault(f'Bind {field} to a protected environment property such as ${{properties.name}}; '
                         'inline secrets are not accepted', field=field)


def execute(operation, config, payload, raw_config=None):
    if raw_config is not None:
        check_secret_bindings(operation, raw_config)
    handler = {'jwt_sign': lambda: _jwt_sign(config),
               'jwt_verify': lambda: _jwt_verify(config, payload),
               'encrypt_payload': lambda: _encrypt(config, payload),
               'decrypt_payload': lambda: _decrypt(config, payload),
               'sign_payload': lambda: _sign(config, payload),
               'verify_signature': lambda: _verify(config, payload)}.get(operation)
    if handler is None:
        raise _fault(f'Unsupported security operation {operation}')
    return handler()


# ---------------------------------------------------------------- helpers

def _text(config, key, default=''):
    value = config.get(key)
    return default if value is None else str(value).strip()


def _flag(value, default=False):
    if value is None or value == '':
        return default
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _integer(config, key, default, minimum, maximum):
    value = config.get(key)
    if value is None or value == '':
        return default
    try:
        if isinstance(value, bool):
            raise ValueError
        number = Decimal(str(value).strip())
        if number != number.to_integral_value():
            raise ValueError
        number = int(number)
    except (ValueError, ArithmeticError):
        raise _fault(f'{key} must be a whole number') from None
    if not minimum <= number <= maximum:
        raise _fault(f'{key} must be between {minimum} and {maximum}')
    return number


def _object(value, label):
    if value in (None, ''):
        return {}
    if isinstance(value, str):
        try:
            value = loads_exact(value)
        except ValueError:
            raise _fault(f'{label} must be a JSON object') from None
    if not isinstance(value, dict):
        raise _fault(f'{label} must be a JSON object')
    return dict(value)


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _b64decode(value, label, fault_type=CONFIGURATION):
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode('ascii', 'replace')
    text = re.sub(r'\s+', '', str(value or ''))
    if not text or not re.fullmatch(r'[A-Za-z0-9+/_-]*={0,2}', text):
        raise _fault(f'{label} must be Base64 text', fault_type)
    text = text.rstrip('=').replace('-', '+').replace('_', '/')
    try:
        return base64.b64decode(text + '=' * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise _fault(f'{label} must be Base64 text', fault_type) from None


def canonical_bytes(payload, content_base64=None, mapped=False):
    """Bytes that are signed or encrypted, and their content type.

    Text is UTF-8, bytes are used verbatim and JSON values use canonical JSON:
    sorted keys, no insignificant whitespace and exact decimals.
    """
    if mapped and content_base64 == '':
        data, kind = b'', 'binary'  # an empty file, not a reason to take the payload
    elif content_base64 not in (None, ''):
        data, kind = _b64decode(content_base64, 'contentBase64'), 'binary'
    elif isinstance(payload, (bytes, bytearray, memoryview)):
        data, kind = bytes(payload), 'binary'
    elif isinstance(payload, str):
        data, kind = payload.encode('utf-8'), 'text'
    else:
        try:
            data = canonical_json(payload).encode('utf-8')
        except (TypeError, ValueError) as error:
            raise _fault(f'Payload cannot be serialized as canonical JSON: {error}') from None
        kind = 'json'
    if len(data) > MAX_BYTES:
        raise _fault('Payload exceeds the 64 MiB security activity limit')
    return data, kind


def _content(config, payload):
    return canonical_bytes(payload, config.get('contentBase64'), 'contentBase64' in (config.get('inputMappings') or {}))


def _pem(value, label):
    text = str(value or '').strip()
    if not text:
        raise _fault(f'Bind {label} to a protected environment property')
    if '\\n' in text and '\n' not in text:
        text = text.replace('\\n', '\n')  # Single-line properties often escape newlines.
    if '-----BEGIN' not in text:
        raise _fault(f'{label} must be PEM text')
    return text.encode('utf-8')


def _private_key(config):
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    data = _pem(config.get('privateKey'), 'privateKey')
    passphrase = config.get('privateKeyPassphrase')
    password = str(passphrase).encode('utf-8') if passphrase not in (None, '') else None
    try:
        return serialization.load_pem_private_key(data, password=password)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise _fault('Private key could not be loaded; check the PEM text and passphrase') from None


def _public_key(config, key='publicKey'):
    from cryptography import x509
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    data = _pem(config.get(key), key)
    try:
        if b'-----BEGIN CERTIFICATE-----' in data:
            return x509.load_pem_x509_certificate(data).public_key()
        return serialization.load_pem_public_key(data)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise _fault(f'{key} could not be loaded; supply a PEM public key or X.509 certificate') from None


def _hmac_secret(config, key, label, algorithm=''):
    raw = config.get(key)
    secret = raw if isinstance(raw, (bytes, bytearray)) else str(raw or '').encode('utf-8')
    if not secret:
        raise _fault(f'Bind {label} to a protected environment property')
    if b'-----BEGIN' in secret:
        raise _fault(f'{label} is a PEM key; HMAC algorithms require a shared secret')
    # RFC 7518 3.2: the key must be at least as long as the hash output.
    minimum = max(MIN_HMAC_BYTES, 64 if algorithm.endswith('512') else 48 if algorithm.endswith('384') else 0)
    if len(secret) < minimum:
        raise _fault(f'{label} must be at least {minimum} bytes for {algorithm or "HMAC"}')
    return bytes(secret)


def _key_family(key):
    from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa
    if isinstance(key, (rsa.RSAPrivateKey, rsa.RSAPublicKey)):
        return 'RSA', key.key_size
    if isinstance(key, (ec.EllipticCurvePrivateKey, ec.EllipticCurvePublicKey)):
        return 'EC', key.curve.name
    if isinstance(key, (ed25519.Ed25519PrivateKey, ed25519.Ed25519PublicKey)):
        return 'Ed25519', 256
    if isinstance(key, (ed448.Ed448PrivateKey, ed448.Ed448PublicKey)):
        return 'Ed448', 456
    return type(key).__name__, 0


def _require_key(key, algorithm):
    """Bind the algorithm to the key type to prevent algorithm confusion."""
    family, size = _key_family(key)
    expected = {'RS': 'RSA', 'PS': 'RSA', 'RSA-PSS': 'RSA', 'ES': 'EC', 'ECDSA': 'EC'}
    if algorithm == 'EdDSA':
        valid = family in ('Ed25519', 'Ed448')
    elif algorithm == 'Ed25519':
        valid = family == 'Ed25519'
    elif algorithm in ('ES256', 'ECDSA-SHA256'):
        valid = (family, size) == ('EC', 'secp256r1')
    elif algorithm in ('ES384', 'ECDSA-SHA384'):
        valid = (family, size) == ('EC', 'secp384r1')
    else:
        prefix = next((item for item in ('RSA-PSS', 'RS', 'PS') if algorithm.startswith(item)), '')
        valid = family == expected.get(prefix)
    if not valid:
        raise _fault(f'The configured key does not match algorithm {algorithm}')
    if family == 'RSA' and size < 2048:
        raise _fault('RSA keys must be at least 2048 bits')


def _key_id(config):
    kid = _text(config, 'keyId')
    if len(kid) > 256:
        raise _fault('keyId must be at most 256 characters')
    return kid


# ---------------------------------------------------------------- JWT

def _algorithm_list(value):
    items = value if isinstance(value, (list, tuple)) else re.split(r'[\s,]+', str(value or ''))
    return [str(item).strip() for item in items if str(item).strip()]


def _jwt_sign(config):
    import jwt
    algorithm = _text(config, 'jwtAlgorithm', 'RS256') or 'RS256'
    if algorithm.lower() == 'none':
        raise _fault('JWT algorithm none is not permitted')
    if algorithm not in JWT_ALGORITHMS:
        raise _fault(f'Unsupported JWT algorithm {algorithm}')
    if algorithm.startswith('HS'):
        key = _hmac_secret(config, 'jwtSecret', 'jwtSecret', algorithm)
    else:
        key = _private_key(config)
        _require_key(key, algorithm)
    claims = _object(config.get('claims'), 'Custom claims')
    headers = _object(config.get('jwtHeaders'), 'Custom headers')
    if any(name.lower() in ('alg', 'crit') for name in headers):
        raise _fault('Custom headers cannot set alg or crit')
    now = int(time.time())
    lifetime = _integer(config, 'expiresInSeconds', 300, 0, 31536000)
    not_before = config.get('notBeforeSeconds')
    registered = {
        'iss': _text(config, 'issuer'), 'sub': _text(config, 'subject'), 'jti': _text(config, 'jwtId'),
    }
    for name, value in registered.items():
        if value:
            claims[name] = value
    audience = config.get('audience')
    if isinstance(audience, (list, tuple)):
        values = [str(item).strip() for item in audience if str(item).strip()]
        if values:
            claims['aud'] = values if len(values) > 1 else values[0]
    elif str(audience or '').strip():
        claims['aud'] = str(audience).strip()
    if _flag(config.get('includeIssuedAt'), True):
        claims['iat'] = now
    if lifetime:
        claims['exp'] = now + lifetime
    if not_before not in (None, ''):
        claims['nbf'] = now + _integer(config, 'notBeforeSeconds', 0, -86400, 31536000)
    if not claims.get('jti') and _flag(config.get('generateJwtId'), True):
        claims['jti'] = uuid.uuid4().hex
    kid = _key_id(config)
    if kid:
        headers['kid'] = kid
    try:
        body = dumps_exact(claims, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (TypeError, ValueError) as error:
        raise _fault(f'JWT claims must be JSON values: {error}') from None
    try:
        token = jwt.PyJWS().encode(body, key, algorithm=algorithm, headers=headers or None)
    except (jwt.PyJWTError, ValueError, TypeError):
        raise _fault('The JWT could not be signed with the configured key and algorithm') from None
    return {'token': token, 'algorithm': algorithm, 'keyId': kid,
            'header': jwt.get_unverified_header(token), 'claims': claims, 'expiresAt': claims.get('exp')}


def _jwt_token(config, payload):
    token = config.get('token')
    if token in (None, ''):
        token = payload
    if isinstance(token, (bytes, bytearray)):
        try:
            token = bytes(token).decode('ascii')
        except UnicodeDecodeError:
            raise _fault('Token is not a compact JWT', 'JWT_INVALID') from None
    if not isinstance(token, str):
        raise _fault('Map a compact JWT to token', 'JWT_INVALID')
    token = re.sub(r'^\s*bearer\s+', '', token, flags=re.I).strip()
    if len(token) > MAX_TOKEN_BYTES or token.count('.') != 2:
        raise _fault('Token is not a compact JWT', 'JWT_INVALID')
    return token


def _jwks_key(config, token, algorithm):
    from .http_policy import jwks_key
    url = _text(config, 'jwksUrl')
    if not url:
        raise _fault('JWKS URL is required when the key source is jwks')
    if algorithm == 'EdDSA':
        raise _fault('JWKS discovery supports RSA and EC algorithms; use a static Ed25519 public key for EdDSA')
    settings = {'_httpScope': 'mina-jwt-verify', 'jwtJwksUrl': url, 'jwtAlgorithm': algorithm,
                'jwtJwksCacheSeconds': _integer(config, 'jwksCacheSeconds', 300, 1, 86400),
                'jwtJwksRefreshSeconds': _integer(config, 'jwksRefreshSeconds', 10, 1, 300),
                'jwtJwksTimeoutSeconds': 5}
    if _text(config, 'jwksCaFile'):
        settings['certificateAuthorityFile'] = _text(config, 'jwksCaFile')
    try:
        return jwks_key(settings, token)
    except MinaFault:
        raise
    except Exception as error:
        message, kind = str(error), getattr(error, 'fault_type', '')
        if 'not found' in message:
            raise _fault('No JWKS key matches the token kid', 'JWT_SIGNATURE') from None
        if 'not accepted' in message:
            raise _fault('Token kid or algorithm is not accepted by the JWKS policy', 'JWT_INVALID') from None
        if kind == 'HTTP_CONFIGURATION':
            raise _fault(f'JWKS configuration is invalid: {message}') from None
        raise _fault('JWKS key discovery is unavailable', 'JWT_KEY_UNAVAILABLE') from None


def _jwt_verify(config, payload):
    import jwt
    allowed = _algorithm_list(config.get('allowedAlgorithms'))
    if not allowed:
        raise _fault('Allowed algorithms are required for JWT verification')
    if any(item.lower() == 'none' for item in allowed):
        raise _fault('JWT algorithm none is not permitted')
    unknown = [item for item in allowed if item not in JWT_ALGORITHMS]
    if unknown:
        raise _fault(f'Unsupported JWT algorithms: {", ".join(unknown)}')
    if len({item.startswith('HS') for item in allowed}) > 1:
        raise _fault('Do not mix HMAC and public-key algorithms in one verification policy')
    source = (_text(config, 'keySource') or ('jwks' if _text(config, 'jwksUrl') else 'static')).lower()
    if source not in ('static', 'jwks'):
        raise _fault('keySource must be static or jwks')
    if source == 'jwks' and allowed[0].startswith('HS'):
        raise _fault('JWKS key discovery requires public-key algorithms')
    token = _jwt_token(config, payload)
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise _fault('Token header is not valid', 'JWT_INVALID') from None
    algorithm = header.get('alg')
    if not isinstance(algorithm, str) or algorithm not in allowed:
        raise _fault('Token algorithm is not allowed', 'JWT_INVALID', algorithm=str(algorithm)[:32])
    if source == 'jwks':
        key = _jwks_key(config, token, algorithm)
    elif algorithm.startswith('HS'):
        key = _hmac_secret(config, 'jwtSecret', 'jwtSecret', algorithm)
    else:
        key = _public_key(config)
        _require_key(key, algorithm)
    required = _algorithm_list(config.get('requiredClaims'))
    if _flag(config.get('requireExpiration'), True) and 'exp' not in required:
        required.append('exp')
    audience = [item for item in _algorithm_list(config.get('audience'))]
    issuer = _text(config, 'issuer')
    leeway = _integer(config, 'leewaySeconds', 0, 0, 3600)
    try:
        decoded = jwt.decode_complete(token, key, algorithms=[algorithm],
                                      audience=(audience[0] if len(audience) == 1 else audience) or None,
                                      issuer=issuer or None, leeway=leeway,
                                      options={'require': required, 'verify_signature': True})
    except jwt.ExpiredSignatureError:
        raise _fault('Token has expired', 'JWT_EXPIRED') from None
    except jwt.InvalidSignatureError:
        raise _fault('Token signature verification failed', 'JWT_SIGNATURE') from None
    except jwt.InvalidKeyError:
        raise _fault('The configured key cannot verify this token') from None
    except jwt.PyJWTError as error:
        raise _fault(f'Token is not valid: {error}', 'JWT_INVALID') from None
    claims = decoded['payload']
    return {'valid': True, 'claims': claims, 'header': decoded['header'], 'algorithm': algorithm,
            'keyId': str(decoded['header'].get('kid') or ''), 'subject': claims.get('sub'),
            'expiresAt': claims.get('exp')}


# ---------------------------------------------------------------- encryption

def _aes_key(config):
    raw = _text(config, 'encryptionSecret')
    if not raw:
        raise _fault('Bind encryptionSecret to a protected environment property')
    key = None
    if re.fullmatch(r'[0-9a-fA-F]{64}', raw):
        key = bytes.fromhex(raw)
    else:
        try:
            key = _b64decode(raw, 'encryptionSecret')
        except MinaFault:
            key = None
    if key is None or len(key) != 32:
        raise _fault('encryptionSecret must be 32 bytes encoded as Base64 or 64 hexadecimal characters')
    return key


def _aad(config):
    value = config.get('aad')
    if value in (None, ''):
        return b''
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode('utf-8')
    return canonical_bytes(value)[0]


def _header_bytes(header):
    return json.dumps(header, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def _associated(header, aad):
    # The envelope header is authenticated, so kid, alg or cty cannot be swapped.
    return _header_bytes(header) + b'.' + aad


def _encrypt(config, payload):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    plaintext, content_type = _content(config, payload)
    mode = _text(config, 'encryptionMode', 'AES-256-GCM') or 'AES-256-GCM'
    kid = _key_id(config)
    if mode == 'AES-256-GCM':
        key, wrapped, algorithm = _aes_key(config), None, 'A256GCM'
    elif mode == 'RSA-OAEP-256':
        recipient = _public_key(config, 'recipientPublicKey')
        if not isinstance(recipient, rsa.RSAPublicKey):
            raise _fault('RSA-OAEP-256 requires an RSA recipient public key')
        _require_key(recipient, 'RS256')
        key, algorithm = AESGCM.generate_key(bit_length=256), 'RSA-OAEP-256+A256GCM'
        wrapped = recipient.encrypt(key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                                      algorithm=hashes.SHA256(), label=None))
    else:
        raise _fault('encryptionMode must be AES-256-GCM or RSA-OAEP-256')
    header = {'v': 1, 'alg': algorithm, 'kid': kid, 'cty': content_type}
    iv = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(iv, plaintext, _associated(header, _aad(config)))
    envelope = {**header, **({'ek': _b64url(wrapped)} if wrapped else {}), 'iv': _b64url(iv), 'ct': _b64url(ciphertext)}
    form = (_text(config, 'envelopeFormat', 'json') or 'json').lower()
    if form == 'json':
        result = envelope
    elif form == 'base64':
        result = base64.b64encode(_header_bytes(envelope)).decode('ascii')
    elif form == 'compact':
        result = '.'.join((_b64url(_header_bytes(header)), envelope.get('ek', ''), envelope['iv'], envelope['ct']))
    else:
        raise _fault('envelopeFormat must be json, base64 or compact')
    return {'envelope': result, 'algorithm': algorithm, 'keyId': kid, 'contentType': content_type,
            'envelopeFormat': form}


def _malformed():
    return _fault('Encrypted envelope is malformed', 'DECRYPTION_FAILED')


def parse_envelope(value):
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode('ascii')
        except UnicodeDecodeError:
            raise _malformed() from None
    try:
        if isinstance(value, str):
            text = value.strip()
            if len(text) > MAX_BYTES * 2:
                raise _malformed()
            if text.startswith('{'):
                value = json.loads(text)
            elif text.count('.') == 3:
                segments = text.split('.')
                value = {**json.loads(_b64decode(segments[0], 'header', 'DECRYPTION_FAILED')),
                         'iv': segments[2], 'ct': segments[3], **({'ek': segments[1]} if segments[1] else {})}
            else:
                value = json.loads(_b64decode(text, 'envelope', 'DECRYPTION_FAILED'))
    except (ValueError, UnicodeDecodeError):
        raise _malformed() from None
    if not isinstance(value, dict) or value.get('v') != 1 or value.get('alg') not in ENVELOPE_ALGORITHMS \
            or value.get('cty') not in CONTENT_TYPES or not isinstance(value.get('kid', ''), str) \
            or not all(isinstance(value.get(name), str) for name in ('iv', 'ct')) \
            or ('ek' in value) != (value['alg'] != 'A256GCM'):
        raise _malformed()
    return value


def _decrypt(config, payload):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    source = config.get('envelope')
    envelope = parse_envelope(payload if source in (None, '') else source)
    expected = _key_id(config)
    if expected and envelope.get('kid', '') != expected:
        raise _fault('Envelope key ID does not match the expected key ID', 'DECRYPTION_FAILED')
    header = {'v': 1, 'alg': envelope['alg'], 'kid': envelope.get('kid', ''), 'cty': envelope['cty']}
    failed = _fault('Decryption failed: wrong key, wrong associated data or a modified envelope', 'DECRYPTION_FAILED')
    if envelope['alg'] == 'A256GCM':
        key = _aes_key(config)
    else:
        private = _private_key(config)
        if not isinstance(private, rsa.RSAPrivateKey):
            raise _fault('RSA-OAEP-256 envelopes require an RSA private key')
        try:
            key = private.decrypt(_b64decode(envelope['ek'], 'ek', 'DECRYPTION_FAILED'),
                                  padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
        except ValueError:
            raise failed from None
        if len(key) != 32:
            raise failed
    iv = _b64decode(envelope['iv'], 'iv', 'DECRYPTION_FAILED')
    ciphertext = _b64decode(envelope['ct'], 'ct', 'DECRYPTION_FAILED')
    if len(iv) != 12 or len(ciphertext) < 16:
        raise _malformed()
    try:
        plaintext = AESGCM(key).decrypt(iv, ciphertext, _associated(header, _aad(config)))
    except (InvalidTag, ValueError):
        raise failed from None
    result = {'algorithm': envelope['alg'], 'keyId': header['kid'], 'contentType': header['cty']}
    if header['cty'] == 'binary':
        return {**result, 'contentBase64': base64.b64encode(plaintext).decode('ascii')}
    try:
        text = plaintext.decode('utf-8')
        return {**result, 'payload': loads_exact(text) if header['cty'] == 'json' else text}
    except ValueError:
        raise failed from None


# ---------------------------------------------------------------- detached signatures

def _hash(algorithm):
    from cryptography.hazmat.primitives import hashes
    return hashes.SHA512() if algorithm.endswith('512') else hashes.SHA384() if algorithm.endswith('384') else hashes.SHA256()


def _signature_algorithm(config):
    algorithm = _text(config, 'signatureAlgorithm', 'HMAC-SHA256') or 'HMAC-SHA256'
    if algorithm not in SIGNATURE_ALGORITHMS:
        raise _fault(f'Unsupported signature algorithm {algorithm}')
    return algorithm


def _encode_signature(data, encoding):
    if encoding == 'hex':
        return data.hex()
    if encoding == 'base64url':
        return _b64url(data)
    return base64.b64encode(data).decode('ascii')


def _signature_encoding(config):
    encoding = (_text(config, 'signatureEncoding', 'base64') or 'base64').lower()
    if encoding not in ('base64', 'base64url', 'hex'):
        raise _fault('signatureEncoding must be base64, base64url or hex')
    return encoding


def _sign(config, payload):
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    data, content_type = _content(config, payload)
    algorithm, encoding = _signature_algorithm(config), _signature_encoding(config)
    if algorithm.startswith('HMAC'):
        secret = _hmac_secret(config, 'signingSecret', 'signingSecret')
        signature = hmac.new(secret, data, hashlib.sha512 if algorithm.endswith('512') else hashlib.sha256).digest()
    else:
        key = _private_key(config)
        _require_key(key, algorithm)
        if algorithm.startswith('RSA-PSS'):
            digest = _hash(algorithm)
            signature = key.sign(data, padding.PSS(mgf=padding.MGF1(digest), salt_length=padding.PSS.DIGEST_LENGTH), digest)
        elif algorithm.startswith('ECDSA'):
            signature = key.sign(data, ec.ECDSA(_hash(algorithm)))
        else:
            signature = key.sign(data)
    return {'signature': _encode_signature(signature, encoding), 'algorithm': algorithm, 'keyId': _key_id(config),
            'contentType': content_type, 'contentDigest': 'sha256:' + hashlib.sha256(data).hexdigest()}


def _decode_signature(value, encoding):
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode('ascii', 'replace')
    text = str(value or '').strip()
    if not text:
        raise _fault('Map the detached signature to signature', 'SIGNATURE_INVALID')
    if encoding == 'hex':
        if not re.fullmatch(r'(?:[0-9a-fA-F]{2})+', text):
            raise _fault('Signature is not hexadecimal text', 'SIGNATURE_INVALID')
        return bytes.fromhex(text)
    return _b64decode(text, 'signature', 'SIGNATURE_INVALID')


def _verify(config, payload):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    data, content_type = _content(config, payload)
    algorithm, encoding = _signature_algorithm(config), _signature_encoding(config)
    fail = _flag(config.get('failOnInvalid'), True)
    result = {'algorithm': algorithm, 'keyId': _key_id(config), 'contentType': content_type,
              'contentDigest': 'sha256:' + hashlib.sha256(data).hexdigest()}
    if algorithm.startswith('HMAC'):
        secret = _hmac_secret(config, 'signingSecret', 'signingSecret')
    else:
        key = _public_key(config)
        _require_key(key, algorithm)
    try:
        signature = _decode_signature(config.get('signature'), encoding)
        if algorithm.startswith('HMAC'):
            expected = hmac.new(secret, data, hashlib.sha512 if algorithm.endswith('512') else hashlib.sha256).digest()
            if not hmac.compare_digest(expected, signature):
                raise InvalidSignature()
        elif algorithm.startswith('RSA-PSS'):
            digest = _hash(algorithm)
            key.verify(signature, data, padding.PSS(mgf=padding.MGF1(digest), salt_length=padding.PSS.AUTO), digest)
        elif algorithm.startswith('ECDSA'):
            key.verify(signature, data, ec.ECDSA(_hash(algorithm)))
        else:
            key.verify(signature, data)
    except (InvalidSignature, ValueError, MinaFault) as error:
        if isinstance(error, MinaFault) and error.fault_type != 'SIGNATURE_INVALID':
            raise
        if fail:
            raise _fault('Signature verification failed', 'SIGNATURE_INVALID') from None
        return {**result, 'valid': False, 'payload': payload}
    return {**result, 'valid': True, 'payload': payload}
