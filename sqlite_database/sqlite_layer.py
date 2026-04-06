#!/usr/bin/env python3
"""
Reusable SQLite layer for the VS Code AI assistant project.

This module provides:
- A single canonical connection flow (with foreign keys enabled).
- Schema versioning via PRAGMA user_version.
- Idempotent migrations to the latest schema.
- Lightweight validation helpers used by CLI utilities.

Contracts:
- Inputs: path to SQLite DB file (string), optional flags (read_only).
- Outputs: sqlite3.Connection or structured results.
- Errors: raises sqlite3.Error or ValueError with contextual messages.
- Side effects: may create/alter tables/indexes in the DB file when applying migrations.

Debuggability:
- The migration flow is deterministic (ordered by version).
- Every migration is applied within a transaction.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from dataclasses import dataclass
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple


LATEST_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Migration:
    """A single schema migration step."""
    version: int
    name: str
    statements: Tuple[str, ...]


def _sqlite_uri(db_path: str, read_only: bool) -> str:
    """Build a SQLite URI for read/write or read-only connections."""
    # Ensure correct URI escaping: sqlite3 module expects file:... for URI mode.
    mode = "ro" if read_only else "rwc"
    # Use absolute path for better debuggability.
    abs_path = os.path.abspath(db_path)
    return f"file:{abs_path}?mode={mode}"


# ---- Connection / PRAGMA helpers ------------------------------------------------


# PUBLIC_INTERFACE
def connect(db_path: str, *, read_only: bool = False, timeout_s: float = 10.0) -> sqlite3.Connection:
    """
    PUBLIC_INTERFACE
    Connect to the SQLite database using the canonical configuration.

    Args:
        db_path: Path to the sqlite db file (e.g. "myapp.db").
        read_only: If True, open in read-only mode (fails if db missing).
        timeout_s: Busy timeout in seconds.

    Returns:
        sqlite3.Connection with:
          - row_factory = sqlite3.Row
          - foreign keys enabled
          - WAL mode enabled (best-effort)
          - busy_timeout set

    Raises:
        ValueError: if db_path is empty.
        sqlite3.Error: on connection/pragma errors.
    """
    if not db_path or not db_path.strip():
        raise ValueError("db_path must be a non-empty string")

    # Use URI mode to support read-only and robust absolute paths.
    uri = _sqlite_uri(db_path, read_only=read_only)
    conn = sqlite3.connect(uri, uri=True, timeout=timeout_s)
    conn.row_factory = sqlite3.Row

    # Canonical PRAGMAs for app correctness & stability.
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")  # 5s, defensive for concurrent access
    # WAL improves concurrent read/write behavior in desktop apps; best-effort.
    with contextlib.suppress(sqlite3.Error):
        conn.execute("PRAGMA journal_mode = WAL;")
    with contextlib.suppress(sqlite3.Error):
        conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


# PUBLIC_INTERFACE
def get_user_version(conn: sqlite3.Connection) -> int:
    """
    PUBLIC_INTERFACE
    Read current schema version from PRAGMA user_version.
    """
    row = conn.execute("PRAGMA user_version;").fetchone()
    return int(row[0]) if row else 0


def _set_user_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(f"PRAGMA user_version = {int(version)};")


def _utc_ms() -> int:
    return int(time.time() * 1000)


# ---- Migrations ----------------------------------------------------------------


def _migration_v1() -> Migration:
    """
    Schema v1: settings, provider configs (metadata only), chat sessions/messages,
    safety confirmations, and telemetry opt-in.

    Notes / invariants:
    - provider_configs stores NON-SECRET metadata only. Secrets must be stored in VS Code SecretStorage.
    - settings uses (key TEXT PRIMARY KEY) with JSON value for extensibility.
    - chat_sessions and chat_messages are linked; deleting a session cascades to messages.
    - safety_confirmations stores user decisions for potentially dangerous operations.
    - telemetry_preferences is a singleton table with one row (id=1).
    """
    return Migration(
        version=1,
        name="initial_app_schema",
        statements=(
            # Settings KV
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at_ms INTEGER NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_settings_updated_at ON settings(updated_at_ms);",
            # Provider configs (non-secret metadata)
            """
            CREATE TABLE IF NOT EXISTS provider_configs (
                id TEXT PRIMARY KEY,
                provider_type TEXT NOT NULL, -- e.g. 'openai_compat', 'anthropic_compat', 'local'
                display_name TEXT NOT NULL,
                base_url TEXT, -- for openai-compatible endpoints; optional
                model_default TEXT, -- optional default model name
                extra_json TEXT NOT NULL DEFAULT '{}', -- non-secret additional metadata/config
                is_enabled INTEGER NOT NULL DEFAULT 1, -- boolean 0/1
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_provider_configs_type ON provider_configs(provider_type);",
            "CREATE INDEX IF NOT EXISTS idx_provider_configs_enabled ON provider_configs(is_enabled);",
            # Chat sessions
            """
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id TEXT PRIMARY KEY,
                title TEXT,
                provider_config_id TEXT, -- optional; may be null for ad-hoc sessions
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL,
                FOREIGN KEY(provider_config_id) REFERENCES provider_configs(id) ON DELETE SET NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions(updated_at_ms);",
            "CREATE INDEX IF NOT EXISTS idx_chat_sessions_provider ON chat_sessions(provider_config_id);",
            # Chat messages
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL, -- 'system' | 'user' | 'assistant' | 'tool'
                content TEXT NOT NULL,
                content_json TEXT, -- optional structured representation (tool calls, etc.)
                created_at_ms INTEGER NOT NULL,
                FOREIGN KEY(session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created ON chat_messages(session_id, created_at_ms);",
            # Safety confirmations
            """
            CREATE TABLE IF NOT EXISTS safety_confirmations (
                id TEXT PRIMARY KEY,
                operation TEXT NOT NULL, -- e.g. 'write_file', 'run_command', 'delete_file'
                scope TEXT, -- optional: file path / command / tool name / resource
                request_json TEXT NOT NULL, -- serialized details shown to the user
                decision TEXT NOT NULL, -- 'approved' | 'rejected' | 'expired'
                decided_at_ms INTEGER NOT NULL,
                expires_at_ms INTEGER, -- optional TTL for cached approvals
                created_at_ms INTEGER NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_safety_confirmations_operation ON safety_confirmations(operation);",
            "CREATE INDEX IF NOT EXISTS idx_safety_confirmations_decided ON safety_confirmations(decided_at_ms);",
            # Telemetry opt-in (singleton)
            """
            CREATE TABLE IF NOT EXISTS telemetry_preferences (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                is_opted_in INTEGER NOT NULL DEFAULT 0, -- boolean 0/1
                updated_at_ms INTEGER NOT NULL
            );
            """,
            # Ensure the singleton row exists.
            """
            INSERT INTO telemetry_preferences (id, is_opted_in, updated_at_ms)
            VALUES (1, 0, 0)
            ON CONFLICT(id) DO NOTHING;
            """,
        ),
    )


