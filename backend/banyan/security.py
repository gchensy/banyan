"""Passwords, opaque tokens, CSRF tokens and encryption at rest (docs/11 §1, §8)."""

import hashlib
import hmac
import secrets
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet

_hasher = PasswordHasher()  # Argon2id with the library's current recommended parameters
# Verified against when the user is unknown, so both paths cost one hash and timing tells nothing.
_DUMMY_HASH = _hasher.hash("banyan-timing-equaliser")

API_TOKEN_PREFIX = "banyan_"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_token() -> str:
    return API_TOKEN_PREFIX + secrets.token_urlsafe(32)


def digest(token: str) -> str:
    """Stored form of a session or API token. The tokens carry 256 random bits, so a plain SHA-256
    is enough; only the digest is ever stored (docs/03 §4.A)."""
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(secret_key: str, session_id: uuid.UUID) -> str:
    """CSRF token bound to one session (the "signed double-submit" pattern): the browser gets it
    in a readable cookie and must echo it in ``X-CSRF-Token`` on every state-changing request."""
    return hmac.new(secret_key.encode(), session_id.bytes, hashlib.sha256).hexdigest()


def csrf_matches(secret_key: str, session_id: uuid.UUID, presented: str | None) -> bool:
    return presented is not None and hmac.compare_digest(csrf_token(secret_key, session_id), presented)


def constant_time_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


class Cipher:
    """Encrypts secrets before they reach the database (``*_enc`` columns)."""

    def __init__(self, encryption_key: str) -> None:
        self._fernet = Fernet(encryption_key.encode())

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        return self._fernet.decrypt(ciphertext.encode()).decode()
