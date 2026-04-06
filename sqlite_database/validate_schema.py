#!/usr/bin/env python3
"""Validate SQLite schema for the VS Code AI assistant local database.

Usage:
  python3 validate_schema.py                # validates ./myapp.db
  python3 validate_schema.py --db path.db   # validates a specific db file

Exit codes:
  0 = OK
  2 = Schema invalid / missing tables
  1 = Other error (I/O, sqlite, args)
"""

from __future__ import annotations

import argparse
import json
import sqlite3

from sqlite_layer import connect, migrate_to_latest, validate_schema


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate SQLite schema")
    parser.add_argument("--db", default="myapp.db", help="Path to sqlite db file")
    parser.add_argument(
        "--migrate",
        action="store_true",
        help="Apply migrations to latest before validating",
    )
    args = parser.parse_args()

    try:
        conn = connect(args.db, read_only=False)
        try:
            if args.migrate:
                migrate_to_latest(conn)
            report = validate_schema(conn)
        finally:
            conn.close()

        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["ok"] else 2

    except (sqlite3.Error, ValueError) as e:
        print(f"Error: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
