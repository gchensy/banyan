"""MultiFernet support, encrypted-column registry, and ``banyan key rotate`` (docs/11 §1)."""

import stat
from pathlib import Path

import pytest
from cryptography.fernet import InvalidToken
from sqlalchemy import select

from banyan import crypto, keys
from banyan.cli import main as cli
from banyan.config import Settings
from banyan.crypto import Cipher, KeyRotationError
from banyan.db.base import Base, Database
from banyan.models import Account, AccountCredential, AuditLog, Channel, Webhook
from banyan.services import identity


def test_encrypted_column_registry_covers_every_enc_column_in_models() -> None:
    """Regression guard: adding a new `*_enc` column without registering it breaks key rotation."""
    model_enc_cols = {
        f"{tbl.name}.{col.name}"
        for tbl in Base.metadata.sorted_tables
        for col in tbl.columns
        if col.name.endswith("_enc")
    }
    registered = {spec.label for spec in crypto.ENCRYPTED_COLUMNS}
    assert model_enc_cols == registered


def test_multifernet_cipher_and_previous_keys_config(tmp_path: Path) -> None:
    k1 = keys.new_encryption_key()
    k2 = keys.new_encryption_key()
    k3 = keys.new_encryption_key()
    secret = keys.new_secret_key()

    ct1 = Cipher(k1).encrypt("secret-from-k1")
    ct2 = Cipher(k2).encrypt("secret-from-k2")

    multi = Cipher(k3, previous_keys=[k2, k1])
    assert multi.decrypt(ct1) == "secret-from-k1"
    assert multi.decrypt(ct2) == "secret-from-k2"

    # Encrypt always uses primary key (k3), not older keys.
    fresh = multi.encrypt("fresh-secret")
    assert Cipher(k3).decrypt(fresh) == "fresh-secret"
    with pytest.raises(InvalidToken):
        Cipher(k1).decrypt(fresh)

    # rotate() re-encrypts old ciphertext under primary key.
    rotated = multi.rotate(ct1)
    assert Cipher(k3).decrypt(rotated) == "secret-from-k1"

    # Settings + load_keys parse comma-separated BANYAN_ENCRYPTION_KEY_PREVIOUS and hide secrets in repr.
    settings = Settings(
        data_dir=tmp_path,
        secret_key=secret,
        encryption_key=k3,
        encryption_key_previous=f" {k2} , {k1} ",
    )
    assert secret not in repr(settings) and k3 not in repr(settings) and k1 not in repr(settings)
    loaded = keys.load_keys(settings)
    assert loaded.previous_encryption_keys == (k2, k1)
    assert secret not in repr(loaded) and k3 not in repr(loaded) and k1 not in repr(loaded)
    assert Cipher.from_keys(loaded).decrypt(ct1) == "secret-from-k1"

    with pytest.raises(keys.InvalidKeys, match="BANYAN_ENCRYPTION_KEY_PREVIOUS"):
        keys.load_keys(
            Settings(
                data_dir=tmp_path,
                secret_key=secret,
                encryption_key=k3,
                encryption_key_previous="not-a-valid-key",
            )
        )


