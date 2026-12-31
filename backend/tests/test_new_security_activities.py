"""Security and data-quality activities with real cryptography.

Covers JWT sign/verify (every algorithm, tampering, time claims, alg=none,
HS/RS confusion and a local HTTPS JWKS with key rotation), AES-256-GCM and
RSA-OAEP envelopes, detached signatures, PII masking and document validation,
then runs the activities through the Studio runtime with a typed Catch and
through an exported engine. No external server is contacted.
"""
import asyncio
import base64
import copy
import datetime
import hmac
import ipaddress
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.x509.oid import NameOID

from app import data_quality, security_activities as security
from app.faults import MinaFault
from app.models import Project, SchemaAsset
from app.runtime import WorkflowRuntime

HMAC_SECRET = 'unit-test-hmac-secret-0123456789abcdef-0123456789abcdef-0123456789'  # 64+ bytes for HS512
AES_KEY = base64.b64encode(bytes(range(32))).decode()


def pem_private(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def pem_public(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode()


RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
RSA_KEY_2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC256 = ec.generate_private_key(ec.SECP256R1())
EC384 = ec.generate_private_key(ec.SECP384R1())
ED25519 = ed25519.Ed25519PrivateKey.generate()
JWT_KEYS = {'RS256': RSA_KEY, 'RS384': RSA_KEY, 'RS512': RSA_KEY, 'PS256': RSA_KEY,
            'ES256': EC256, 'ES384': EC384, 'EdDSA': ED25519}


def fault_of(callable_, *args, **kwargs):
    try:
        callable_(*args, **kwargs)
    except MinaFault as error:
        return error
    raise AssertionError('expected a MinaFault')


def sign(algorithm='HS256', **config):
    base = {'jwtAlgorithm': algorithm}
    if algorithm.startswith('HS'):
        base['jwtSecret'] = HMAC_SECRET
    else:
        base['privateKey'] = pem_private(JWT_KEYS[algorithm])
    return security.execute('jwt_sign', {**base, **config}, None)


def verify(token, algorithm='HS256', **config):
    base = {'allowedAlgorithms': algorithm}
    if algorithm.startswith('HS'):
        base['jwtSecret'] = HMAC_SECRET
    else:
        base['publicKey'] = pem_public(JWT_KEYS[algorithm])
    return security.execute('jwt_verify', {**base, **config}, token)


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


class JwtTests(unittest.TestCase):
    def test_every_algorithm_round_trips_and_detects_tampering(self):
        for algorithm in security.JWT_ALGORITHMS:
            with self.subTest(algorithm=algorithm):
                signed = sign(algorithm, issuer='mina', subject='order-7', audience='orders-api', keyId='k1',
                              claims={'amount': Decimal('12345678901234567.89'), 'roles': ['a']})
                self.assertEqual(signed['header']['alg'], algorithm)
                self.assertEqual(signed['header']['kid'], 'k1')
                self.assertNotIn('PRIVATE', json.dumps(signed, default=str))
                result = verify(signed['token'], algorithm, audience='orders-api', issuer='mina',
                                requiredClaims='sub,jti')
                self.assertTrue(result['valid'])
                self.assertEqual((result['claims']['sub'], result['keyId']), ('order-7', 'k1'))
                header, body, signature = signed['token'].split('.')
                claims = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
                self.assertIn('12345678901234567.89', base64.urlsafe_b64decode(body + '==').decode())
                claims['sub'] = 'order-8'
                tampered = '.'.join((header, b64url(json.dumps(claims).encode()), signature))
                self.assertEqual(fault_of(verify, tampered, algorithm, audience='orders-api').fault_type, 'JWT_SIGNATURE')

    def test_time_and_audience_claims(self):
        bearer = sign(expiresInSeconds=60, notBeforeSeconds=-120)
        token = jwt.encode({'exp': int(time.time()) - 60, 'aud': 'a'}, HMAC_SECRET, algorithm='HS256')
        self.assertEqual(fault_of(verify, token, 'HS256', audience='a').fault_type, 'JWT_EXPIRED')
        self.assertTrue(verify(token, 'HS256', audience='a', leewaySeconds=120)['valid'])
        future = jwt.encode({'exp': int(time.time()) + 600, 'nbf': int(time.time()) + 300}, HMAC_SECRET, algorithm='HS256')
        self.assertEqual(fault_of(verify, future, 'HS256').fault_type, 'JWT_INVALID')
        wrong_audience = sign(audience='billing')['token']
        error = fault_of(verify, wrong_audience, 'HS256', audience='orders')
        self.assertEqual(error.fault_type, 'JWT_INVALID')
        self.assertIn('audience', str(error).lower())
        self.assertEqual(fault_of(verify, sign(issuer='x')['token'], 'HS256', issuer='y').fault_type, 'JWT_INVALID')
        no_exp = sign(expiresInSeconds=0)['token']
        self.assertEqual(fault_of(verify, no_exp, 'HS256').fault_type, 'JWT_INVALID')
        self.assertTrue(verify(no_exp, 'HS256', requireExpiration=False)['valid'])
        self.assertTrue(verify('Bearer ' + bearer['token'], 'HS256')['valid'])
        self.assertLess(bearer['claims']['nbf'], bearer['claims']['iat'])

    def test_alg_none_and_algorithm_confusion_are_rejected(self):
        for none in ('none', 'None', 'NONE'):
            self.assertEqual(fault_of(security.execute, 'jwt_sign', {'jwtAlgorithm': none, 'jwtSecret': HMAC_SECRET},
                                      None).fault_type, 'SECURITY_CONFIGURATION')
        unsigned = b64url(b'{"alg":"none","typ":"JWT"}') + '.' + b64url(b'{"sub":"x","exp":9999999999}') + '.'
        self.assertEqual(fault_of(verify, unsigned, 'HS256').fault_type, 'JWT_INVALID')
        self.assertEqual(fault_of(verify, unsigned, 'RS256').fault_type, 'JWT_INVALID')
        self.assertEqual(fault_of(security.execute, 'jwt_verify', {'allowedAlgorithms': 'none'}, unsigned).fault_type,
                         'SECURITY_CONFIGURATION')
        # Classic confusion: HMAC-sign with the public RSA key as the "secret".
        public_pem = pem_public(RSA_KEY)
        header = b64url(b'{"alg":"HS256","typ":"JWT"}')
        body = b64url(json.dumps({'sub': 'attacker', 'exp': int(time.time()) + 600}).encode())
        mac = hmac.new(public_pem.encode(), f'{header}.{body}'.encode(), 'sha256').digest()
        forged = f'{header}.{body}.{b64url(mac)}'
        self.assertEqual(fault_of(verify, forged, 'RS256').fault_type, 'JWT_INVALID')
        mixed = {'allowedAlgorithms': 'RS256,HS256', 'publicKey': public_pem, 'jwtSecret': HMAC_SECRET}
        self.assertEqual(fault_of(security.execute, 'jwt_verify', mixed, forged).fault_type, 'SECURITY_CONFIGURATION')
        pem_secret = {'allowedAlgorithms': 'HS256', 'jwtSecret': public_pem}
        self.assertEqual(fault_of(security.execute, 'jwt_verify', pem_secret, forged).fault_type, 'SECURITY_CONFIGURATION')
        # A key of the wrong family cannot verify an RS token either.
        rs = sign('RS256')['token']
        wrong_family = {'allowedAlgorithms': 'RS256', 'publicKey': pem_public(EC256)}
        self.assertEqual(fault_of(security.execute, 'jwt_verify', wrong_family, rs).fault_type, 'SECURITY_CONFIGURATION')
        self.assertEqual(fault_of(sign, 'HS256', jwtSecret='short').fault_type, 'SECURITY_CONFIGURATION')
        self.assertEqual(fault_of(sign, 'HS512', jwtSecret='x' * 40).fault_type, 'SECURITY_CONFIGURATION')
        self.assertEqual(fault_of(sign, 'HS256', jwtHeaders={'alg': 'none'}).fault_type, 'SECURITY_CONFIGURATION')

    def test_inline_and_mapped_secrets_are_rejected(self):
        bound = {'jwtSecret': '${properties.jwt.secret}'}
        security.check_secret_bindings('jwt_sign', bound)
        self.assertEqual(fault_of(security.check_secret_bindings, 'jwt_sign', {'jwtSecret': HMAC_SECRET}).fault_type,
                         'SECURITY_CONFIGURATION')
        error = fault_of(security.check_secret_bindings, 'sign_payload', {'inputMappings': {'signingSecret': '${input.k}'}})
        self.assertIn('Configuration', str(error))
        self.assertNotIn(HMAC_SECRET, str(fault_of(security.check_secret_bindings, 'jwt_sign', {'jwtSecret': HMAC_SECRET})))
        data_quality._check_secret_binding({'maskSecret': '${properties.salt}'})
        self.assertEqual(fault_of(data_quality._check_secret_binding, {'maskSecret': 'inline-salt'}).fault_type,
                         'DATA_MASK_CONFIGURATION')


def self_signed_certificate(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
                   .not_valid_after(now + datetime.timedelta(hours=1))
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
                                                               x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
                   .sign(key, hashes.SHA256()))
    cert_path, key_path = Path(folder, 'jwks.crt'), Path(folder, 'jwks.key')
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_text(pem_private(key))
    return cert_path, key_path


class JwksServer:
    """Local HTTPS JWKS endpoint whose key set can be rotated by tests."""

    def __init__(self, folder):
        self.documents, self.requests = {}, 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests += 1
                document = owner.documents.get(self.path)
                body = json.dumps(document).encode() if document is not None else b'{}'
                self.send_response(200 if document is not None else 500)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.cert, key = self_signed_certificate(folder)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, key)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path):
        return f'https://127.0.0.1:{self.server.server_address[1]}{path}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def jwk(key, kid, algorithm):
    definition = (jwt.algorithms.RSAAlgorithm if algorithm[:2] in ('RS', 'PS') else jwt.algorithms.ECAlgorithm).to_jwk(
        key.public_key(), as_dict=True)
    return {**definition, 'kid': kid, 'use': 'sig', 'alg': algorithm}


class JwksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.jwks = JwksServer(cls.folder.name)

    @classmethod
    def tearDownClass(cls):
        cls.jwks.close()
        cls.folder.cleanup()

    def config(self, path, algorithm='RS256'):
        return {'allowedAlgorithms': algorithm, 'keySource': 'jwks', 'jwksUrl': self.jwks.url(path),
                'jwksCaFile': str(self.jwks.cert), 'jwksRefreshSeconds': 1, 'audience': 'api'}

    def token(self, key, kid, algorithm='RS256'):
        return jwt.encode({'aud': 'api', 'sub': kid, 'exp': int(time.time()) + 600}, key, algorithm=algorithm,
                          headers={'kid': kid})

    def test_jwks_verifies_by_kid_and_follows_key_rotation(self):
        self.jwks.documents['/rotate'] = {'keys': [jwk(RSA_KEY, 'k1', 'RS256')]}
        cfg = self.config('/rotate')
        self.assertEqual(security.execute('jwt_verify', cfg, self.token(RSA_KEY, 'k1'))['claims']['sub'], 'k1')
        before = self.jwks.requests
        security.execute('jwt_verify', cfg, self.token(RSA_KEY, 'k1'))
        self.assertEqual(self.jwks.requests, before, 'cached key set must be reused')
        # Rotate: the issuer publishes k2 and retires k1.
        self.jwks.documents['/rotate'] = {'keys': [jwk(RSA_KEY_2, 'k2', 'RS256')]}
        time.sleep(1.1)
        self.assertEqual(security.execute('jwt_verify', cfg, self.token(RSA_KEY_2, 'k2'))['claims']['sub'], 'k2')
        time.sleep(1.1)
        unknown = fault_of(security.execute, 'jwt_verify', cfg, self.token(RSA_KEY, 'k1'))
        self.assertEqual(unknown.fault_type, 'JWT_SIGNATURE')
        # A token signed by another key under a published kid fails the signature.
        forged = self.token(RSA_KEY, 'k2')
        self.assertEqual(fault_of(security.execute, 'jwt_verify', cfg, forged).fault_type, 'JWT_SIGNATURE')

    def test_jwks_ec_keys_unavailable_endpoint_and_plain_http(self):
        self.jwks.documents['/ec'] = {'keys': [jwk(EC256, 'e1', 'ES256')]}
        self.assertTrue(security.execute('jwt_verify', self.config('/ec', 'ES256'),
                                         self.token(EC256, 'e1', 'ES256'))['valid'])
        error = fault_of(security.execute, 'jwt_verify', self.config('/missing'), self.token(RSA_KEY, 'k1'))
        self.assertEqual(error.fault_type, 'JWT_KEY_UNAVAILABLE')
        insecure = {**self.config('/rotate'), 'jwksUrl': self.jwks.url('/rotate').replace('https:', 'http:')}
        self.assertEqual(fault_of(security.execute, 'jwt_verify', insecure, self.token(RSA_KEY, 'k1')).fault_type,
                         'SECURITY_CONFIGURATION')
        no_kid = jwt.encode({'aud': 'api', 'exp': int(time.time()) + 60}, RSA_KEY, algorithm='RS256')
        self.assertEqual(fault_of(security.execute, 'jwt_verify', self.config('/rotate'), no_kid).fault_type, 'JWT_INVALID')
        hs_jwks = {**self.config('/rotate'), 'allowedAlgorithms': 'HS256'}
        self.assertEqual(fault_of(security.execute, 'jwt_verify', hs_jwks, no_kid).fault_type, 'SECURITY_CONFIGURATION')


