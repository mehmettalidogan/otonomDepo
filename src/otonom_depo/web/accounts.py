"""Kullanıcı, oturum, depo ve ekip. Parola düz metin olarak saklanmaz.

Kayıt SQLite işlemindedir. Aynı depo satırı sürümle kilitlenir; iki yazma
birbirinin üstüne binmez.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any

_USERNAME = re.compile(r"^[A-Za-z0-9_]{3,32}$")
_ITERATIONS = 200_000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    salt TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS warehouses (
    warehouse_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    document TEXT,
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    warehouse_id TEXT NOT NULL,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    PRIMARY KEY (warehouse_id, username)
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    warehouse_id TEXT
);
"""


class AccountError(ValueError):
    """Kayıt, giriş veya yetki kuralı bozulduğunda."""


class AccountBook:
    """Hesapları, oturumları ve depo belgelerini SQLite'ta tutar."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._db = path.with_suffix(".db") if path.suffix == ".json" else path
        self._db.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as db:
            db.executescript(_SCHEMA)
        self._migrate_json()

    @property
    def path(self) -> Path:
        return self._path

    def register(self, username: str, password: str, display_name: str) -> str:
        key = _username(username)
        shown = _display_name(display_name or username)
        secret = _password(password)
        warehouse_id = f"WH-{key.upper()}"
        salt = secrets.token_bytes(16)
        with self._session(write=True) as db:
            existing = db.execute("SELECT 1 FROM users WHERE username = ?", (key,)).fetchone()
            if existing is not None:
                raise AccountError("bu kullanıcı adı alınmış")
            db.execute(
                "INSERT INTO users (username, display_name, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (key, shown, salt.hex(), _hash(secret, salt), datetime.now(timezone.utc).isoformat()),
            )
            db.execute(
                "INSERT INTO warehouses (warehouse_id, name, document, version) VALUES (?, ?, NULL, 0)",
                (warehouse_id, shown),
            )
            db.execute(
                "INSERT INTO members (warehouse_id, username, role) VALUES (?, ?, 'owner')",
                (warehouse_id, key),
            )
        return key

    def authenticate(self, username: str, password: str) -> str:
        key = _username(username)
        secret = _password(password)
        with self._session(write=True) as db:
            row = db.execute(
                "SELECT salt, password_hash FROM users WHERE username = ?",
                (key,),
            ).fetchone()
            if row is None or not _matches(secret, row["salt"], row["password_hash"]):
                raise AccountError("kullanıcı adı veya parola hatalı")
            owned = db.execute(
                "SELECT warehouse_id FROM members WHERE username = ? AND role = 'owner' ORDER BY warehouse_id LIMIT 1",
                (key,),
            ).fetchone()
            token = secrets.token_urlsafe(32)
            warehouse_id = owned["warehouse_id"] if owned is not None else None
            db.execute(
                "INSERT INTO sessions (token, username, warehouse_id) VALUES (?, ?, ?)",
                (token, key, warehouse_id),
            )
        return token

    def logout(self, token: str) -> None:
        with self._session(write=True) as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def username_for(self, token: str | None) -> str | None:
        if not token:
            return None
        with self._session() as db:
            row = db.execute("SELECT username FROM sessions WHERE token = ?", (token,)).fetchone()
        return None if row is None else str(row["username"])

    def warehouse_for(self, token: str | None) -> str | None:
        if not token:
            return None
        with self._session() as db:
            row = db.execute("SELECT warehouse_id FROM sessions WHERE token = ?", (token,)).fetchone()
        if row is None or row["warehouse_id"] is None:
            return None
        return str(row["warehouse_id"])

    def role_for(self, token: str | None) -> str | None:
        if not token:
            return None
        with self._session() as db:
            row = db.execute(
                """
                SELECT members.role
                FROM sessions
                JOIN members ON members.username = sessions.username
                    AND members.warehouse_id = sessions.warehouse_id
                WHERE sessions.token = ?
                """,
                (token,),
            ).fetchone()
        return None if row is None else str(row["role"])

    def display_name(self, username: str) -> str:
        with self._session() as db:
            row = db.execute("SELECT display_name FROM users WHERE username = ?", (username,)).fetchone()
        if row is None:
            raise AccountError("kullanıcı yok")
        return str(row["display_name"])

    def warehouse_name(self, warehouse_id: str) -> str:
        with self._session() as db:
            row = db.execute("SELECT name FROM warehouses WHERE warehouse_id = ?", (warehouse_id,)).fetchone()
        if row is None:
            raise AccountError("depo yok")
        return str(row["name"])

    def memberships(self, username: str) -> list[dict[str, str]]:
        with self._session() as db:
            rows = db.execute(
                """
                SELECT members.warehouse_id, members.role, warehouses.name
                FROM members
                JOIN warehouses ON warehouses.warehouse_id = members.warehouse_id
                WHERE members.username = ?
                ORDER BY warehouses.name
                """,
                (username,),
            ).fetchall()
        return [
            {"warehouse_id": str(row["warehouse_id"]), "name": str(row["name"]), "role": str(row["role"])}
            for row in rows
        ]

    def members_of(self, warehouse_id: str) -> list[dict[str, str]]:
        with self._session() as db:
            rows = db.execute(
                """
                SELECT members.username, members.role, users.display_name
                FROM members
                JOIN users ON users.username = members.username
                WHERE members.warehouse_id = ?
                ORDER BY members.role, members.username
                """,
                (warehouse_id,),
            ).fetchall()
        return [
            {"username": str(row["username"]), "display_name": str(row["display_name"]), "role": str(row["role"])}
            for row in rows
        ]

    def use_warehouse(self, token: str, warehouse_id: str) -> str:
        username = self.username_for(token)
        if username is None:
            raise AccountError("giriş gerekli")
        with self._session(write=True) as db:
            member = db.execute(
                "SELECT role FROM members WHERE warehouse_id = ? AND username = ?",
                (warehouse_id, username),
            ).fetchone()
            if member is None:
                raise AccountError("bu depoda kaydın yok")
            db.execute("UPDATE sessions SET warehouse_id = ? WHERE token = ?", (warehouse_id, token))
        return str(member["role"])

    def add_member(self, token: str, username: str, role: str) -> list[dict[str, str]]:
        actor = self.username_for(token)
        warehouse_id = self.warehouse_for(token)
        if actor is None or warehouse_id is None:
            raise AccountError("giriş gerekli")
        if self.role_for(token) != "owner":
            raise AccountError("ekip yalnızca depo sahibi değiştirir")
        member = _username(username)
        chosen = role.strip().lower()
        if chosen not in ("supervisor", "picker", "packer"):
            raise AccountError("rol amir, toplayıcı veya paketleyici olmalı")
        with self._session(write=True) as db:
            if db.execute("SELECT 1 FROM users WHERE username = ?", (member,)).fetchone() is None:
                raise AccountError("böyle bir kullanıcı yok")
            if member == actor:
                raise AccountError("sahip kendi rolünü değiştirmez")
            db.execute(
                """
                INSERT INTO members (warehouse_id, username, role) VALUES (?, ?, ?)
                ON CONFLICT(warehouse_id, username) DO UPDATE SET role = excluded.role
                """,
                (warehouse_id, member, chosen),
            )
        return self.members_of(warehouse_id)

    def depot(self, warehouse_id: str) -> "WarehouseDepot":
        return WarehouseDepot(self, warehouse_id)

    def read_warehouse(self, warehouse_id: str) -> tuple[dict[str, Any] | None, int]:
        with self._session() as db:
            row = db.execute(
                "SELECT document, version FROM warehouses WHERE warehouse_id = ?",
                (warehouse_id,),
            ).fetchone()
        if row is None:
            raise AccountError("depo yok")
        if row["document"] is None:
            return None, int(row["version"])
        parsed = json.loads(row["document"])
        if not isinstance(parsed, dict):
            raise AccountError("depo belgesi bozuk")
        return parsed, int(row["version"])

    def write_warehouse(self, warehouse_id: str, document: dict[str, Any], expected_version: int) -> int:
        payload = json.dumps(document, ensure_ascii=False)
        with self._session(write=True) as db:
            row = db.execute(
                "SELECT version FROM warehouses WHERE warehouse_id = ?",
                (warehouse_id,),
            ).fetchone()
            if row is None:
                raise AccountError("depo yok")
            if int(row["version"]) != expected_version:
                raise AccountError("depo başka bir işlem tarafından güncellendi")
            version = expected_version + 1
            db.execute(
                "UPDATE warehouses SET document = ?, version = ? WHERE warehouse_id = ?",
                (payload, version, warehouse_id),
            )
        return version

    @contextmanager
    def _session(self, *, write: bool = False):
        connection = sqlite3.connect(self._db, timeout=5, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.isolation_level = None
        connection.execute("PRAGMA journal_mode=WAL")
        try:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            if write:
                connection.execute("COMMIT")
        except Exception:
            if write:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _migrate_json(self) -> None:
        if self._path.suffix != ".json" or not self._path.exists():
            self._migrate_depot_files()
            return
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        users = raw.get("users", {})
        sessions = raw.get("sessions", {})
        if not isinstance(users, dict) or not isinstance(sessions, dict):
            return
        with self._session(write=True) as db:
            for key, record in users.items():
                if db.execute("SELECT 1 FROM users WHERE username = ?", (key,)).fetchone() is not None:
                    continue
                db.execute(
                    "INSERT INTO users (username, display_name, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        key,
                        record["display_name"],
                        record["salt"],
                        record["password_hash"],
                        record.get("created_at") or datetime.now(timezone.utc).isoformat(),
                    ),
                )
                warehouse_id = f"WH-{str(key).upper()}"
                db.execute(
                    "INSERT OR IGNORE INTO warehouses (warehouse_id, name, document, version) VALUES (?, ?, NULL, 0)",
                    (warehouse_id, record["display_name"]),
                )
                db.execute(
                    "INSERT OR IGNORE INTO members (warehouse_id, username, role) VALUES (?, ?, 'owner')",
                    (warehouse_id, key),
                )
            for token, username in sessions.items():
                if db.execute("SELECT 1 FROM sessions WHERE token = ?", (token,)).fetchone() is not None:
                    continue
                warehouse_id = f"WH-{str(username).upper()}"
                db.execute(
                    "INSERT INTO sessions (token, username, warehouse_id) VALUES (?, ?, ?)",
                    (token, username, warehouse_id),
                )
        self._migrate_depot_files()

    def _migrate_depot_files(self) -> None:
        folder = self._path.parent / "depots"
        if not folder.exists():
            return
        with self._session(write=True) as db:
            for file in folder.glob("*.json"):
                warehouse_id = f"WH-{file.stem.upper()}"
                row = db.execute(
                    "SELECT document FROM warehouses WHERE warehouse_id = ?",
                    (warehouse_id,),
                ).fetchone()
                if row is None or row["document"] is not None:
                    continue
                db.execute(
                    "UPDATE warehouses SET document = ?, version = 1 WHERE warehouse_id = ?",
                    (file.read_text(encoding="utf-8"), warehouse_id),
                )


class WarehouseDepot:
    """Bir depo belgesinin sürümünü tutan ince kapı."""

    def __init__(self, book: AccountBook, warehouse_id: str) -> None:
        self._book = book
        self._id = warehouse_id
        self.version = 0

    def exists(self) -> bool:
        document, version = self._book.read_warehouse(self._id)
        self.version = version
        return document is not None

    def read(self) -> dict[str, Any]:
        document, version = self._book.read_warehouse(self._id)
        self.version = version
        if document is None:
            raise ValueError("depo belgesi yok")
        return document

    def write(self, document: dict[str, Any]) -> None:
        self.version = self._book.write_warehouse(self._id, document, self.version)


def _username(value: object) -> str:
    if not isinstance(value, str) or not _USERNAME.fullmatch(value.strip()):
        raise AccountError("kullanıcı adı 3-32 karakter, harf, rakam veya alt çizgi olmalı")
    return value.strip().casefold()


def _display_name(value: object) -> str:
    if not isinstance(value, str):
        raise AccountError("görünen ad metin olmalı")
    cleaned = " ".join(value.split())
    if len(cleaned) < 2 or len(cleaned) > 40:
        raise AccountError("görünen ad 2-40 karakter olmalı")
    return cleaned


def _password(value: object) -> str:
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise AccountError("parola 8-128 karakter olmalı")
    return value


def _hash(password: str, salt: bytes) -> str:
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return digest.hex()


def _matches(password: str, salt_hex: str, expected: str) -> bool:
    digest = _hash(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest, expected)
