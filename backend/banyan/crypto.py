"""Encryption at rest (``MultiFernet``) and transactional key rotation (docs/11 §1).

Every Fernet-encrypted ORM column is registered in ``ENCRYPTED_COLUMNS`` so ``banyan key rotate``
never misses a secret column when new credential tables are added.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import select
from sqlalchemy.orm import DeclarativeBase

from . import audit
from .db.base import Database
from .keys import (
    InvalidKeys,
    Keys,
    check_encryption_key,
    commit_staged_secrets_file,
    stage_secrets_file,
)
from .models import Channel, Webhook


class KeyRotationError(RuntimeError):
    """Raised when encryption key rotation fails; no secret values are included in the message."""


class Cipher:
    """Encrypts secrets before they reach the database (``*_enc`` columns).

    Backed by ``MultiFernet``: ``encrypt`` always uses the primary ``encryption_key``, while
    ``decrypt`` accepts ciphertexts encrypted with the primary key or any optional
    ``previous_keys`` (e.g. from ``BANYAN_ENCRYPTION_KEY_PREVIOUS`` during key rotation).
    """

    def __init__(self, encryption_key: str, *, previous_keys: Sequence[str] = ()) -> None:
        all_keys = [encryption_key, *(k for k in previous_keys if k and k != encryption_key)]
        self._fernet = MultiFernet([Fernet(key.encode()) for key in all_keys])

    @classmethod
    def from_keys(cls, keys: Keys) -> "Cipher":
        return cls(keys.encryption_key, previous_keys=keys.previous_encryption_keys)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        return self._fernet.decrypt(ciphertext.encode()).decode()

    def rotate(self, ciphertext: str) -> str:
        """Re-encrypt an existing ciphertext under the primary key, preserving its Fernet timestamp."""
        return self._fernet.rotate(ciphertext.encode()).decode()


@dataclass(frozen=True)
class EncryptedColumn:
    """One Fernet-encrypted column managed by key rotation."""

    model: type[DeclarativeBase]
    column_name: str
    id_column_name: str = "id"

    @property
    def table_name(self) -> str:
        return str(self.model.__tablename__)

    @property
    def label(self) -> str:
        return f"{self.table_name}.{self.column_name}"


# Single source of truth for all Fernet-encrypted ORM columns (docs/11 §1).
# Future credential columns (e.g. AccountCredential.secret_enc) register here.
ENCRYPTED_COLUMNS: tuple[EncryptedColumn, ...] = (
    EncryptedColumn(Channel, "config_enc"),
    EncryptedColumn(Webhook, "secret_enc"),
)


@dataclass(frozen=True)
class RotationSummary:
    dry_run: bool
    counts: dict[str, int]
    secrets_file_updated: Path | None = None

    @property
    def total_rows(self) -> int:
        return sum(self.counts.values())


def rotate_encryption_key(
    db: Database,
    *,
    old_key: str,
    new_key: str,
    previous_keys: Sequence[str] = (),
    dry_run: bool = False,
    columns: Sequence[EncryptedColumn] = ENCRYPTED_COLUMNS,
    secrets_path: Path | None = None,
    secret_key: str | None = None,
) -> RotationSummary:
    """Decrypt every registered encrypted row with ``old_key`` (plus ``previous_keys``) and
    re-encrypt it with ``new_key`` inside a single database transaction.

    When ``secrets_path`` is provided and ``dry_run`` is False, the replacement ``secrets.env`` is
    pre-staged and fsynced on the same filesystem before the database commit, then atomically moved
    into place immediately after commit so partial writes cannot happen.
    """
    try:
        check_encryption_key(old_key, env_name="BANYAN_ENCRYPTION_KEY")
        for key in previous_keys:
            check_encryption_key(key, env_name="BANYAN_ENCRYPTION_KEY_PREVIOUS")
        check_encryption_key(new_key, env_name="--new-key")
    except InvalidKeys as error:
        raise KeyRotationError(str(error)) from error

    if new_key == old_key:
        raise KeyRotationError("new encryption key must differ from the current encryption key")

    decrypt_cipher = Cipher(old_key, previous_keys=previous_keys)
    new_cipher = Cipher(new_key)

    staged_secrets: Path | None = None
    if secrets_path is not None and not dry_run:
        if not secret_key:
            raise KeyRotationError("secret_key is required to update secrets.env")
        staged_secrets = stage_secrets_file(secrets_path, secret_key, new_key)

    counts: dict[str, int] = {}
    try:
        with db.session() as session:
            for spec in columns:
                col_attr: Any = getattr(spec.model, spec.column_name)
                id_attr: Any = getattr(spec.model, spec.id_column_name)
                rows = session.scalars(
                    select(spec.model).where(col_attr.is_not(None), col_attr != "").order_by(id_attr)
                ).all()
                rotated_in_table = 0
                for row in rows:
                    row_id = getattr(row, spec.id_column_name)
                    ciphertext = getattr(row, spec.column_name)
                    if not isinstance(ciphertext, str) or not ciphertext:
                        continue
                    try:
                        plaintext = decrypt_cipher.decrypt(ciphertext)
                    except InvalidToken as error:
                        raise KeyRotationError(
                            f"failed to decrypt {spec.label} (row {row_id}); "
                            "check BANYAN_ENCRYPTION_KEY and BANYAN_ENCRYPTION_KEY_PREVIOUS"
                        ) from error
                    re_encrypted = new_cipher.encrypt(plaintext)
                    if new_cipher.decrypt(re_encrypted) != plaintext:
                        raise KeyRotationError(f"verification failed after re-encrypting {spec.label}")
                    if not dry_run:
                        setattr(row, spec.column_name, re_encrypted)
                    rotated_in_table += 1
                counts[spec.label] = rotated_in_table

            if dry_run:
                session.rollback()
                return RotationSummary(dry_run=True, counts=counts)

            audit.record(
                session,
                None,
                "key.rotated",
                target_type="encryption_key",
                target_id="BANYAN_ENCRYPTION_KEY",
                tables=counts,
                total_rows=sum(counts.values()),
                via="cli",
            )
            session.commit()

        if staged_secrets is not None and secrets_path is not None:
            commit_staged_secrets_file(staged_secrets, secrets_path)
            staged_secrets = None
    except BaseException:
        if staged_secrets is not None:
            staged_secrets.unlink(missing_ok=True)
        raise

    return RotationSummary(
        dry_run=False,
        counts=counts,
        secrets_file_updated=secrets_path,
    )
