"""Command line: ``banyan serve | worker | create-admin | seed-demo | db upgrade|check|backup``.

More commands (mcp, rotate-key, ...) arrive with their features.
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
from .config import Settings, get_settings


def _settings(args: argparse.Namespace) -> Settings:
    overrides: dict[str, Any] = {}
    for name in ("host", "port", "data_dir"):
        value = getattr(args, name, None)
        if value is not None:
            overrides[name] = value
    if getattr(args, "no_worker", False):
        overrides["run_worker"] = False
    if not overrides:
        return get_settings()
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
    db = Database(settings.resolved_database_url)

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
    db = Database(settings.resolved_database_url)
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
    db = Database(settings.resolved_database_url)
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

    db = Database(_settings(args).resolved_database_url)
    try:
        info = status(db)
        print(f"dialect:   {info.dialect}")
        print(f"server:    {info.server_version}")
        print(f"migration: {info.current or '(empty database)'} (head {info.head})")
        ok = info.up_to_date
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
    db = Database(settings.resolved_database_url)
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
    p = db.add_parser("check", help="dialect, server version, migration status")
    common(p)
    p.set_defaults(func=db_check)
    p = db.add_parser("backup", help="consistent SQLite snapshot (VACUUM INTO)")
    common(p)
    p.add_argument("--output", help="target file; default data/backups/banyan-<time>.db")
    p.set_defaults(func=db_backup)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
