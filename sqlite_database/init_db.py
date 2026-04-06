#!/usr/bin/env python3
"""Initialize and migrate the SQLite database for the VS Code AI assistant.

This script is the canonical entrypoint for bringing a local DB to the latest schema.

Contract:
- Inputs: uses local DB file "myapp.db" in the current working directory (sqlite_database container).
- Outputs: prints status and writes db_connection.txt and db_visualizer/sqlite.env (non-secret).
- Side effects: creates/updates SQLite schema; creates the DB file if missing.

Usage:
  python3 init_db.py
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from sqlite_layer import LATEST_SCHEMA_VERSION, connect, migrate_to_latest, validate_schema

DB_NAME = "myapp.db"


def _write_connection_info(db_path: str) -> None:
    current_dir = os.getcwd()
    connection_string = f"sqlite:///{current_dir}/{DB_NAME}"

    with open("db_connection.txt", "w", encoding="utf-8") as f:
        f.write("# SQLite connection methods:\n")
        f.write(f"# Python: sqlite3.connect('{DB_NAME}')\n")
        f.write(f"# Connection string: {connection_string}\n")
        f.write(f"# File path: {current_dir}/{DB_NAME}\n")


def _write_visualizer_env(db_path: str) -> None:
    os.makedirs("db_visualizer", exist_ok=True)
    abs_path = os.path.abspath(db_path)
    with open("db_visualizer/sqlite.env", "w", encoding="utf-8") as f:
        f.write(f'export SQLITE_DB="{abs_path}"\n')


def main() -> int:
    print("Starting SQLite setup...")

    db_exists = os.path.exists(DB_NAME)
    if db_exists:
        print(f"SQLite database already exists at {DB_NAME}")
    else:
        print("Creating new SQLite database...")

    try:
        conn = connect(DB_NAME, read_only=False)
        try:
            current_version = conn.execute("PRAGMA user_version;").fetchone()[0]
            print(f"Current schema version: {current_version}")
            final_version = migrate_to_latest(conn)
            print(f"Schema migrated to version: {final_version} (latest={LATEST_SCHEMA_VERSION})")

            report = validate_schema(conn)
            if not report["ok"]:
                print("⚠ Schema validation failed:")
                print(f"  user_version: {report['user_version']}")
                print(f"  missing_tables: {report['missing_tables']}")
                print(f"  extra_tables: {report['extra_tables']}")
                return 2

        finally:
            conn.close()

    except (sqlite3.Error, ValueError) as e:
        print(f"Database error: {e}")
        return 1

    # Keep prior behavior: write connection info + visualizer env.
    try:
        _write_connection_info(DB_NAME)
        print("Connection information saved to db_connection.txt")
    except Exception as e:
        print(f"Warning: Could not save connection info: {e}")

    try:
        _write_visualizer_env(DB_NAME)
        print("Environment variables saved to db_visualizer/sqlite.env")
    except Exception as e:
        print(f"Warning: Could not save environment variables: {e}")

    current_dir = os.getcwd()
    print("\nSQLite setup complete!")
    print(f"Database: {DB_NAME}")
    print(f"Location: {current_dir}/{DB_NAME}")
    print("\nTo use with Node.js viewer, run: source db_visualizer/sqlite.env")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