class EncryptionTests(unittest.TestCase):
    def test_aes_gcm_round_trips_every_content_type_and_format(self):
        cases = [({'total': Decimal('12345678901234567.89'), 'lines': [1, 2]}, 'json'), ('héllo', 'text'), (b'\x00\xffbin', 'binary')]
        for value, kind in cases:
            for form in ('json', 'base64', 'compact'):
                with self.subTest(kind=kind, form=form):
                    encrypted = security.execute('encrypt_payload', {'encryptionSecret': AES_KEY, 'keyId': 'k-2026',
                                                                     'aad': 'order-7', 'envelopeFormat': form}, value)
                    self.assertEqual((encrypted['contentType'], encrypted['keyId']), (kind, 'k-2026'))
                    self.assertNotIn(AES_KEY, json.dumps(encrypted))
                    decrypted = security.execute('decrypt_payload', {'encryptionSecret': AES_KEY, 'aad': 'order-7',
                                                                     'keyId': 'k-2026'}, encrypted['envelope'])
                    if kind == 'binary':
                        self.assertEqual(base64.b64decode(decrypted['contentBase64']), value)
                        self.assertNotIn('payload', decrypted)
                    else:
                        self.assertEqual(decrypted['payload'], value)
        hex_key = bytes(range(32)).hex()
        envelope = security.execute('encrypt_payload', {'encryptionSecret': hex_key}, 'x')['envelope']
        self.assertEqual(security.execute('decrypt_payload', {'encryptionSecret': AES_KEY}, envelope)['payload'], 'x')

    def test_wrong_key_tampering_and_aad_fail_without_plaintext(self):
        secret_text = 'card 4111111111111111'
        envelope = security.execute('encrypt_payload', {'encryptionSecret': AES_KEY, 'keyId': 'k1', 'aad': 'ctx'},
                                    secret_text)['envelope']
        other_key = base64.b64encode(os.urandom(32)).decode()
        ciphertext = base64.urlsafe_b64decode(envelope['ct'] + '==')
        flipped = b64url(bytes([ciphertext[0] ^ 1]) + ciphertext[1:])
        attempts = [
            ({'encryptionSecret': other_key, 'aad': 'ctx'}, envelope),
            ({'encryptionSecret': AES_KEY, 'aad': 'other'}, envelope),
            ({'encryptionSecret': AES_KEY}, envelope),
            ({'encryptionSecret': AES_KEY, 'aad': 'ctx'}, {**envelope, 'ct': flipped}),
            ({'encryptionSecret': AES_KEY, 'aad': 'ctx'}, {**envelope, 'kid': 'k2'}),
            ({'encryptionSecret': AES_KEY, 'aad': 'ctx'}, {**envelope, 'cty': 'json'}),
            ({'encryptionSecret': AES_KEY, 'aad': 'ctx', 'keyId': 'k9'}, envelope),
            ({'encryptionSecret': AES_KEY, 'aad': 'ctx'}, {**envelope, 'iv': 'short'}),
            ({'encryptionSecret': AES_KEY, 'aad': 'ctx'}, 'not-an-envelope'),
        ]
        for config, value in attempts:
            with self.subTest(config=config.keys(), value=str(value)[:40]):
                error = fault_of(security.execute, 'decrypt_payload', config, value)
                self.assertEqual(error.fault_type, 'DECRYPTION_FAILED')
                self.assertNotIn('4111', str(error) + json.dumps(error.details))
        self.assertEqual(fault_of(security.execute, 'encrypt_payload', {'encryptionSecret': 'c2hvcnQ='}, 'x').fault_type,
                         'SECURITY_CONFIGURATION')

    def test_rsa_oaep_envelope_for_public_key_recipient(self):
        encrypted = security.execute('encrypt_payload', {'encryptionMode': 'RSA-OAEP-256', 'keyId': 'partner',
                                                         'recipientPublicKey': pem_public(RSA_KEY), 'envelopeFormat': 'compact'},
                                     {'id': 7})
        self.assertEqual(encrypted['algorithm'], 'RSA-OAEP-256+A256GCM')
        self.assertEqual(encrypted['envelope'].count('.'), 3)
        result = security.execute('decrypt_payload', {'privateKey': pem_private(RSA_KEY)}, encrypted['envelope'])
        self.assertEqual(result['payload'], {'id': 7})
        error = fault_of(security.execute, 'decrypt_payload', {'privateKey': pem_private(RSA_KEY_2)}, encrypted['envelope'])
        self.assertEqual(error.fault_type, 'DECRYPTION_FAILED')
        needs_symmetric = fault_of(security.execute, 'decrypt_payload', {'privateKey': pem_private(RSA_KEY)},
                                   security.execute('encrypt_payload', {'encryptionSecret': AES_KEY}, 'x')['envelope'])
        self.assertEqual(needs_symmetric.fault_type, 'SECURITY_CONFIGURATION')
        encrypted_key = RSA_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.BestAvailableEncryption(b'pass-phrase')).decode()
        self.assertEqual(security.execute('decrypt_payload', {'privateKey': encrypted_key, 'privateKeyPassphrase': 'pass-phrase'},
                                          encrypted['envelope'])['payload'], {'id': 7})
        self.assertEqual(fault_of(security.execute, 'decrypt_payload', {'privateKey': encrypted_key, 'privateKeyPassphrase': 'no'},
                                  encrypted['envelope']).fault_type, 'SECURITY_CONFIGURATION')