def _all_migrations() -> List[Migration]:
    return [
        _migration_v1(),
    ]


# PUBLIC_INTERFACE
def migrate_to_latest(conn: sqlite3.Connection) -> int:
    """
    PUBLIC_INTERFACE
    Apply migrations from current PRAGMA user_version to LATEST_SCHEMA_VERSION.

    Args:
        conn: Active sqlite3.Connection.

    Returns:
        The final schema version (LATEST_SCHEMA_VERSION).

    Raises:
        sqlite3.Error: if any migration statement fails (transaction is rolled back).
    """
    current = get_user_version(conn)
    if current > LATEST_SCHEMA_VERSION:
        raise ValueError(
            f"Database schema version {current} is newer than supported {LATEST_SCHEMA_VERSION}."
        )

    migrations = [m for m in _all_migrations() if m.version > current]
    if not migrations:
        return current

    # Apply each migration in version order, each within its own transaction for clarity.
    migrations.sort(key=lambda m: m.version)
    for m in migrations:
        with conn:
            for stmt in m.statements:
                conn.execute(stmt)
            _set_user_version(conn, m.version)

    return get_user_version(conn)


# ---- Validation helpers ---------------------------------------------------------


# PUBLIC_INTERFACE
def expected_tables() -> List[str]:
    """
    PUBLIC_INTERFACE
    Return the list of expected tables for the latest schema.
    """
    return [
        "settings",
        "provider_configs",
        "chat_sessions",
        "chat_messages",
        "safety_confirmations",
        "telemetry_preferences",
    ]


