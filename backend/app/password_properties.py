"""Authenticated encryption for Studio environment properties typed Password."""

import base64
import binascii
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from cryptography.fernet import Fernet, InvalidToken


PASSWORD_PREFIX = 'mina-password:v1:'
PASSWORD_KEY_ENV = 'MINA_PROPERTY_ENCRYPTION_KEY'
PASSWORD_KEY_FILE = 'studio-password.key'
_KEY_CREATION = Lock()


class PasswordProtectionError(ValueError):
    pass


def encrypted_password(value):
    if not isinstance(value, str) or not value.startswith(PASSWORD_PREFIX):
        return False
    token = value[len(PASSWORD_PREFIX):]
    try:
        raw = base64.b64decode(token, altchars=b'-_', validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) >= 73 and raw[0] == 0x80 and (len(raw) - 57) % 16 == 0 and base64.urlsafe_b64encode(raw).decode('ascii') == token


class PasswordCipher:
    def __init__(self, data_dir: Path):
        self.path = data_dir / PASSWORD_KEY_FILE
        self.cipher = None

    def _fernet(self, *, create=False):
        if self.cipher is not None:
            return self.cipher
        configured = os.getenv(PASSWORD_KEY_ENV)
        try:
            if configured is not None:
                key = configured.strip().encode('ascii')
            else:
                if create and not self.path.exists():
                    # Competing first-use threads should not create temporary
                    # keys or race an open key file on Windows. The atomic
                    # publish in _create_key still arbitrates between processes.
                    with _KEY_CREATION:
                        if not self.path.exists():
                            self._create_key()
                key = self.path.read_bytes().strip()
            self.cipher = Fernet(key)
        except FileNotFoundError:
            raise PasswordProtectionError('The Studio password key is missing. Restore the original key or re-enter the password.') from None
        except (OSError, ValueError):
            raise PasswordProtectionError('The Studio password key is invalid or inaccessible. Check the workspace key configuration.') from None
        return self.cipher

    def _create_key(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.path.parent, prefix='.studio-password-', delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(Fernet.generate_key())
        try:
            # Publish an entire key atomically without replacing a concurrent writer's key.
            try:
                if os.name == 'nt':
                    # Windows rename is atomic within this directory and refuses
                    # an existing destination. Hard links can be unavailable on
                    # workspace volumes even when ordinary file writes succeed.
                    os.rename(temporary, self.path)
                else:
                    os.link(temporary, self.path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)

    def encrypt(self, value) -> str:
        try:
            raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'backslashreplace')
        except (UnicodeError, TypeError, ValueError):
            raise PasswordProtectionError('The password value could not be encoded as JSON.') from None
        return PASSWORD_PREFIX + self._fernet(create=True).encrypt(raw).decode('ascii')

    def decrypt(self, value: str):
        if not encrypted_password(value):
            raise PasswordProtectionError('Paste a MINA encrypted password value beginning with mina-password:v1:.')
        cipher = self._fernet()
        try:
            return json.loads(cipher.decrypt(value[len(PASSWORD_PREFIX):].encode('ascii')))
        except (InvalidToken, ValueError):
            raise PasswordProtectionError('This password value is invalid or was encrypted with a different Studio key.') from None


def transform_passwords(project, cipher: PasswordCipher, *, reveal=False, previous=None):
    """Return a copy only if password values changed. Other property types are preserved."""
    profiles = {}
    changed = False
    for environment, entries in project.properties.items():
        saved_tokens = {entry['key']: entry.get('value') for entry in (previous or {}).get(environment, [])
                        if entry.get('data_type') == 'password'}
        values = []
        for entry in entries:
            value = entry.value
            if entry.data_type == 'password' and value not in ('', None):
                if reveal and encrypted_password(value):
                    try:
                        value = cipher.decrypt(value)
                    except PasswordProtectionError as error:
                        raise PasswordProtectionError(f'Password property {entry.key!r} in {environment}: {error}') from None
                elif not reveal and not encrypted_password(value):
                    old = saved_tokens.get(entry.key)
                    if encrypted_password(old):
                        try:
                            if cipher.decrypt(old) == value:
                                value = old
                        except PasswordProtectionError:
                            pass  # A newly entered value can replace a token encrypted with an unavailable key.
                    if value != old or not encrypted_password(old):
                        value = cipher.encrypt(value)
            same = value == entry.value
            changed |= not same
            values.append(entry if same else entry.model_copy(update={'value': value}))
        profiles[environment] = values
    return project.model_copy(update={'properties': profiles}) if changed else project