class SignatureTests(unittest.TestCase):
    KEYS = {'RSA-PSS-SHA256': RSA_KEY, 'RSA-PSS-SHA512': RSA_KEY, 'ECDSA-SHA256': EC256, 'ECDSA-SHA384': EC384,
            'Ed25519': ED25519}

    def configs(self, algorithm):
        if algorithm.startswith('HMAC'):
            return {'signatureAlgorithm': algorithm, 'signingSecret': HMAC_SECRET}, {'signatureAlgorithm': algorithm,
                                                                                     'signingSecret': HMAC_SECRET}
        key = self.KEYS[algorithm]
        return ({'signatureAlgorithm': algorithm, 'privateKey': pem_private(key)},
                {'signatureAlgorithm': algorithm, 'publicKey': pem_public(key)})

    def test_every_algorithm_round_trips_and_detects_tampering(self):
        document = {'b': [1, {'y': 2, 'x': 1}], 'a': Decimal('0.10'), 'text': 'é'}
        for algorithm in security.SIGNATURE_ALGORITHMS:
            for encoding in ('base64', 'base64url', 'hex'):
                with self.subTest(algorithm=algorithm, encoding=encoding):
                    signer, verifier = self.configs(algorithm)
                    signed = security.execute('sign_payload', {**signer, 'signatureEncoding': encoding, 'keyId': 'k'}, document)
                    reordered = {'text': 'é', 'a': Decimal('0.10'), 'b': [1, {'x': 1, 'y': 2}]}
                    check = {**verifier, 'signatureEncoding': encoding, 'signature': signed['signature']}
                    result = security.execute('verify_signature', check, reordered)
                    self.assertTrue(result['valid'])
                    self.assertEqual(result['contentDigest'], signed['contentDigest'])
                    self.assertEqual(fault_of(security.execute, 'verify_signature', check,
                                              {**reordered, 'a': Decimal('0.11')}).fault_type, 'SIGNATURE_INVALID')
                    soft = security.execute('verify_signature', {**check, 'failOnInvalid': False}, 'other')
                    self.assertFalse(soft['valid'])

    def test_canonical_bytes_and_constant_time_hmac(self):
        data, kind = security.canonical_bytes({'z': Decimal('12345678901234567.89'), 'a': 'é'})
        self.assertEqual((data, kind), ('{"a":"é","z":12345678901234567.89}'.encode(), 'json'))
        self.assertEqual(security.canonical_bytes('text'), (b'text', 'text'))
        self.assertEqual(security.canonical_bytes(None, base64.b64encode(b'\x01').decode()), (b'\x01', 'binary'))
        signer, verifier = self.configs('HMAC-SHA256')
        signed = security.execute('sign_payload', signer, 'body')
        with patch('app.security_activities.hmac.compare_digest', wraps=hmac.compare_digest) as compare:
            self.assertTrue(security.execute('verify_signature', {**verifier, 'signature': signed['signature']}, 'body')['valid'])
        compare.assert_called_once()
        mismatch = {'signatureAlgorithm': 'ECDSA-SHA256', 'privateKey': pem_private(RSA_KEY)}
        self.assertEqual(fault_of(security.execute, 'sign_payload', mismatch, 'x').fault_type, 'SECURITY_CONFIGURATION')
        self.assertEqual(fault_of(security.execute, 'verify_signature', {**verifier, 'signature': '***'}, 'body').fault_type,
                         'SIGNATURE_INVALID')


