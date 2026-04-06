# sqlite_database

Local SQLite persistence for the VS Code AI assistant.

## What this stores

- **settings**: generic key/value JSON for extension/app settings
- **provider_configs**: provider configuration **metadata only** (no secrets)
- **chat_sessions** / **chat_messages**: chat history
- **safety_confirmations**: cached user approvals/rejections for sensitive operations
- **telemetry_preferences**: telemetry opt-in (singleton row)

> Important: API keys/tokens must **not** be stored here. Use VS Code SecretStorage.

## Canonical DB file

By default this container uses:

- `myapp.db` (in this directory)

Connection hints are written to `db_connection.txt` by `init_db.py`.

## Scripts

### Initialize / migrate schema

```bash
python3 init_db.py
```

### Validate schema

```bash
python3 validate_schema.py --migrate
```

### CRUD smoke test

```bash
python3 crud_smoke_test.py
python3 crud_smoke_test.py --json
```

### Interactive shell

```bash
python3 db_shell.py
```

## Schema versioning

Schema version is tracked in `PRAGMA user_version`.

- Latest schema version: `1`
- Migrations are applied by `sqlite_layer.migrate_to_latest()`
