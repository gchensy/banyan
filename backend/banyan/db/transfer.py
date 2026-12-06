"""Portable logical database export and import across SQLite and PostgreSQL (docs/03 §9, docs/13 §3.3).

Archive format (``banyan-db-export`` v1): a compressed ZIP file containing:
- ``manifest.json``: format metadata, Alembic revision, source dialect, export timestamp, and
  per-table row counts in FK-safe topological order.
- ``tables/<table_name>.jsonl``: newline-delimited JSON objects, one per row, preserving UUIDs,
  timezone-aware UTC ISO timestamps, dates, JSON payloads, and Fernet ciphertexts verbatim.

This module uses SQLAlchemy Core portable types only; SQLite-specific FTS rebuild / FK checks are
delegated to ``banyan.db.sqlite``.
"""

import json
import os
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Connection,
    Date,
    Integer,
    String,
    Table,
    Text,
    Uuid,
    delete,
    func,
    select,
    update,
)

from .. import __version__
from .. import models as _models  # noqa: F401 - ensure every ORM table is registered on Base.metadata
from ..clock import utcnow
from ..migrate import current_revision
from ..models import MANUAL_CHANNEL_ID
from . import sqlite
from .base import Base, Database
from .types import UTCDateTime

EXPORT_FORMAT = "banyan-db-export"
FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
BATCH_SIZE = 500


class TransferError(RuntimeError):
    """Base error for database export / import failures."""


class SchemaMismatchError(TransferError):
    """Target database schema revision does not match the archive."""


class TargetNotEmptyError(TransferError):
    """Target database already contains data and ``--force`` was not supplied."""


@dataclass(frozen=True)
class ExportResult:
    path: Path
    revision: str
    dialect: str
    table_counts: dict[str, int]

    @property
    def total_rows(self) -> int:
        return sum(self.table_counts.values())


@dataclass(frozen=True)
class ImportResult:
    path: Path
    revision: str
    source_dialect: str
    target_dialect: str
    table_counts: dict[str, int]

    @property
    def total_rows(self) -> int:
        return sum(self.table_counts.values())


def _self_fk_columns(table: Table) -> list[str]:
    return [fk.parent.name for fk in table.foreign_keys if fk.column.table.name == table.name]