class DataMaskTests(unittest.TestCase):
    def test_luhn_and_iban_detectors_have_true_and_false_positives(self):
        self.assertTrue(data_quality.valid_card('4111 1111 1111 1111'))
        self.assertFalse(data_quality.valid_card('4111 1111 1111 1112'))
        self.assertTrue(data_quality.valid_iban('GB82 WEST 1234 5698 7654 32'))
        self.assertFalse(data_quality.valid_iban('GB82 WEST 1234 5698 7654 33'))
        text = ('valid 4111-1111-1111-1111 invalid 4111-1111-1111-1112 order 20240115 '
                'iban GB82 WEST 1234 5698 7654 32 bad GB82 WEST 1234 5698 7654 33 EUR')
        result = data_quality.execute('data_mask', {'detectors': 'card, iban'}, {'note': text})
        masked = result['payload']['note']
        self.assertIn('****-****-****-1111', masked)
        self.assertIn('4111-1111-1111-1112', masked)
        self.assertIn('20240115', masked)
        self.assertIn('iban **** **** **** **** **54 32 bad', masked)
        self.assertIn('GB82 WEST 1234 5698 7654 33', masked)
        self.assertEqual(result['report']['byDetector'], {'card': 1, 'iban': 1})

    def test_other_detectors(self):
        text = 'mail ann.lee@example.org ssn 123-45-6789 not 000-12-3456 ip 192.168.1.20 v6 2001:db8::7 bad 999.1.1.1 ' \
               'time 12:30:45 tel +44 20 7946 0958 us (415) 555-2671 date 2024-01-15'
        result = data_quality.execute('data_mask', {'detectors': 'email,ssn,ip,phone', 'maskMode': 'redact',
                                                    'redactionText': '#'}, text)['payload']
        for leaked in ('ann.lee@example.org', '123-45-6789', '192.168.1.20', '2001:db8::7', '+44 20 7946 0958', '(415) 555-2671'):
            self.assertNotIn(leaked, result)
        for kept in ('000-12-3456', '999.1.1.1', '12:30:45', '2024-01-15'):
            self.assertIn(kept, result)

    def test_paths_arrays_modes_and_exact_decimals_without_mutation(self):
        payload = {'customer': {'email': 'a@b.io', 'ssn': '123-45-6789', 'balance': Decimal('12345678901234567.89')},
                   'orders': [{'cards': [{'number': '4111111111111111', 'cvv': '123'}, {'number': '5500005555555559', 'cvv': '9'}],
                               'amount': Decimal('10.10')}],
                   'history': [{'ssn': '078-05-1120'}]}
        original = copy.deepcopy(payload)
        config = {'maskPaths': '$.orders[*].cards[*].cvv\n**.ssn', 'detectors': 'card', 'maskMode': 'remove'}
        result = data_quality.execute('data_mask', config, payload)
        self.assertEqual(payload, original)
        masked = result['payload']
        self.assertNotIn('cvv', json.dumps(masked, default=str))
        self.assertNotIn('ssn', masked['customer'])
        self.assertEqual(masked['history'], [{}])
        self.assertEqual(masked['orders'][0]['cards'], [{}, {}])
        self.assertIs(masked['customer']['balance'], payload['customer']['balance'])
        self.assertEqual(masked['orders'][0]['amount'], Decimal('10.10'))
        report = json.dumps(result['report'])
        for value in ('4111', '123-45-6789', 'a@b.io'):
            self.assertNotIn(value, report)
        self.assertEqual(result['report']['byDetector'], {'card': 2, 'path': 4})
        hashed = data_quality.execute('data_mask', {'maskPaths': 'customer.email', 'maskMode': 'hash',
                                                    'maskSecret': 'salt-0123456789abcdef'}, payload)
        again = data_quality.execute('data_mask', {'maskPaths': 'customer.email', 'maskMode': 'hash',
                                                   'maskSecret': 'salt-0123456789abcdef'}, payload)
        resalted = data_quality.execute('data_mask', {'maskPaths': 'customer.email', 'maskMode': 'hash',
                                                      'maskSecret': 'other-0123456789abcdef'}, payload)
        email = hashed['payload']['customer']['email']
        self.assertTrue(email.startswith('sha256:'))
        self.assertEqual(email, again['payload']['customer']['email'])
        self.assertNotEqual(email, resalted['payload']['customer']['email'])
        tokens = data_quality.execute('data_mask', {'detectors': 'card', 'maskMode': 'tokenize',
                                                    'maskSecret': 'token-key-0123456789'}, ['4111111111111111', '4111111111111111'])
        self.assertEqual(tokens['payload'][0], tokens['payload'][1])
        self.assertTrue(tokens['payload'][0].startswith('tok_'))
        masked = data_quality.execute('data_mask', {'maskPaths': 'orders[0].cards[0].number'}, payload)['payload']
        self.assertEqual(masked['orders'][0]['cards'][0]['number'], '************1111')
        self.assertEqual(fault_of(data_quality.execute, 'data_mask', {'maskPaths': 'a', 'maskMode': 'hash'}, {}).fault_type,
                         'DATA_MASK_CONFIGURATION')
        self.assertEqual(fault_of(data_quality.execute, 'data_mask', {'detectors': 'passport'}, {}).fault_type,
                         'DATA_MASK_CONFIGURATION')