def test_rotate_encryption_key_dry_run_commit_and_rollback(db: Database) -> None:
    k_oldest = keys.new_encryption_key()
    k_old = keys.new_encryption_key()
    k_new = keys.new_encryption_key()

    with db.session() as session:
        admin = identity.create_user(
            session, username="rotadmin", email="rot@example.com", password="x" * 12, display_name="Admin"
        )
        x_acct = Account(owner_id=admin.id, platform_code="x", handle="@rot", display_name="Rot")
        session.add(x_acct)
        session.flush()
        cred = AccountCredential(
            account_id=x_acct.id,
            kind="oauth",
            secret_enc=Cipher(k_old).encrypt('{"bearer_token":"x-cred-secret-1"}'),
            meta={"auth_mode": "oauth2"},
        )
        ch_enc = Channel(
            owner_id=admin.id,
            name="MCP Secret",
            kind="mcp",
            config_enc=Cipher(k_oldest).encrypt('{"token":"chan-secret-1"}'),
        )
        ch_plain = Channel(owner_id=admin.id, name="No Secret", kind="extension", config_enc=None)
        wh1 = Webhook(
            name="WH1",
            url="https://hooks.example.com/1",
            secret_enc=Cipher(k_old).encrypt("whsec_first_secret_123456"),
            events=["publish.success"],
            created_by=admin.id,
        )
        wh2 = Webhook(
            name="WH2",
            url="https://hooks.example.com/2",
            secret_enc=Cipher(k_old).encrypt("whsec_second_secret_789012"),
            events=["publish.failed"],
            created_by=admin.id,
        )
        session.add_all([cred, ch_enc, ch_plain, wh1, wh2])
        session.commit()
        cred_id, ch_id, wh1_id, wh2_id = cred.id, ch_enc.id, wh1.id, wh2.id
        orig_cred_ct, orig_ch_ct, orig_wh1_ct = cred.secret_enc, ch_enc.config_enc, wh1.secret_enc

    # 1. Dry-run verifies decryption (including k_oldest via previous_keys) without mutating DB.
    dry = crypto.rotate_encryption_key(
        db, old_key=k_old, previous_keys=[k_oldest], new_key=k_new, dry_run=True
    )
    assert dry.dry_run is True
    assert dry.counts == {
        "account_credentials.secret_enc": 1,
        "channels.config_enc": 1,
        "webhooks.secret_enc": 2,
    }
    assert dry.total_rows == 4
    with db.read_session() as session:
        assert session.get_one(AccountCredential, cred_id).secret_enc == orig_cred_ct
        assert session.get_one(Channel, ch_id).config_enc == orig_ch_ct
        assert session.get_one(Webhook, wh1_id).secret_enc == orig_wh1_ct
        assert session.scalar(select(AuditLog).where(AuditLog.action == "key.rotated")) is None

    # 2. Failure on one undecryptable row rolls back the entire transaction cleanly!
    with pytest.raises(KeyRotationError, match="failed to decrypt channels.config_enc") as exc_info:
        crypto.rotate_encryption_key(db, old_key=k_old, new_key=k_new)  # missing k_oldest!
    assert "chan-secret-1" not in str(exc_info.value)
    with db.read_session() as session:
        assert session.get_one(AccountCredential, cred_id).secret_enc == orig_cred_ct
        assert session.get_one(Channel, ch_id).config_enc == orig_ch_ct
        assert session.get_one(Webhook, wh1_id).secret_enc == orig_wh1_ct

    # 3. Same key refused
    with pytest.raises(KeyRotationError, match="must differ"):
        crypto.rotate_encryption_key(db, old_key=k_old, new_key=k_old)

    # 4. Real rotation succeeds transactionally and writes an audit record without secret values
    summary = crypto.rotate_encryption_key(db, old_key=k_old, previous_keys=[k_oldest], new_key=k_new)
    assert summary.dry_run is False and summary.total_rows == 4
    new_cipher = Cipher(k_new)
    old_cipher = Cipher(k_old, previous_keys=[k_oldest])
    with db.read_session() as session:
        rot_cred = session.get_one(AccountCredential, cred_id)
        rot_ch = session.get_one(Channel, ch_id)
        rot_wh1 = session.get_one(Webhook, wh1_id)
        rot_wh2 = session.get_one(Webhook, wh2_id)
        assert rot_cred.secret_enc != orig_cred_ct
        assert new_cipher.decrypt(rot_cred.secret_enc) == '{"bearer_token":"x-cred-secret-1"}'
        assert rot_ch.config_enc is not None and rot_ch.config_enc != orig_ch_ct
        assert new_cipher.decrypt(rot_ch.config_enc) == '{"token":"chan-secret-1"}'
        assert new_cipher.decrypt(rot_wh1.secret_enc) == "whsec_first_secret_123456"
        assert new_cipher.decrypt(rot_wh2.secret_enc) == "whsec_second_secret_789012"
        with pytest.raises(InvalidToken):
            old_cipher.decrypt(rot_wh1.secret_enc)
        entry = session.scalar(select(AuditLog).where(AuditLog.action == "key.rotated"))
        assert entry is not None
        assert entry.meta["total_rows"] == 4
        assert k_new not in str(entry.meta) and k_old not in str(entry.meta)


