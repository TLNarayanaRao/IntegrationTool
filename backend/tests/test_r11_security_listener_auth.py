"""HTTP listener authentication must answer a non-ASCII credential with 401.

``hmac.compare_digest`` raises TypeError for ``str`` values with non-ASCII
characters, so an unauthenticated caller sending ``Bearer é`` (or a Basic
user name with an accent) got HTTP 500 and a logged stack trace for every
request instead of a plain authentication failure.
"""
import base64
import time
import unittest

from app.http_transport import HTTPFault, authorize


class ListenerCredentialComparisonTests(unittest.TestCase):
    def assert_rejected(self, cfg, headers):
        with self.assertRaises(HTTPFault) as caught:
            authorize(cfg, 'GET', '/orders', headers)
        self.assertIn('Authentication failed', str(caught.exception))

    def test_bearer_with_non_ascii_token_is_401_not_500(self):
        self.assert_rejected({'authentication': 'Bearer', 'bearerToken': 'expected-token'},
                             {'authorization': 'Bearer \u00e9t\u00e9'})

    def test_basic_with_non_ascii_user_is_401_not_500(self):
        credential = base64.b64encode('j\u00fcrgen:wrong'.encode()).decode()
        self.assert_rejected({'authentication': 'Basic', 'username': 'svc', 'password': 'pw'},
                             {'authorization': 'Basic ' + credential})

    def test_hmac_with_non_ascii_signature_is_401_not_500(self):
        cfg = {'authentication': 'hmac', 'hmacSecret': 'shared-secret', 'hmacKeyId': 'default'}
        self.assert_rejected(cfg, {'authorization': 'HMAC \u00e9', 'x-mina-timestamp': str(int(time.time())),
                                   'x-mina-nonce': 'n' * 16, 'x-mina-key-id': 'default'})

    def test_matching_non_ascii_credentials_still_authenticate(self):
        credential = base64.b64encode('j\u00fcrgen:p\u00e4ss'.encode()).decode()
        result = authorize({'authentication': 'Basic', 'username': 'j\u00fcrgen', 'password': 'p\u00e4ss'},
                           'GET', '/orders', {'authorization': 'Basic ' + credential})
        self.assertEqual(result, {'subject': 'j\u00fcrgen'})
        self.assertEqual(authorize({'authentication': 'Bearer', 'bearerToken': 't\u00f6ken'}, 'GET', '/',
                                   {'authorization': 'Bearer t\u00f6ken'}), {})


if __name__ == '__main__':
    unittest.main()
