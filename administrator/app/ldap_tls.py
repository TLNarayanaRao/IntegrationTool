"""TLS settings for ldap3 that also accept a certificate issued for an IP address.

ldap3 compares the server name with the DNS names of a certificate only, so a directory reached by its IP
address was refused although its certificate names that address. The certificate chain is checked as before.
The Control Plane has its own copy of this file, because it is installed without the engine.
"""
from __future__ import annotations

import ipaddress
import ssl


def ldap_tls(host, **settings):
    """Return ldap3.Tls for the server ``host``."""
    from ldap3 import Tls
    from ldap3.core.exceptions import LDAPCertificateError
    try:
        address = ipaddress.ip_address(str(host or '').strip('[]'))
    except ValueError:
        return Tls(**settings)
    if settings.get('validate') != ssl.CERT_REQUIRED:
        return Tls(**settings)
    tls = Tls(**{**settings, 'valid_names': ['*']})  # the name check below replaces the one of ldap3
    wrap = tls.wrap_socket

    def wrap_socket(connection, do_handshake=False):
        # Always finish the handshake here: without it there is no certificate to compare.
        wrap(connection, do_handshake=True)
        certificate = connection.socket.getpeercert() or {}
        names = certificate.get('subjectAltName') or [
            ('DNS', value) for part in certificate.get('subject', ()) for key, value in part if key == 'commonName']
        if not any(_same(value, address) for kind, value in names if kind in ('IP Address', 'DNS')):
            connection.socket.close()
            raise LDAPCertificateError(f'The certificate of the directory is not valid for {address}')
    tls.wrap_socket = wrap_socket
    return tls


def _same(value, address):
    try:
        return ipaddress.ip_address(value) == address
    except ValueError:
        return False
