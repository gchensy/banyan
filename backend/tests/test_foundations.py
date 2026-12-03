"""Keys, encryption, feature switches, per-user scoping, throttling and the create-admin command."""

import os
import stat
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from banyan import features, keys
from banyan.actors import Actor
from banyan.cli import main as cli
from banyan.config import Settings
from banyan.db.base import Database
from banyan.errors import ApiError
from banyan.models import ApiToken, User
from banyan.security import Cipher, digest
from banyan.services import identity
from banyan.services.ratelimit import FailureLimiter
from banyan.services.scope import get_owned, owned


def test_keys_are_generated_once_and_reused(tmp_path: Path) -> None:
    first = keys.load_keys(Settings(data_dir=tmp_path))
    assert first.source == "generated"
    path = tmp_path / keys.FILE_NAME
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    second = keys.load_keys(Settings(data_dir=tmp_path))
    assert second.source == "file"
    assert (second.secret_key, second.encryption_key) == (first.secret_key, first.encryption_key)


def test_environment_keys_win_and_must_come_as_a_pair(tmp_path: Path) -> None:
    secret, enc = keys.new_secret_key(), keys.new_encryption_key()
    got = keys.load_keys(Settings(data_dir=tmp_path, secret_key=secret, encryption_key=enc))
    assert (got.secret_key, got.encryption_key, got.source) == (secret, enc, "environment")
    assert not (tmp_path / keys.FILE_NAME).exists()
    with pytest.raises(keys.InvalidKeys, match="both"):
        keys.load_keys(Settings(data_dir=tmp_path, secret_key=secret))


@pytest.mark.parametrize(
    ("secret", "enc", "message"),
    [("short", None, "at least"), (None, "not-base64!!", "base64"), (None, "YWJj", "32 bytes")],
)
def test_unusable_keys_are_refused(tmp_path: Path, secret: str | None, enc: str | None, message: str) -> None:
    with pytest.raises(keys.InvalidKeys, match=message):
        keys.load_keys(
            Settings(
                data_dir=tmp_path,
                secret_key=secret or keys.new_secret_key(),
                encryption_key=enc or keys.new_encryption_key(),
            )
        )


def test_cipher_round_trips_and_rejects_other_keys() -> None:
    cipher = Cipher(keys.new_encryption_key())
    sealed = cipher.encrypt("x-api-token")
    assert "x-api-token" not in sealed and cipher.decrypt(sealed) == "x-api-token"
    with pytest.raises(Exception):  # noqa: B017 - cryptography's InvalidToken
        Cipher(keys.new_encryption_key()).decrypt(sealed)


def test_features_read_settings_and_unknown_names_fail() -> None:
    assert features.enabled("signup", Settings(signup_mode="approval"))
    assert not features.enabled("signup", Settings(signup_mode="closed"))
    with pytest.raises(KeyError):
        features.enabled("publish_gate", Settings())


def test_owned_queries_only_see_the_actors_rows(db: Database) -> None:
    with db.session() as session:
        mel = identity.create_user(
            session, username="mel", email="m@example.com", password="x" * 12, display_name=""
        )
        sam = identity.create_user(
            session, username="sam", email="s@example.com", password="x" * 12, display_name=""
        )
        for user in (mel, sam):
            session.add(
                ApiToken(
                    user_id=user.id, name=user.username, token_hash=digest(user.username), scopes=["read"]
                )
            )
        session.commit()
        as_mel = Actor.human(mel.id, "member")
        names = session.scalars(owned(select(ApiToken.name), ApiToken.user_id, as_mel)).all()
        assert names == ["mel"]
        sams = session.scalar(select(ApiToken).where(ApiToken.user_id == sam.id))
        assert sams is not None
        with pytest.raises(ApiError) as missing:
            get_owned(session, ApiToken, sams.id, ApiToken.user_id, as_mel, what="API token")
        assert missing.value.status == 404
        with pytest.raises(ApiError):
            get_owned(session, ApiToken, uuid.uuid4(), ApiToken.user_id, as_mel)


def test_failure_limiter_blocks_after_the_limit_and_resets() -> None:
    limiter = FailureLimiter(limit=3, window=60)
    for _ in range(3):
        assert limiter.blocked_for("k") == 0
        limiter.fail("k")
    assert limiter.blocked_for("k") > 0
    assert limiter.blocked_for("other") == 0
    limiter.reset("k")
    assert limiter.blocked_for("k") == 0


def test_failure_limiter_forgets_addresses_without_recent_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = FailureLimiter(limit=3, window=60)
    for n in range(100):
        limiter.blocked_for(f"addr-{n}")  # asking keeps nothing
    limiter.fail("k")
    assert set(limiter._failures) == {"k"}
    later = time.monotonic() + 61
    monkeypatch.setattr(time, "monotonic", lambda: later)
    assert limiter.blocked_for("k") == 0 and limiter._failures == {}


def test_create_admin_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BANYAN_ADMIN_PASSWORD", "a-long-password")
    monkeypatch.delenv("BANYAN_DATABASE_URL", raising=False)
    args = ["create-admin", "--data-dir", str(tmp_path), "--username", "Root", "--email", "root@example.com"]
    assert cli(args) == 0
    assert "administrator 'root' created" in capsys.readouterr().out
    assert cli(args) == 1  # already taken
    db = Database(f"sqlite:///{(tmp_path / 'banyan.db').resolve()}")
    try:
        with db.read_session() as session:
            user = session.scalar(select(User))
            assert user is not None and (user.role, user.status) == ("admin", "active")
    finally:
        db.dispose()
    os.environ.pop("BANYAN_ADMIN_PASSWORD", None)


def test_a_key_file_being_written_by_another_process_is_waited_for(tmp_path: Path) -> None:
    path = tmp_path / keys.FILE_NAME
    path.write_text("")
    with pytest.raises(keys.InvalidKeys, match="no keys"):
        keys._wait_for_keys(path, attempts=2, delay=0.01)
    path.write_text("BANYAN_SECRET_KEY=" + "s" * 40 + "\nBANYAN_ENCRYPTION_KEY=e\n")
    assert keys._wait_for_keys(path, attempts=1) == ("s" * 40, "e")
