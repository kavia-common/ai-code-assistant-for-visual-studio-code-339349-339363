#!/usr/bin/env python3
"""Run basic CRUD checks against the SQLite database.

This is intentionally lightweight and non-interactive: it validates that core tables
exist and basic inserts/reads work with foreign keys and indexes.

Usage:
  python3 crud_smoke_test.py
  python3 crud_smoke_test.py --db path.db

Exit codes:
  0 = OK
  2 = Validation failure
  1 = Other error
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import uuid

from sqlite_layer import (
    connect,
    migrate_to_latest,
    validate_schema,
    _get_setting,
    _insert_chat_message,
    _insert_chat_session,
    _insert_provider_config,
    _set_telemetry_opt_in,
    _upsert_setting,
)


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite CRUD smoke test")
    parser.add_argument("--db", default="myapp.db", help="Path to sqlite db file")
    parser.add_argument("--json", action="store_true", help="Output summary as JSON")
    args = parser.parse_args()

    summary = {"ok": False, "steps": []}

    try:
        conn = connect(args.db, read_only=False)
        try:
            migrate_to_latest(conn)
            report = validate_schema(conn)
            if not report["ok"]:
                summary["steps"].append({"step": "validate_schema", "ok": False, "report": report})
                if args.json:
                    print(json.dumps(summary, indent=2, sort_keys=True))
                else:
                    print("Schema invalid:", report)
                return 2
            summary["steps"].append({"step": "validate_schema", "ok": True})

            with conn:
                # settings upsert/get
                _upsert_setting(conn, "telemetry.debug", '{"enabled":true}')
                got = _get_setting(conn, "telemetry.debug")
                summary["steps"].append({"step": "settings_upsert_get", "ok": got == '{"enabled":true}'})

                # provider config insert
                provider_id = _uid("prov")
                _insert_provider_config(
                    conn,
                    id=provider_id,
                    provider_type="openai_compat",
                    display_name="Test Provider",
                    base_url="http://localhost:1234",
                    model_default="gpt-test",
                    extra_json='{"note":"non-secret"}',
                    is_enabled=True,
                )
                row = conn.execute("SELECT id, provider_type FROM provider_configs WHERE id=?;", (provider_id,)).fetchone()
                summary["steps"].append({"step": "provider_insert", "ok": row is not None})

                # chat session + message insert with FK
                session_id = _uid("sess")
                _insert_chat_session(conn, id=session_id, title="Smoke Test Session", provider_config_id=provider_id)
                msg_id = _uid("msg")
                _insert_chat_message(
                    conn,
                    id=msg_id,
                    session_id=session_id,
                    role="user",
                    content="hello",
                    content_json=None,
                )
                count = conn.execute(
                    "SELECT COUNT(*) AS c FROM chat_messages WHERE session_id=?;",
                    (session_id,),
                ).fetchone()["c"]
                summary["steps"].append({"step": "chat_session_message_insert", "ok": int(count) == 1})

                # telemetry opt-in update
                _set_telemetry_opt_in(conn, True)
                telemetry = conn.execute("SELECT is_opted_in FROM telemetry_preferences WHERE id=1;").fetchone()
                summary["steps"].append({"step": "telemetry_opt_in_update", "ok": telemetry is not None and int(telemetry["is_opted_in"]) == 1})

            summary["ok"] = all(step.get("ok") for step in summary["steps"])

        finally:
            conn.close()

    except (sqlite3.Error, ValueError) as e:
        summary["ok"] = False
        summary["error"] = str(e)
        if args.json:
            print(json.dumps(summary, indent=2, sort_keys=True))
        else:
            print(f"Error: {e}")
        return 1

    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        for step in summary["steps"]:
            print(f"{'✓' if step['ok'] else '✗'} {step['step']}")
        print("OK" if summary["ok"] else "FAILED")

    return 0 if summary["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