ORDER_SCHEMA = {'type': 'object', 'required': ['id', 'lines'], 'properties': {
    'id': {'type': 'string'}, 'total': {'type': 'number', 'multipleOf': 0.01},
    'lines': {'type': 'array', 'items': {'type': 'object', 'required': ['sku'], 'properties': {
        'sku': {'type': 'string'}, 'qty': {'type': 'integer'}}}}}}
ORDER_XSD = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <xs:element name="order"><xs:complexType><xs:sequence>
    <xs:element name="id" type="xs:string"/>
    <xs:element name="line" maxOccurs="unbounded"><xs:complexType><xs:sequence>
      <xs:element name="qty" type="xs:positiveInteger"/></xs:sequence></xs:complexType></xs:element>
  </xs:sequence></xs:complexType></xs:element></xs:schema>'''


class ValidateDocumentTests(unittest.TestCase):
    def test_json_schema_and_rules_report_every_error(self):
        document = {'total': Decimal('10.005'), 'lines': [{'qty': 'x'}, {'sku': 'A', 'qty': 0}],
                    'status': 'LOST', 'shipDate': '2024-01-01', 'orderDate': '2024-02-01', 'email': 'nope'}
        rules = [{'rule': 'required', 'path': 'lines[*].sku'}, {'rule': 'range', 'path': 'lines[*].qty', 'min': 1, 'max': 99},
                 {'rule': 'allowed', 'path': 'status', 'values': ['NEW', 'SHIPPED']},
                 {'rule': 'compare', 'path': 'shipDate', 'operator': '>=', 'otherPath': 'orderDate'},
                 {'rule': 'pattern', 'path': 'email', 'pattern': r'[^@]+@[^@]+', 'message': 'Email is invalid'}]
        config = {'schemaText': json.dumps(ORDER_SCHEMA), 'rules': json.dumps(rules), 'validationMode': 'report'}
        result = data_quality.execute('validate_document', config, json.dumps(document, default=str).replace('"10.005"', '10.005'))
        self.assertFalse(result['valid'])
        found = {(error['path'], error['rule']) for error in result['errors']}
        expected = {('$', 'schema'), ('$.total', 'schema'), ('$.lines[0]', 'schema'), ('$.lines[0].qty', 'schema'),
                    ('$.lines[0].sku', 'required'), ('$.lines[0].qty', 'range'), ('$.lines[1].qty', 'range'),
                    ('$.status', 'allowed'), ('$.shipDate', 'compare'), ('$.email', 'pattern')}
        self.assertTrue(expected <= found, found)
        self.assertIn('Email is invalid', [error['message'] for error in result['errors']])
        self.assertEqual(result['errorCount'], len(result['errors']))
        exact = data_quality.execute('validate_document', {'schemaText': json.dumps(ORDER_SCHEMA), 'validationMode': 'report'},
                                     {'id': '1', 'lines': [], 'total': Decimal('10.01')})
        self.assertTrue(exact['valid'])
        capped = data_quality.execute('validate_document', {**config, 'maxErrors': 2}, document)
        self.assertEqual((capped['errorCount'], capped['truncated']), (2, True))

    def test_fail_mode_raises_validation_with_details(self):
        error = fault_of(data_quality.execute, 'validate_document', {'schemaText': json.dumps(ORDER_SCHEMA)}, {'lines': [{}]})
        self.assertEqual(error.fault_type, 'VALIDATION')
        self.assertEqual({item['path'] for item in error.details['errors']}, {'$', '$.lines[0]'})
        passed = data_quality.execute('validate_document', {'schemaText': json.dumps(ORDER_SCHEMA)}, {'id': '1', 'lines': []})
        self.assertEqual((passed['valid'], passed['payload']), (True, {'id': '1', 'lines': []}))
        self.assertEqual(fault_of(data_quality.execute, 'validate_document', {'rules': '[{"rule":"nope","path":"a"}]'}, {}).fault_type,
                         'VALIDATION_CONFIGURATION')

    def test_xsd_from_project_schema_asset_collects_errors_with_paths(self):
        assets = (SchemaAsset(id='order-xsd', name='order.xsd', content=ORDER_XSD, source_path='schemas/order.xsd'),
                  SchemaAsset(id='order-json', name='order.json', content=json.dumps(ORDER_SCHEMA)))
        bad = '<order><id>1</id><line><qty>0</qty></line><line><qty>x</qty></line></order>'
        result = data_quality.execute('validate_document', {'schemaId': 'order-xsd', 'validationMode': 'report'}, bad, assets)
        self.assertEqual(result['documentType'], 'xml')
        self.assertGreaterEqual(result['errorCount'], 2)
        self.assertTrue(all(error['rule'] == 'xsd' and error['path'].startswith('/order') for error in result['errors']), result)
        good = '<order><id>1</id><line><qty>2</qty></line></order>'
        self.assertTrue(data_quality.execute('validate_document', {'schemaId': 'order-xsd'}, good, assets)['valid'])
        error = fault_of(data_quality.execute, 'validate_document', {'schemaId': 'order-xsd'}, '<order>', assets)
        self.assertEqual((error.fault_type, error.details['errors'][0]['rule']), ('VALIDATION', 'xml'))
        self.assertFalse(data_quality.execute('validate_document', {'schemaId': 'order-json', 'validationMode': 'report'},
                                              {'lines': []}, assets)['valid'])
        self.assertEqual(fault_of(data_quality.execute, 'validate_document', {'schemaId': 'missing'}, {}, assets).fault_type,
                         'VALIDATION_CONFIGURATION')


def flow(middle, *, catch_type='JWT_EXPIRED'):
    return Project.model_validate({'id': 'sec', 'name': 'Sec', 'tasks': [{
        'id': 'main', 'name': 'Main', 'kind': 'subtask', 'activities': [
            {'id': 'start', 'name': 'Start', 'type': 'start'}, *middle,
            {'id': 'end', 'name': 'End', 'type': 'end'},
            {'id': 'typed', 'name': 'Typed', 'type': 'catch', 'config': {'catchAll': False, 'errorType': catch_type}},
            {'id': 'typedEnd', 'name': 'Typed End', 'type': 'end'},
            {'id': 'all', 'name': 'All', 'type': 'catch', 'config': {'catchAll': True}},
            {'id': 'allEnd', 'name': 'All End', 'type': 'end'}],
        'transitions': [*({'id': f't{index}', 'source': source['id'], 'target': target['id']} for index, (source, target)
                          in enumerate(zip([{'id': 'start'}, *middle], [*middle, {'id': 'end'}]))),
                        {'id': 'c1', 'source': 'typed', 'target': 'typedEnd'}, {'id': 'c2', 'source': 'all', 'target': 'allEnd'}]}]})


SECURITY_FLOW = [
    {'id': 'sign', 'name': 'Sign', 'type': 'basic', 'config': {
        'operation': 'jwt_sign', 'jwtAlgorithm': 'HS256', 'jwtSecret': '${properties.jwt.secret}', 'issuer': 'mina',
        'inputMappings': {'claims': '${input.claims}', 'expiresInSeconds': '${input.lifetime}'}}},
    {'id': 'verify', 'name': 'Verify', 'type': 'basic', 'config': {
        'operation': 'jwt_verify', 'allowedAlgorithms': 'HS256', 'jwtSecret': '${properties.jwt.secret}', 'issuer': 'mina',
        'leewaySeconds': 0, 'inputMappings': {'token': '${activities.sign.output.token}'}}},
    {'id': 'mask', 'name': 'Mask', 'type': 'basic', 'config': {
        'operation': 'data_mask', 'detectors': 'card', 'maskPaths': '$.claims.email', 'maskMode': 'tokenize',
        'maskSecret': '${properties.mask.salt}', 'inputMappings': {'payload': '${activities.verify.output}'}}},
    {'id': 'check', 'name': 'Check', 'type': 'basic', 'config': {
        'operation': 'validate_document', 'validationMode': 'fail',
        'rules': '[{"rule":"required","path":"claims.sub"}]', 'inputMappings': {'document': '${activities.mask.output.payload}'}}},
]
PROPERTIES = {'jwt.secret': HMAC_SECRET, 'mask.salt': 'mask-salt-0123456789'}


class RuntimeAndExportTests(unittest.TestCase):
    def run_flow(self, project, payload):
        return asyncio.run(WorkflowRuntime().run(project.tasks[0], payload, project=project, properties=PROPERTIES))

    def test_runtime_flow_and_typed_catch(self):
        project = flow(SECURITY_FLOW)
        claims = {'sub': 'u1', 'email': 'u1@example.org', 'card': '4111 1111 1111 1111'}
        result = self.run_flow(project, {'claims': claims, 'lifetime': 300})
        self.assertEqual(result.status, 'completed', result.logs)
        output = result.activity_outputs['mask']['output']['payload']['claims']
        self.assertTrue(output['email'].startswith('tok_'))
        self.assertTrue(output['card'].startswith('tok_'))
        self.assertEqual(output['sub'], 'u1')
        self.assertTrue(result.activity_outputs['check']['output']['valid'])
        recorded = json.dumps(result.activity_outputs, default=str) + json.dumps(result.logs, default=str)
        self.assertNotIn(HMAC_SECRET, recorded)
        self.assertNotIn('mask-salt-0123456789', recorded)
        # An expired token reaches the typed Catch with the documented fault type.
        with patch('app.security_activities.time.time', return_value=time.time() - 3600):
            expired = self.run_flow(project, {'claims': claims, 'lifetime': 60})
        self.assertEqual(expired.status, 'completed', expired.logs)
        self.assertEqual((expired.output['type'], expired.output['activityId']), ('JWT_EXPIRED', 'verify'))
        self.assertIn('typed', expired.activity_outputs)
        # A failing rule raises VALIDATION with every error in details.
        failing = flow(SECURITY_FLOW[:3] + [{**SECURITY_FLOW[3], 'config': {**SECURITY_FLOW[3]['config'],
                                                                              'rules': '[{"rule":"required","path":"claims.missing"}]'}}],
                       catch_type='VALIDATION')
        validation = self.run_flow(failing, {'claims': claims, 'lifetime': 300})
        self.assertEqual(validation.output['type'], 'VALIDATION')
        self.assertEqual(validation.output['details']['errors'][0]['path'], '$.claims.missing')

    def test_runtime_rejects_inline_and_mapped_secrets(self):
        inline = [{**SECURITY_FLOW[0], 'config': {**SECURITY_FLOW[0]['config'], 'jwtSecret': HMAC_SECRET}}]
        result = self.run_flow(flow(inline, catch_type='SECURITY_CONFIGURATION'), {'claims': {}, 'lifetime': 60})
        self.assertEqual(result.output['type'], 'SECURITY_CONFIGURATION')
        self.assertNotIn(HMAC_SECRET, json.dumps(result.output, default=str))
        mapped = [{**SECURITY_FLOW[0], 'config': {**SECURITY_FLOW[0]['config'], 'jwtSecret': '',
                                                  'inputMappings': {'jwtSecret': '${properties.jwt.secret}'}}}]
        self.assertEqual(self.run_flow(flow(mapped, catch_type='SECURITY_CONFIGURATION'), {'claims': {}})
                         .output['type'], 'SECURITY_CONFIGURATION')

    def test_exported_engine_runs_the_activities(self):
        from app import raw_python as compiler
        project = flow(SECURITY_FLOW).model_dump(mode='json')
        properties = {'qa': [{'key': 'jwt.secret', 'value': HMAC_SECRET, 'data_type': 'password'},
                             {'key': 'mask.salt', 'value': 'mask-salt-0123456789', 'data_type': 'password'}]}
        files = compiler.engine_python_files(project, properties)
        modules = {Path(name).stem for name in files if name.startswith('application/engine/')}
        self.assertTrue({'security_activities', 'data_quality', 'http_policy'} <= modules, modules)
        checks, _ = compiler.raw_python_requirements(project)
        self.assertTrue({'JWT activities', 'Document validation'} <= {item['name'] for item in checks})
        plain = flow([{'id': 'noop', 'name': 'Noop', 'type': 'basic', 'config': {'operation': 'empty'}}]).model_dump(mode='json')
        plain_modules = {Path(name).stem for name in compiler.engine_python_files(plain, {'local': []})}
        self.assertFalse({'security_activities', 'data_quality'} & plain_modules)
        with tempfile.TemporaryDirectory() as directory:
            for name, data in files.items():
                target = Path(directory, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            script = """
import asyncio, json, os
os.environ['MINA_ENVIRONMENT'] = 'qa'
from application.tasks.task_0_main import run
async def check():
    result = await run({'claims': {'sub': 'u1', 'email': 'u1@example.org', 'card': '4111111111111111'}, 'lifetime': 300})
    assert result.status == 'completed', result.logs
    claims = result.activity_outputs['mask']['output']['payload']['claims']
    assert claims['email'].startswith('tok_') and claims['card'].startswith('tok_') and claims['sub'] == 'u1', claims
    assert result.activity_outputs['check']['output']['valid'] is True
    expired = await run({'claims': {'sub': 'u1'}, 'lifetime': -1})
    print(json.dumps(expired.output, default=str))
asyncio.run(check())
"""
            result = subprocess.run([sys.executable, '-E', '-c', script], cwd=directory, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            fault = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertEqual(fault['type'], 'SECURITY_CONFIGURATION')


if __name__ == '__main__':
    unittest.main()