def _serialize_value(table_name: str, col_name: str, col_type: Any, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(col_type, Uuid):
        return str(value)
    if isinstance(col_type, UTCDateTime):
        if not isinstance(value, datetime):
            raise TransferError(f"{table_name}.{col_name} expected datetime, got {type(value).__name__}")
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    if isinstance(col_type, Date):
        if not isinstance(value, date):
            raise TransferError(f"{table_name}.{col_name} expected date, got {type(value).__name__}")
        return value.isoformat()
    if isinstance(col_type, Boolean):
        return bool(value)
    if isinstance(col_type, (Integer, BigInteger)):
        return int(value)
    if isinstance(col_type, JSON):
        return value
    if isinstance(col_type, (String, Text)):
        return str(value)
    raise TransferError(f"unsupported column type for {table_name}.{col_name}: {type(col_type).__name__}")


def _deserialize_value(table_name: str, col_name: str, col_type: Any, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(col_type, Uuid):
        if not isinstance(value, str):
            raise TransferError(f"{table_name}.{col_name} expected UUID string")
        try:
            return uuid.UUID(value)
        except ValueError as error:
            raise TransferError(f"{table_name}.{col_name} invalid UUID: {value!r}") from error
    if isinstance(col_type, UTCDateTime):
        if not isinstance(value, str):
            raise TransferError(f"{table_name}.{col_name} expected ISO timestamp string")
        try:
            dt = datetime.fromisoformat(value)
        except ValueError as error:
            raise TransferError(f"{table_name}.{col_name} invalid timestamp: {value!r}") from error
        if dt.tzinfo is None:
            raise TransferError(f"{table_name}.{col_name} timestamp is missing timezone: {value!r}")
        return dt.astimezone(UTC)
    if isinstance(col_type, Date):
        if not isinstance(value, str):
            raise TransferError(f"{table_name}.{col_name} expected ISO date string")
        try:
            return date.fromisoformat(value)
        except ValueError as error:
            raise TransferError(f"{table_name}.{col_name} invalid date: {value!r}") from error
    if isinstance(col_type, Boolean):
        if not isinstance(value, bool):
            raise TransferError(f"{table_name}.{col_name} expected boolean")
        return value
    if isinstance(col_type, (Integer, BigInteger)):
        if not isinstance(value, int) or isinstance(value, bool):
            raise TransferError(f"{table_name}.{col_name} expected integer")
        return value
    if isinstance(col_type, JSON):
        return value
    if isinstance(col_type, (String, Text)):
        if not isinstance(value, str):
            raise TransferError(f"{table_name}.{col_name} expected string")
        return value
    raise TransferError(f"unsupported column type for {table_name}.{col_name}: {type(col_type).__name__}")


def _order_self_fk_rows(rows: list[dict[str, Any]], self_fks: list[str]) -> list[dict[str, Any]]:
    """Order rows of a self-referential table so parent rows appear before child rows."""
    if not rows or not self_fks:
        return rows
    by_id: dict[Any, dict[str, Any]] = {row["id"]: row for row in rows}
    children: dict[Any, list[Any]] = defaultdict(list)
    in_degree: dict[Any, int] = {}
    for row in rows:
        rid = row["id"]
        deps = 0
        for col in self_fks:
            parent_id = row.get(col)
            if parent_id is not None and parent_id != rid and parent_id in by_id:
                children[parent_id].append(rid)
                deps += 1
        in_degree[rid] = deps

    ready = [row["id"] for row in rows if in_degree[row["id"]] == 0]
    ordered: list[dict[str, Any]] = []
    seen: set[Any] = set()
    idx = 0
    while idx < len(ready):
        rid = ready[idx]
        idx += 1
        if rid in seen:
            continue
        seen.add(rid)
        ordered.append(by_id[rid])
        for child_id in children.get(rid, ()):
            in_degree[child_id] -= 1
            if in_degree[child_id] == 0:
                ready.append(child_id)
    # Append any cyclic remainder deterministically; import handles self-FKs in two passes too.
    for row in rows:
        if row["id"] not in seen:
            ordered.append(row)
    return ordered


def _iter_table_rows(connection: Connection, table: Table) -> Iterator[dict[str, Any]]:
    pk_cols = list(table.primary_key.columns)
    stmt = select(table).order_by(*pk_cols) if pk_cols else select(table)
    self_fks = _self_fk_columns(table)
    if self_fks:
        raw_rows = [dict(mapping) for mapping in connection.execute(stmt).mappings().all()]
        yield from _order_self_fk_rows(raw_rows, self_fks)
        return
    result = connection.execute(stmt).mappings()
    for mapping in result:
        yield dict(mapping)


def export_database(db: Database, output_path: Path) -> ExportResult:
    """Export every persistent table to a portable compressed ZIP archive (mode 0600)."""
    revision = current_revision(db)
    if revision is None:
        raise TransferError("database has no schema revision; run `banyan db upgrade` first")

    target = output_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name(f".{target.name}.export-{uuid.uuid4().hex}.tmp")
    table_counts: dict[str, int] = {}

    try:
        # Restrictive permissions: archives include encrypted credentials and password hashes.
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        with (
            db.module.snapshot_read(db.read_engine) as connection,
            zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive,
        ):
            table_manifest: list[dict[str, Any]] = []
            for tbl in Base.metadata.sorted_tables:
                cols = list(tbl.columns)
                count = 0
                with archive.open(f"tables/{tbl.name}.jsonl", "w") as raw_stream:
                    for row in _iter_table_rows(connection, tbl):
                        encoded = {
                            col.name: _serialize_value(tbl.name, col.name, col.type, row[col.name])
                            for col in cols
                        }
                        line = json.dumps(encoded, ensure_ascii=False, separators=(",", ":")) + "\n"
                        raw_stream.write(line.encode("utf-8"))
                        count += 1
                table_counts[tbl.name] = count
                table_manifest.append({"name": tbl.name, "rows": count})

            manifest = {
                "format": EXPORT_FORMAT,
                "format_version": FORMAT_VERSION,
                "banyan_version": __version__,
                "alembic_revision": revision,
                "source_dialect": db.dialect,
                "exported_at": utcnow().isoformat(),
                "tables": table_manifest,
            }
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")

        with staged.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(staged, target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise

    return ExportResult(path=target, revision=revision, dialect=db.dialect, table_counts=table_counts)


def _validate_archive(archive: zipfile.ZipFile) -> tuple[dict[str, Any], dict[str, int]]:
    known_tables = set(Base.metadata.tables)
    raw_names = archive.namelist()
    names = set(raw_names)
    if len(raw_names) != len(names):
        raise TransferError("archive contains duplicate entries")
    if MANIFEST_NAME not in names:
        raise TransferError(f"archive is missing {MANIFEST_NAME}")
    for entry in names:
        if entry == MANIFEST_NAME:
            continue
        if not entry.startswith("tables/") or not entry.endswith(".jsonl") or ".." in entry:
            raise TransferError(f"unexpected archive entry: {entry!r}")
        table_name = entry[len("tables/") : -len(".jsonl")]
        if "/" in table_name or table_name not in known_tables:
            raise TransferError(f"unknown table in archive: {entry!r}")

    try:
        manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TransferError(f"corrupt {MANIFEST_NAME}: {error}") from error

    if not isinstance(manifest, dict) or manifest.get("format") != EXPORT_FORMAT:
        raise TransferError("archive is not a Banyan database export")
    if manifest.get("format_version") != FORMAT_VERSION:
        raise TransferError(f"unsupported export format version: {manifest.get('format_version')!r}")
    revision = manifest.get("alembic_revision")
    if not isinstance(revision, str) or not revision:
        raise TransferError("archive manifest is missing alembic_revision")

    raw_tables = manifest.get("tables")
    if not isinstance(raw_tables, list):
        raise TransferError("archive manifest is missing tables list")

    expected_counts: dict[str, int] = {}
    for entry in raw_tables:
        if not isinstance(entry, dict):
            raise TransferError("invalid table entry in manifest")
        name = entry.get("name")
        rows = entry.get("rows")
        if not isinstance(name, str) or name not in known_tables:
            raise TransferError(f"unknown table in manifest: {name!r}")
        if name in expected_counts:
            raise TransferError(f"duplicate table in manifest: {name!r}")
        if not isinstance(rows, int) or isinstance(rows, bool) or rows < 0:
            raise TransferError(f"invalid row count for table {name!r}: {rows!r}")
        if f"tables/{name}.jsonl" not in names:
            raise TransferError(f"archive is missing data file tables/{name}.jsonl")
        expected_counts[name] = rows

    return manifest, expected_counts


def _non_empty_tables(connection: Connection) -> dict[str, int]:
    """Return tables containing user data (ignoring migration 0003's built-in manual channel)."""
    populated: dict[str, int] = {}
    for tbl in Base.metadata.sorted_tables:
        stmt = select(func.count()).select_from(tbl)
        if tbl.name == "channels":
            stmt = stmt.where(tbl.c.id != MANUAL_CHANNEL_ID)
        count = int(connection.execute(stmt).scalar() or 0)
        if count > 0:
            populated[tbl.name] = count
    return populated


def _decode_table_rows(archive: zipfile.ZipFile, tbl: Table) -> list[dict[str, Any]]:
    member = f"tables/{tbl.name}.jsonl"
    if member not in archive.namelist():
        return []
    cols = {col.name: col for col in tbl.columns}
    col_names = set(cols)
    rows: list[dict[str, Any]] = []
    with archive.open(member, "r") as raw_stream:
        for line_no, raw_line in enumerate(raw_stream, start=1):
            text_line = raw_line.decode("utf-8").strip()
            if not text_line:
                continue
            try:
                obj = json.loads(text_line)
            except json.JSONDecodeError as error:
                raise TransferError(f"invalid JSON in {member}:{line_no}: {error}") from error
            if not isinstance(obj, dict):
                raise TransferError(f"expected JSON object in {member}:{line_no}")
            extra = set(obj) - col_names
            if extra:
                raise TransferError(f"unknown columns in {member}:{line_no}: {sorted(extra)}")
            missing = col_names - set(obj)
            if missing:
                raise TransferError(f"missing columns in {member}:{line_no}: {sorted(missing)}")
            decoded = {
                name: _deserialize_value(tbl.name, name, col.type, obj[name]) for name, col in cols.items()
            }
            rows.append(decoded)
    return rows


def _insert_table_rows(connection: Connection, tbl: Table, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    self_fks = _self_fk_columns(tbl)
    deferred_updates: list[tuple[Any, dict[str, Any]]] = []
    if self_fks:
        prepared: list[dict[str, Any]] = []
        for row in rows:
            patch = {col: row[col] for col in self_fks if row[col] is not None}
            if patch:
                deferred_updates.append((row["id"], patch))
                copy = dict(row)
                for col in patch:
                    copy[col] = None
                prepared.append(copy)
            else:
                prepared.append(row)
        to_insert = prepared
    else:
        to_insert = rows

    for offset in range(0, len(to_insert), BATCH_SIZE):
        connection.execute(tbl.insert(), to_insert[offset : offset + BATCH_SIZE])

    for row_id, patch in deferred_updates:
        connection.execute(update(tbl).where(tbl.c.id == row_id).values(**patch))


def import_database(db: Database, input_path: Path, *, force: bool = False) -> ImportResult:
    """Import a portable archive into a migrated target database inside a single transaction.

    Refuses a populated database unless ``force=True``, and refuses schema revision mismatches.
    """
    source = input_path.resolve()
    if not source.is_file():
        raise FileNotFoundError(f"export archive not found: {source}")
    if not zipfile.is_zipfile(source):
        raise TransferError(f"not a valid ZIP export archive: {source}")

    target_rev = current_revision(db)
    if target_rev is None:
        raise SchemaMismatchError("target database is not migrated; run `banyan db upgrade` first")

    with zipfile.ZipFile(source, "r") as archive:
        manifest, expected_counts = _validate_archive(archive)
        archive_rev = str(manifest["alembic_revision"])
        if archive_rev != target_rev:
            raise SchemaMismatchError(
                f"schema revision mismatch: archive is at {archive_rev!r}, "
                f"target database is at {target_rev!r}"
            )

        with db.engine.begin() as connection:
            populated = _non_empty_tables(connection)
            if populated and not force:
                summary = ", ".join(f"{name}={count}" for name, count in sorted(populated.items()))
                raise TargetNotEmptyError(
                    f"target database is not empty ({summary}); re-run with --force to replace all data"
                )

            if force:
                for tbl in reversed(Base.metadata.sorted_tables):
                    for col in _self_fk_columns(tbl):
                        connection.execute(update(tbl).values({col: None}))
                    connection.execute(delete(tbl))

            imported_counts: dict[str, int] = {}
            for tbl in Base.metadata.sorted_tables:
                rows = _decode_table_rows(archive, tbl)
                expected = expected_counts.get(tbl.name, 0)
                if len(rows) != expected:
                    raise TransferError(
                        f"row count mismatch while reading {tbl.name}: "
                        f"manifest says {expected}, file has {len(rows)}"
                    )
                if tbl.name == "channels" and not force:
                    # Migration 0003 pre-seeds the built-in manual channel; replace it cleanly when
                    # the archive carries its own row (the normal case for every Banyan export).
                    if any(row["id"] == MANUAL_CHANNEL_ID for row in rows):
                        connection.execute(delete(tbl).where(tbl.c.id == MANUAL_CHANNEL_ID))
                _insert_table_rows(connection, tbl, rows)

                actual = int(connection.execute(select(func.count()).select_from(tbl)).scalar() or 0)
                if tbl.name == "channels" and not force:
                    has_manual = any(r["id"] == MANUAL_CHANNEL_ID for r in rows)
                    if not has_manual:
                        manual_exists = connection.execute(
                            select(tbl.c.id).where(tbl.c.id == MANUAL_CHANNEL_ID)
                        ).scalar()
                        expected_actual = expected + (1 if manual_exists else 0)
                    else:
                        expected_actual = expected
                else:
                    expected_actual = expected
                if actual != expected_actual:
                    raise TransferError(
                        f"row count verification failed for {tbl.name}: "
                        f"expected {expected_actual}, got {actual}"
                    )
                imported_counts[tbl.name] = len(rows)

            if db.dialect == "sqlite":
                sqlite.rebuild_fts(connection)
                violations = sqlite.foreign_key_violations(connection)
                if violations:
                    raise TransferError(f"foreign key check failed after import: {violations[:5]}")

    return ImportResult(
        path=source,
        revision=archive_rev,
        source_dialect=str(manifest.get("source_dialect", "unknown")),
        target_dialect=db.dialect,
        table_counts=imported_counts,
    )