# PUBLIC_INTERFACE
def validate_schema(conn: sqlite3.Connection) -> Dict[str, object]:
    """
    PUBLIC_INTERFACE
    Validate the DB schema matches the expected latest schema.

    Returns a dict with:
      - ok: bool
      - user_version: int
      - missing_tables: list[str]
      - extra_tables: list[str]   (excluding sqlite_ internal tables)
    """
    user_version = get_user_version(conn)
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
    ).fetchall()
    existing = [r["name"] for r in rows]

    expected = set(expected_tables())
    existing_set = set(existing)

    missing = sorted(expected - existing_set)
    extra = sorted(existing_set - expected)

    return {
        "ok": user_version == LATEST_SCHEMA_VERSION and len(missing) == 0,
        "user_version": user_version,
        "missing_tables": missing,
        "extra_tables": extra,
    }


# ---- Minimal CRUD helpers (used by scripts) -------------------------------------


def _upsert_setting(conn: sqlite3.Connection, key: str, value_json: str) -> None:
    now = _utc_ms()
    conn.execute(
        """
        INSERT INTO settings(key, value_json, updated_at_ms)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
          value_json = excluded.value_json,
          updated_at_ms = excluded.updated_at_ms;
        """,
        (key, value_json, now),
    )


def _get_setting(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value_json FROM settings WHERE key = ?;", (key,)).fetchone()
    return row["value_json"] if row else None


def _insert_provider_config(
    conn: sqlite3.Connection,
    *,
    id: str,
    provider_type: str,
    display_name: str,
    base_url: Optional[str],
    model_default: Optional[str],
    extra_json: str,
    is_enabled: bool,
) -> None:
    now = _utc_ms()
    conn.execute(
        """
        INSERT INTO provider_configs(
            id, provider_type, display_name, base_url, model_default, extra_json,
            is_enabled, created_at_ms, updated_at_ms
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            provider_type = excluded.provider_type,
            display_name = excluded.display_name,
            base_url = excluded.base_url,
            model_default = excluded.model_default,
            extra_json = excluded.extra_json,
            is_enabled = excluded.is_enabled,
            updated_at_ms = excluded.updated_at_ms;
        """,
        (
            id,
            provider_type,
            display_name,
            base_url,
            model_default,
            extra_json,
            1 if is_enabled else 0,
            now,
            now,
        ),
    )


def _insert_chat_session(
    conn: sqlite3.Connection,
    *,
    id: str,
    title: Optional[str],
    provider_config_id: Optional[str],
) -> None:
    now = _utc_ms()
    conn.execute(
        """
        INSERT INTO chat_sessions(id, title, provider_config_id, created_at_ms, updated_at_ms)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            provider_config_id = excluded.provider_config_id,
            updated_at_ms = excluded.updated_at_ms;
        """,
        (id, title, provider_config_id, now, now),
    )


def _insert_chat_message(
    conn: sqlite3.Connection,
    *,
    id: str,
    session_id: str,
    role: str,
    content: str,
    content_json: Optional[str],
) -> None:
    now = _utc_ms()
    conn.execute(
        """
        INSERT INTO chat_messages(id, session_id, role, content, content_json, created_at_ms)
        VALUES (?, ?, ?, ?, ?, ?);
        """,
        (id, session_id, role, content, content_json, now),
    )
    # Touch session updated_at
    conn.execute("UPDATE chat_sessions SET updated_at_ms = ? WHERE id = ?;", (now, session_id))


def _set_telemetry_opt_in(conn: sqlite3.Connection, is_opted_in: bool) -> None:
    now = _utc_ms()
    conn.execute(
        """
        INSERT INTO telemetry_preferences(id, is_opted_in, updated_at_ms)
        VALUES (1, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          is_opted_in = excluded.is_opted_in,
          updated_at_ms = excluded.updated_at_ms;
        """,
        (1 if is_opted_in else 0, now),
    )
