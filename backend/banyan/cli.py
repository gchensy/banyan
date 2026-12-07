"""Command line: ``banyan serve | worker | mcp | create-admin | seed-demo | db ... | key rotate``.

``db`` subcommands: ``upgrade | check | backup | restore | export | import``.
"""

import argparse
import asyncio
import contextlib
import getpass
import os
import signal
import sys
from pathlib import Path
from typing import Any

from .clock import utcnow
from .config import Settings


def _settings(args: argparse.Namespace) -> Settings:
    overrides: dict[str, Any] = {}
    for name in ("host", "port", "data_dir"):
        value = getattr(args, name, None)
        if value is not None:
            overrides[name] = value
    if getattr(args, "no_worker", False):
        overrides["run_worker"] = False
    return Settings(**overrides)


def serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .main import create_app
    from .migrate import upgrade

    settings = _settings(args)
    snapshot = upgrade(settings.resolved_database_url, backup_dir=settings.data_dir / "backups")
    if snapshot:
        print(f"database snapshot before migrating: {snapshot}")
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host=settings.host, port=settings.port, log_level="info")
    )
    if settings.desktop:
        from .desktop import exit_with_parent

        def stop() -> None:
            server.should_exit = True

        exit_with_parent(stop)
    server.run()
    # Like uvicorn.run(): a server that never started (the port is taken) is a failure the desktop
    # shell must see in the exit code.
    return 0 if server.started else 3


def worker(args: argparse.Namespace) -> int:
    from . import flows
    from .db.base import Database
    from .keys import load_keys
    from .worker import Worker

    settings = _settings(args)
    keys = load_keys(settings)
    flows.configure(settings, keys=keys)
    db = Database.from_settings(settings)

    async def run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):  # Windows has no add_signal_handler
                loop.add_signal_handler(sig, stop.set)
        await Worker(db).run(stop)

    try:
        asyncio.run(run())
    finally:
        db.dispose()
    return 0


def mcp(args: argparse.Namespace) -> int:
    """MCP server over stdio: reads BANYAN_TOKEN from env (never argv) and keeps stdout pure JSON-RPC."""
    from . import flows
    from .db.base import Database
    from .keys import load_keys
    from .mcp import McpServer, configure_stderr_logging, serve_stdio
    from .ratelimit import TokenRateLimiter

    configure_stderr_logging()
    raw_token = os.environ.get("BANYAN_TOKEN", "").strip()
    if not raw_token:
        print(
            "BANYAN_TOKEN environment variable is required for `banyan mcp` "
            "(never pass API tokens on the command line)",
            file=sys.stderr,
        )
        return 2

    settings = _settings(args)
    keys = load_keys(settings)
    flows.configure(settings, keys=keys)
    db = Database.from_settings(settings)
    rate_limiter = TokenRateLimiter.from_settings(settings)
    server = McpServer(db=db, settings=settings, keys=keys, rate_limiter=rate_limiter)
    try:
        return asyncio.run(serve_stdio(server, raw_token=raw_token))
    except KeyboardInterrupt:
        return 0
    finally:
        db.dispose()