def test_key_rotate_cli_write_secrets_and_safety_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BANYAN_DATABASE_URL", raising=False)
    monkeypatch.delenv("BANYAN_SECRET_KEY", raising=False)
    monkeypatch.delenv("BANYAN_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("BANYAN_ENCRYPTION_KEY_PREVIOUS", raising=False)
    monkeypatch.delenv("BANYAN_NEW_ENCRYPTION_KEY", raising=False)

    data_dir = tmp_path / "data"
    assert cli(["db", "upgrade", "--data-dir", str(data_dir)]) == 0
    capsys.readouterr()

    # Refuses when no keys exist yet (never silently generates keys to rotate)
    assert cli(["key", "rotate", "--data-dir", str(data_dir), "--dry-run"]) == 1
    assert "No existing keys" in capsys.readouterr().err

    # Bootstrap secrets.env as first startup does
    initial = keys.load_keys(Settings(data_dir=data_dir))
    secrets_file = data_dir / keys.FILE_NAME
    assert initial.source == "generated"

    db_url = f"sqlite:///{(data_dir / 'banyan.db').resolve()}"
    plain_secret = "whsec_cli_secret_value_abcdef123456"
    db = Database(db_url)
    try:
        with db.session() as session:
            wh = Webhook(
                name="CLI Webhook",
                url="https://hooks.example.com/cli",
                secret_enc=Cipher(initial.encryption_key).encrypt(plain_secret),
                events=["publish.success"],
            )
            session.add(wh)
            session.commit()
            wh_id = wh.id
    finally:
        db.dispose()

    # Refuses auto-generated key without --write-secrets (would lock out the user!)
    assert cli(["key", "rotate", "--data-dir", str(data_dir)]) == 2
    assert "refusing to rotate" in capsys.readouterr().err

    # --dry-run works without --write-secrets and leaves secrets.env untouched
    assert cli(["key", "rotate", "--data-dir", str(data_dir), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "dry-run ok: verified 1 encrypted rows" in out
    assert plain_secret not in out and initial.encryption_key not in out
    assert keys.load_keys(Settings(data_dir=data_dir)).encryption_key == initial.encryption_key

    # --write-secrets atomically updates secrets.env (0600), keeps secret_key, rotates DB!
    assert cli(["key", "rotate", "--data-dir", str(data_dir), "--write-secrets"]) == 0
    captured = capsys.readouterr()
    assert "rotated 1 encrypted rows" in captured.out
    assert "updated" in captured.out
    assert stat.S_IMODE(secrets_file.stat().st_mode) == 0o600

    reloaded = keys.load_keys(Settings(data_dir=data_dir))
    assert reloaded.secret_key == initial.secret_key
    assert reloaded.encryption_key != initial.encryption_key
    # Output never prints old key, new key, CSRF secret, or plaintext webhook secret!
    combined_output = captured.out + captured.err
    for forbidden_str in (initial.encryption_key, reloaded.encryption_key, initial.secret_key, plain_secret):
        assert forbidden_str not in combined_output

    # Reloaded key decrypts the rotated row; old key fails.
    db = Database(db_url)
    try:
        with db.read_session() as session:
            rotated_wh = session.get_one(Webhook, wh_id)
            assert Cipher.from_keys(reloaded).decrypt(rotated_wh.secret_enc) == plain_secret
            with pytest.raises(InvalidToken):
                Cipher(initial.encryption_key).decrypt(rotated_wh.secret_enc)
    finally:
        db.dispose()

    # Explicit --new-key without --write-secrets rotates DB and warns operator to update env
    explicit_key = keys.new_encryption_key()
    assert cli(["key", "rotate", "--data-dir", str(data_dir), f"--new-key={explicit_key}"]) == 0
    captured2 = capsys.readouterr()
    assert "rotated 1 encrypted rows" in captured2.out
    assert explicit_key not in captured2.out + captured2.err
    db = Database(db_url)
    try:
        with db.read_session() as session:
            assert Cipher(explicit_key).decrypt(session.get_one(Webhook, wh_id).secret_enc) == plain_secret
    finally:
        db.dispose()

    # Rotation via BANYAN_NEW_ENCRYPTION_KEY env var (keeps key out of argv)
    env_new_key = keys.new_encryption_key()
    monkeypatch.setenv("BANYAN_SECRET_KEY", reloaded.secret_key)
    monkeypatch.setenv("BANYAN_ENCRYPTION_KEY", explicit_key)
    monkeypatch.setenv("BANYAN_NEW_ENCRYPTION_KEY", env_new_key)
    assert cli(["key", "rotate", "--data-dir", str(data_dir)]) == 0
    captured3 = capsys.readouterr()
    assert "rotated 1 encrypted rows" in captured3.out
    assert env_new_key not in captured3.out + captured3.err
    db = Database(db_url)
    try:
        with db.read_session() as session:
            assert Cipher(env_new_key).decrypt(session.get_one(Webhook, wh_id).secret_enc) == plain_secret
    finally:
        db.dispose()
