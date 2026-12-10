from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "var" / "scanner.sqlite3"
PBKDF2_ITERATIONS = 600_000
DEFAULT_SESSION_HOURS = 8
SCAN_RETENTION_DAYS = 30
SCHEMA_VERSION = "scanner-v4"


def database_path() -> Path:
    return Path(os.environ.get("QUISHING_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_now() -> str:
    return utc_now().isoformat()


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    if not password:
        raise ValueError("Password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    encode = lambda value: base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${encode(salt)}${encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, iterations_text, salt_text, digest_text = encoded.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iterations_text)
        if not 310_000 <= iterations <= PBKDF2_ITERATIONS:
            return False
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        salt = decode(salt_text)
        expected = decode(digest_text)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = FULL")
        yield connection
        connection.commit()
    finally:
        connection.close()


def _check_schema(db: sqlite3.Connection) -> None:
    objects = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'")}
    if not objects:
        return
    version = None
    if "schema_meta" in objects:
        try:
            version = db.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        except sqlite3.DatabaseError:
            pass
    if not version or version[0] != SCHEMA_VERSION:
        raise ValueError("Unsupported scanner database version; set QUISHING_DB_PATH to a new database")


def _create_schema(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

        CREATE TABLE IF NOT EXISTS roles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL,
            description TEXT
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role_id INTEGER NOT NULL REFERENCES roles(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
            display_name TEXT,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_login_at TEXT
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON UPDATE RESTRICT ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            revoked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_token_hash ON sessions(token_hash);
        CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);

        CREATE TABLE IF NOT EXISTS scan_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            mode TEXT NOT NULL,
            model_id TEXT,
            risk_score REAL CHECK (risk_score BETWEEN 0 AND 1),
            threshold REAL CHECK (threshold BETWEEN 0 AND 1),
            qr_count INTEGER NOT NULL CHECK (qr_count >= 0),
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_scan_events_user ON scan_events(user_id, id);
        CREATE INDEX IF NOT EXISTS idx_scan_events_created ON scan_events(created_at);

        CREATE TABLE IF NOT EXISTS audit_event_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_user_id INTEGER REFERENCES users(id) ON UPDATE RESTRICT ON DELETE SET NULL,
            event_type_id INTEGER NOT NULL REFERENCES audit_event_types(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
            target_ref TEXT,
            detail_json TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_logs_actor ON audit_logs(actor_user_id);
        CREATE INDEX IF NOT EXISTS idx_audit_logs_event_type ON audit_logs(event_type_id);
        CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at);
        """
    )
    db.executemany(
        "INSERT OR IGNORE INTO roles (code, name, description) VALUES (?, ?, ?)",
        [
            ("admin", "Administrator", "Manage users, audit logs and all scan history"),
            ("analyst", "Analyst", "Run QR analysis and view own scan history"),
        ],
    )
    db.executemany(
        "INSERT OR IGNORE INTO audit_event_types (code, name) VALUES (?, ?)",
        [(code, code.replace("_", " ").title()) for code in ("login", "logout", "predict", "create_user", "update_user")],
    )
    db.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SCHEMA_VERSION,),
    )


def _role_id(db: sqlite3.Connection, code: str) -> int:
    row = db.execute("SELECT id FROM roles WHERE code = ?", (code,)).fetchone()
    if not row:
        raise ValueError(f"Unknown role: {code}")
    return int(row[0])


def _event_type_id(db: sqlite3.Connection, code: str) -> int:
    row = db.execute("SELECT id FROM audit_event_types WHERE code = ?", (code,)).fetchone()
    if not row:
        db.execute("INSERT INTO audit_event_types (code, name) VALUES (?, ?)", (code, code.replace("_", " ").title()))
        row = db.execute("SELECT id FROM audit_event_types WHERE code = ?", (code,)).fetchone()
    assert row is not None
    return int(row[0])


def _audit_target_ref(target_type: str | None, target_id: str | None) -> str | None:
    if not target_type or not target_id or not str(target_id).isdigit():
        return None
    if target_type not in {"user", "scan"}:
        return None
    return f"{target_type}:{int(target_id)}"


def init_database() -> Path:
    path = database_path()
    with connect() as db:
        _check_schema(db)
        # Let authentication reads proceed while scan events are committed.
        if db.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
            raise RuntimeError("SQLite WAL requires a database on a local writable filesystem")
        _create_schema(db)
    return path


def bootstrap_admin(username: str, password: str) -> dict[str, Any]:
    init_database()
    return _create_user(username, password, "admin", None, bootstrap=True)


def _public_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item.pop("password_hash", None)
    item.pop("role_id", None)
    item.pop("session_expires_at", None)
    item["is_active"] = bool(item.get("is_active"))
    item["must_change_password"] = bool(item.get("must_change_password"))
    return item


def _user_query() -> str:
    return "SELECT u.*, r.code AS role, r.name AS role_name FROM users u JOIN roles r ON r.id = u.role_id"


def _session_user_query() -> str:
    return (
        "SELECT u.*, r.code AS role, r.name AS role_name, "
        "s.expires_at AS session_expires_at "
        "FROM users u JOIN roles r ON r.id = u.role_id "
        "JOIN sessions s ON s.user_id = u.id"
    )


def authenticate_user(username: str, password: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute(f"{_user_query()} WHERE u.username = ?", (username.strip(),)).fetchone()
        if not row or not row["is_active"] or row["must_change_password"] or not verify_password(password, row["password_hash"]):
            return None
        now = iso_now()
        db.execute("UPDATE users SET last_login_at = ?, updated_at = ? WHERE id = ?", (now, now, row["id"]))
        return _public_user(row)


def create_session(user_id: int, session_hours: int | None = None) -> tuple[str, str]:
    hours = DEFAULT_SESSION_HOURS if session_hours is None else session_hours
    if not 1 <= hours <= 24:
        raise ValueError("Session lifetime must be between 1 and 24 hours")
    token = secrets.token_urlsafe(32)
    created = utc_now()
    expires = created + timedelta(hours=hours)
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (created.isoformat(),))
        db.execute("INSERT INTO sessions (user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?)", (user_id, _hash_token(token), created.isoformat(), expires.isoformat()))
    return token, expires.isoformat()


def user_from_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    with connect() as db:
        row = db.execute(
            f"{_session_user_query()} WHERE s.token_hash = ? AND s.revoked_at IS NULL",
            (_hash_token(token),),
        ).fetchone()
        if not row or not row["is_active"] or row["must_change_password"] or _parse_iso(row["session_expires_at"]) <= utc_now():
            return None
        return _public_user(row)


def revoke_session(token: str) -> None:
    with connect() as db:
        db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ?", (iso_now(), _hash_token(token)))


def record_scan(user_id: int, result: dict[str, Any]) -> int:
    with connect() as db:
        db.execute("DELETE FROM scan_events WHERE created_at < ?",
                   ((utc_now() - timedelta(days=SCAN_RETENTION_DAYS)).isoformat(),))
        cursor = db.execute(
            """INSERT INTO scan_events
            (user_id, status, mode, model_id, risk_score, threshold, qr_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id, result["status"], result["mode"], result["model_id"], result["risk_score"],
                result["threshold"], result["qr_count"], iso_now(),
            ),
        )
        return int(cursor.lastrowid)


def list_history(user_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    minimum = (utc_now() - timedelta(days=SCAN_RETENTION_DAYS)).isoformat()
    where = "AND user_id = ?" if user_id is not None else ""
    params = (minimum, user_id) if user_id is not None else (minimum,)
    with connect() as db:
        rows = db.execute(
            f"SELECT * FROM scan_events WHERE created_at >= ? {where} ORDER BY id DESC LIMIT ?",
            (*params, safe_limit),
        ).fetchall()
    return [dict(row) for row in rows]


def list_users(limit: int = 100) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    with connect() as db:
        rows = db.execute(f"{_user_query()} ORDER BY u.id LIMIT ?", (safe_limit,)).fetchall()
    return [_public_user(row) for row in rows]


def create_user(username: str, password: str, role: str = "analyst", display_name: str | None = None) -> dict[str, Any]:
    return _create_user(username, password, role, display_name)


def _create_user(username: str, password: str, role: str, display_name: str | None,
                 *, bootstrap: bool = False) -> dict[str, Any]:
    normalized = username.strip()
    if not normalized or len(normalized) > 80:
        raise ValueError("username must be between 1 and 80 characters")
    if role not in {"admin", "analyst"}:
        raise ValueError("role must be admin or analyst")
    digest = _validated_password_hash(password)
    now = iso_now()
    with connect() as db:
        if bootstrap:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise ValueError("Bootstrap is only available for a database without users")
        try:
            cursor = db.execute(
                "INSERT INTO users (username, password_hash, role_id, display_name, is_active, must_change_password, created_at, updated_at) VALUES (?, ?, ?, ?, 1, 0, ?, ?)",
                (normalized, digest, _role_id(db, role), display_name, now, now),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("username already exists") from exc
        row = db.execute(f"{_user_query()} WHERE u.id = ?", (cursor.lastrowid,)).fetchone()
    assert row is not None
    return _public_user(row)


def _validated_password_hash(password: str) -> str:
    if not 12 <= len(password) <= 200:
        raise ValueError("Password must be between 12 and 200 characters")
    return hash_password(password)


def update_user(user_id: int, *, is_active: bool | None = None, role: str | None = None, password: str | None = None) -> dict[str, Any] | None:
    updates: list[str] = []
    params: list[Any] = []
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(f"{_user_query()} WHERE u.id = ?", (user_id,)).fetchone()
        if existing is None:
            return None
        if existing["role"] == "admin" and existing["is_active"] and (is_active is False or role == "analyst"):
            admin_count = db.execute(f"SELECT count(*) FROM ({_user_query()}) WHERE role = 'admin' AND is_active = 1").fetchone()
            if admin_count[0] <= 1:
                raise ValueError("Cannot disable or demote the only active administrator")
        if is_active is not None:
            updates.append("is_active = ?")
            params.append(int(is_active))
        if role is not None:
            updates.append("role_id = ?")
            params.append(_role_id(db, role))
        if password is not None:
            updates.extend(["password_hash = ?", "must_change_password = 0"])
            params.append(_validated_password_hash(password))
        if updates:
            updates.append("updated_at = ?")
            params.append(iso_now())
            params.append(user_id)
            db.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
            db.execute("UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (iso_now(), user_id))
        row = db.execute(f"{_user_query()} WHERE u.id = ?", (user_id,)).fetchone()
    return _public_user(row) if row else None


def write_audit_log(actor_user_id: int | None, event_type: str, target_type: str | None = None, target_id: str | None = None, detail_json: str | None = None) -> None:
    target_ref = _audit_target_ref(target_type, target_id)
    with connect() as db:
        db.execute(
            "INSERT INTO audit_logs (actor_user_id, event_type_id, target_ref, detail_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (actor_user_id, _event_type_id(db, event_type), target_ref, detail_json, iso_now()),
        )


def list_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    with connect() as db:
        rows = db.execute(
            "SELECT a.id, a.actor_user_id, et.code AS event_type, a.target_ref, a.detail_json, a.created_at FROM audit_logs a JOIN audit_event_types et ON et.id = a.event_type_id ORDER BY a.id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [dict(row) for row in rows]