def seed_demo(args: argparse.Namespace) -> int:
    """Demo data on every screen (docs/10 §8): users demo (admin) and demo2, accounts on the four
    platforms, materials, ideas, bookmarks, two contents, publish jobs and D+7 numbers."""
    from . import demo
    from .db.base import Database
    from .migrate import upgrade

    settings = _settings(args)
    upgrade(settings.resolved_database_url, backup_dir=settings.data_dir / "backups")
    # From the environment, never argv: command lines end up in shell history and `ps`.
    password = os.environ.get("BANYAN_DEMO_PASSWORD") or None
    if password is not None and len(password) < 10:
        print("BANYAN_DEMO_PASSWORD must be at least 10 characters", file=sys.stderr)
        return 1
    db = Database.from_settings(settings)
    try:
        result = demo.seed(db, settings, password, force=args.force)
    except demo.AlreadySeeded as error:
        print(f"demo data is already there ({error})", file=sys.stderr)
        return 1
    except (demo.NotEmpty, demo.SeedFailed, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        db.dispose()
    summary = ", ".join(f"{count} {name}" for name, count in result.counts.items())
    print(f"demo data created: {summary}")
    print(f"sign in as '{demo.DEMO_ADMIN}' (admin) or '{demo.DEMO_MEMBER}' (member)")
    if result.generated_password:
        print(f"password for both: {result.password}   (set BANYAN_DEMO_PASSWORD to choose one)")
    return 0


def create_admin(args: argparse.Namespace) -> int:
    """The alternative to the setup code: create an administrator from the server's shell."""
    from . import audit
    from .db.base import Database
    from .errors import ApiError
    from .migrate import upgrade
    from .services import identity

    settings = _settings(args)
    upgrade(settings.resolved_database_url, backup_dir=settings.data_dir / "backups")
    password = os.environ.get("BANYAN_ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Password (10+ characters): ")
        if password != getpass.getpass("Repeat password: "):
            print("passwords do not match", file=sys.stderr)
            return 1
    if len(password) < 10:
        print("the password must be at least 10 characters", file=sys.stderr)
        return 1
    db = Database.from_settings(settings)
    try:
        with db.session() as session:
            user = identity.create_user(
                session,
                username=args.username,
                email=args.email,
                password=password,
                display_name=args.display_name or args.username,
                role="admin",
            )
            audit.record(
                session, None, "user.created", target_type="user", target_id=user.id, role="admin", via="cli"
            )
            session.commit()
            print(f"administrator '{user.username}' created")
            return 0
    except ApiError as error:
        print(error.message, file=sys.stderr)
        return 1
    finally:
        db.dispose()


def db_upgrade(args: argparse.Namespace) -> int:
    from .migrate import upgrade

    settings = _settings(args)
    snapshot = upgrade(settings.resolved_database_url, backup_dir=settings.data_dir / "backups")
    print(f"upgraded{f'; snapshot at {snapshot}' if snapshot else ''}")
    return 0


def db_check(args: argparse.Namespace) -> int:
    from .db import postgres
    from .db.base import Database
    from .migrate import status

    db = Database.from_settings(_settings(args))
    try:
        info = status(db)
        print(f"dialect:   {info.dialect}")
        print(f"server:    {info.server_version}")
        print(f"migration: {info.current or '(empty database)'} (head {info.head})")
        print(f"fts:       {info.fts}")
        print(f"pool:      {info.pool}")
        ok = info.up_to_date
        if db.dialect == "sqlite" and not info.json_ok:
            print("SQLite JSON functions are not available in this build", file=sys.stderr)
            ok = False
        if db.dialect == "postgresql":
            with db.engine.connect() as connection:
                if not postgres.server_version_ok(connection):
                    print(f"PostgreSQL {postgres.MIN_VERSION}+ is required", file=sys.stderr)
                    ok = False
        if not info.up_to_date:
            print("the schema is behind; run `banyan db upgrade`", file=sys.stderr)
        return 0 if ok else 1
    finally:
        db.dispose()


def db_backup(args: argparse.Namespace) -> int:
    from .db import sqlite
    from .db.base import Database

    settings = _settings(args)
    db = Database.from_settings(settings)
    try:
        if db.dialect != "sqlite":
            print("PostgreSQL: back up with pg_dump (docs/13 §3.4)", file=sys.stderr)
            return 2
        target = (
            Path(args.output)
            if args.output
            else (settings.data_dir / "backups" / f"banyan-{utcnow():%Y%m%d-%H%M%S}.db")
        )
        print(sqlite.backup_to(db.engine, target))
        return 0
    finally:
        db.dispose()


def db_restore(args: argparse.Namespace) -> int:
    import sqlite3

    from sqlalchemy.exc import SQLAlchemyError

    from .db import sqlite

    settings = _settings(args)
    url = settings.resolved_database_url
    if not url.startswith("sqlite"):
        print(
            "PostgreSQL: restore with pg_restore (docs/13 §3.4), or use `banyan db import` "
            "for logical archives",
            file=sys.stderr,
        )
        return 2
    safety_backup = (
        None
        if args.no_safety_backup
        else (settings.data_dir / "backups" / f"banyan-{utcnow():%Y%m%d-%H%M%S-%f}-before-restore.db")
    )
    try:
        target, revision, saved = sqlite.restore_from(
            args.input,
            url,
            force=args.force,
            safety_backup_path=safety_backup,
        )
    except (FileNotFoundError, FileExistsError, ValueError, OSError, SQLAlchemyError, sqlite3.Error) as error:
        print(str(error), file=sys.stderr)
        return 1
    if saved is not None:
        print(f"previous database backed up to {saved}")
    print(f"restored {target} (revision {revision or 'unknown'}) from {args.input}")
    return 0


def db_export(args: argparse.Namespace) -> int:
    from .db import transfer
    from .db.base import Database

    settings = _settings(args)
    db = Database.from_settings(settings, for_migrations=True)
    try:
        result = transfer.export_database(db, args.output)
    except (transfer.TransferError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        db.dispose()
    print(
        f"exported {result.total_rows} rows across {len(result.table_counts)} tables "
        f"(dialect={result.dialect}, revision={result.revision}) to {result.path}"
    )
    return 0


def db_import(args: argparse.Namespace) -> int:
    from .db import transfer
    from .db.base import Database

    settings = _settings(args)
    db = Database.from_settings(settings, for_migrations=True)
    try:
        result = transfer.import_database(db, args.input, force=args.force)
    except (FileNotFoundError, transfer.TransferError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        db.dispose()
    print(
        f"imported {result.total_rows} rows across {len(result.table_counts)} tables "
        f"({result.source_dialect} -> {result.target_dialect}, revision={result.revision}) "
        f"from {result.path}"
    )
    return 0


def key_rotate(args: argparse.Namespace) -> int:
    from . import crypto, keys
    from .db.base import Database
    from .migrate import current_revision

    settings = _settings(args)
    try:
        current = keys.load_existing_keys(settings)
    except keys.InvalidKeys as error:
        print(str(error), file=sys.stderr)
        return 1

    explicit_new_key: str | None = args.new_key or os.environ.get("BANYAN_NEW_ENCRYPTION_KEY") or None
    if explicit_new_key is None:
        if not args.write_secrets and not args.dry_run:
            print(
                "refusing to rotate with an unsaved generated key: pass --write-secrets to update "
                "secrets.env, provide --new-key / BANYAN_NEW_ENCRYPTION_KEY, or use --dry-run",
                file=sys.stderr,
            )
            return 2
        new_key = keys.new_encryption_key()
    else:
        new_key = explicit_new_key

    secrets_path = (settings.data_dir / keys.FILE_NAME) if (args.write_secrets and not args.dry_run) else None
    if args.write_secrets and current.source == "environment":
        print(
            "warning: BANYAN_ENCRYPTION_KEY is set in the environment and overrides secrets.env "
            "until updated",
            file=sys.stderr,
        )

    db = Database.from_settings(settings, for_migrations=True)
    try:
        if current_revision(db) is None:
            print("database is not migrated; run `banyan db upgrade` first", file=sys.stderr)
            return 1
        summary = crypto.rotate_encryption_key(
            db,
            old_key=current.encryption_key,
            new_key=new_key,
            previous_keys=current.previous_encryption_keys,
            dry_run=args.dry_run,
            secrets_path=secrets_path,
            secret_key=current.secret_key,
        )
    except (crypto.KeyRotationError, keys.InvalidKeys, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        db.dispose()

    breakdown = ", ".join(f"{col}: {count}" for col, count in summary.counts.items())
    if summary.dry_run:
        print(f"dry-run ok: verified {summary.total_rows} encrypted rows ({breakdown}); no changes written")
    else:
        print(f"rotated {summary.total_rows} encrypted rows ({breakdown})")
        if summary.secrets_file_updated is not None:
            print(f"updated {summary.secrets_file_updated} (mode 0600)")
        else:
            print("update BANYAN_ENCRYPTION_KEY in your environment/secret manager before restarting Banyan")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="banyan", description="Banyan social media manager")
    commands = parser.add_subparsers(dest="command", required=True)

    def common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--data-dir", type=Path, help="overrides BANYAN_DATA_DIR")

    p = commands.add_parser("serve", help="UI + API + MCP on one port; runs migrations first")
    common(p)
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--no-worker", action="store_true", help="do not run the job worker in-process")
    p.set_defaults(func=serve)

    p = commands.add_parser("worker", help="run the job worker as its own process")
    common(p)
    p.set_defaults(func=worker)

    p = commands.add_parser("mcp", help="run the MCP server over stdio (reads BANYAN_TOKEN from environment)")
    common(p)
    p.set_defaults(func=mcp)

    p = commands.add_parser(
        "create-admin", help="create an administrator (password from BANYAN_ADMIN_PASSWORD or a prompt)"
    )
    common(p)
    p.add_argument("--username", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--display-name")
    p.set_defaults(func=create_admin)

    p = commands.add_parser(
        "seed-demo", help="demo users, accounts, contents, ideas and numbers for every screen"
    )
    p.add_argument("--data-dir", dest="data_dir", type=Path)
    p.add_argument("--force", action="store_true", help="seed even though the database already has users")
    p.set_defaults(func=seed_demo)

    db = commands.add_parser("db", help="database maintenance").add_subparsers(
        dest="db_command", required=True
    )
    p = db.add_parser("upgrade", help="apply pending migrations (SQLite: snapshot first)")
    common(p)
    p.set_defaults(func=db_upgrade)
    p = db.add_parser("check", help="dialect, server version, migration, FTS and pool status")
    common(p)
    p.set_defaults(func=db_check)
    p = db.add_parser("backup", help="consistent SQLite snapshot (VACUUM INTO)")
    common(p)
    p.add_argument("--output", help="target file; default data/backups/banyan-<time>.db")
    p.set_defaults(func=db_backup)
    p = db.add_parser("restore", help="restore a SQLite snapshot created by `banyan db backup`")
    common(p)
    p.add_argument("input", type=Path, help="path to the SQLite backup file")
    p.add_argument("--force", action="store_true", help="replace an existing target database file")
    p.add_argument(
        "--no-safety-backup",
        action="store_true",
        help="skip taking a pre-restore backup of the existing SQLite database",
    )
    p.set_defaults(func=db_restore)
    p = db.add_parser("export", help="export a portable logical dump (ZIP) across SQLite/PostgreSQL")
    common(p)
    p.add_argument("output", type=Path, help="output archive path (e.g. banyan-export.zip)")
    p.set_defaults(func=db_export)
    p = db.add_parser("import", help="import a portable logical dump into a migrated database")
    common(p)
    p.add_argument("input", type=Path, help="input archive path created by `banyan db export`")
    p.add_argument(
        "--force",
        action="store_true",
        help="wipe and replace all existing data in the target database",
    )
    p.set_defaults(func=db_import)

    key = commands.add_parser("key", help="encryption key management").add_subparsers(
        dest="key_command", required=True
    )
    p = key.add_parser("rotate", help="re-encrypt all stored secrets with a new BANYAN_ENCRYPTION_KEY")
    common(p)
    p.add_argument(
        "--new-key",
        help=(
            "explicit replacement Fernet key (or set BANYAN_NEW_ENCRYPTION_KEY; "
            "auto-generated with --write-secrets)"
        ),
    )
    p.add_argument(
        "--write-secrets",
        action="store_true",
        help="atomically update $BANYAN_DATA_DIR/secrets.env (mode 0600) with the new key",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="verify decryption and test re-encryption without modifying the database or secrets.env",
    )
    p.set_defaults(func=key_rotate)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
