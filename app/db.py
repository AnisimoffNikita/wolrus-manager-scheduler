from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterable

from app.schedule import Occurrence


class SignupConflictError(RuntimeError):
    pass


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def init_schema(self) -> None:
        with self.connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    telegram_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT NOT NULL DEFAULT '',
                    last_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'blocked')),
                    app_role TEXT NOT NULL CHECK (app_role IN ('user', 'admin')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signups (
                    service_date TEXT NOT NULL,
                    service_key TEXT NOT NULL,
                    service_role TEXT NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (service_date, service_key, service_role),
                    UNIQUE (service_date, service_key, user_id)
                );

                CREATE TABLE IF NOT EXISTS preachers (
                    service_date TEXT NOT NULL,
                    service_key TEXT NOT NULL,
                    name TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (service_date, service_key)
                );

                CREATE TABLE IF NOT EXISTS occurrence_comments (
                    service_date TEXT NOT NULL,
                    service_key TEXT NOT NULL,
                    text TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (service_date, service_key)
                );

                CREATE TABLE IF NOT EXISTS disabled_occurrences (
                    service_date TEXT NOT NULL,
                    service_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (service_date, service_key)
                );

                CREATE TABLE IF NOT EXISTS subscriptions (
                    user_id INTEGER PRIMARY KEY REFERENCES users(telegram_id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS group_subscriptions (
                    chat_id INTEGER PRIMARY KEY,
                    chat_type TEXT NOT NULL,
                    title TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approval_messages (
                    pending_user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                    admin_user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (pending_user_id, admin_user_id)
                );
                """
            )

    def ensure_root_user(self, telegram_id: int, username: str | None, first_name: str | None, last_name: str | None) -> dict:
        now = _now()
        with self.connect() as con:
            con.execute(
                """
                INSERT INTO users (telegram_id, username, first_name, last_name, status, app_role, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'approved', 'admin', ?, ?)
                ON CONFLICT(telegram_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = COALESCE(NULLIF(excluded.first_name, ''), users.first_name),
                    last_name = COALESCE(NULLIF(excluded.last_name, ''), users.last_name),
                    status = 'approved',
                    app_role = 'admin',
                    updated_at = excluded.updated_at
                """,
                (telegram_id, username, first_name or "", last_name or "", now, now),
            )
            return _one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def update_seen_profile(self, telegram_id: int, username: str | None) -> None:
        with self.connect() as con:
            con.execute(
                "UPDATE users SET username = ?, updated_at = ? WHERE telegram_id = ?",
                (username, _now(), telegram_id),
            )

    def create_pending_user(self, telegram_id: int, username: str | None, first_name: str, last_name: str) -> dict:
        now = _now()
        with self.connect() as con:
            con.execute(
                """
                INSERT INTO users (telegram_id, username, first_name, last_name, status, app_role, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', 'user', ?, ?)
                ON CONFLICT(telegram_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = excluded.first_name,
                    last_name = excluded.last_name,
                    status = CASE WHEN users.status = 'blocked' THEN users.status ELSE 'pending' END,
                    app_role = CASE WHEN users.status = 'blocked' THEN users.app_role ELSE 'user' END,
                    updated_at = excluded.updated_at
                """,
                (telegram_id, username, first_name, last_name, now, now),
            )
            return _one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def get_user(self, telegram_id: int) -> dict | None:
        with self.connect() as con:
            return _maybe_one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def approve_user(self, telegram_id: int) -> dict | None:
        with self.connect() as con:
            con.execute(
                "UPDATE users SET status = 'approved', updated_at = ? WHERE telegram_id = ? AND status = 'pending'",
                (_now(), telegram_id),
            )
            return _maybe_one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def block_user(self, telegram_id: int) -> dict | None:
        with self.connect() as con:
            con.execute(
                """
                UPDATE users
                SET status = 'blocked', app_role = 'user', updated_at = ?
                WHERE telegram_id = ?
                """,
                (_now(), telegram_id),
            )
            return _maybe_one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def unblock_user(self, telegram_id: int) -> dict | None:
        with self.connect() as con:
            con.execute(
                "UPDATE users SET status = 'approved', app_role = 'user', updated_at = ? WHERE telegram_id = ?",
                (_now(), telegram_id),
            )
            return _maybe_one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def set_admin(self, telegram_id: int, is_admin: bool) -> dict | None:
        with self.connect() as con:
            con.execute(
                """
                UPDATE users
                SET app_role = ?, status = 'approved', updated_at = ?
                WHERE telegram_id = ? AND status != 'blocked'
                """,
                ("admin" if is_admin else "user", _now(), telegram_id),
            )
            return _maybe_one(con.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)))

    def list_users(self, statuses: Iterable[str] | None = None, admin_only: bool = False) -> list[dict]:
        clauses: list[str] = []
        params: list[str] = []
        if statuses:
            status_values = list(statuses)
            clauses.append(f"status IN ({','.join('?' for _ in status_values)})")
            params.extend(status_values)
        if admin_only:
            clauses.append("status = 'approved'")
            clauses.append("app_role = 'admin'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as con:
            rows = con.execute(
                f"""
                SELECT *
                FROM users
                {where}
                ORDER BY app_role DESC, first_name COLLATE NOCASE, last_name COLLATE NOCASE, telegram_id
                """,
                params,
            )
            return [_row(row) for row in rows]

    def list_approved_users(self) -> list[dict]:
        return self.list_users(statuses=("approved",), admin_only=False)

    def is_admin(self, telegram_id: int, root_admin_id: int | None) -> bool:
        if root_admin_id is not None and telegram_id == root_admin_id:
            return True
        user = self.get_user(telegram_id)
        return bool(user and user["status"] == "approved" and user["app_role"] == "admin")

    def list_admin_ids(self, root_admin_id: int | None) -> list[int]:
        ids: set[int] = set()
        if root_admin_id is not None:
            ids.add(root_admin_id)
        with self.connect() as con:
            rows = con.execute("SELECT telegram_id FROM users WHERE status = 'approved' AND app_role = 'admin'")
            ids.update(int(row["telegram_id"]) for row in rows)
        return sorted(ids, key=lambda item: (item != root_admin_id, item))

    def add_subscription(self, user_id: int) -> None:
        with self.connect() as con:
            con.execute(
                "INSERT OR IGNORE INTO subscriptions (user_id, created_at) VALUES (?, ?)",
                (user_id, _now()),
            )

    def remove_subscription(self, user_id: int) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM subscriptions WHERE user_id = ?", (user_id,))

    def list_subscribers(self) -> list[int]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT s.user_id
                FROM subscriptions s
                JOIN users u ON u.telegram_id = s.user_id
                WHERE u.status = 'approved' AND u.app_role = 'admin'
                ORDER BY s.user_id
                """
            )
            return [int(row["user_id"]) for row in rows]

    def add_group_subscription(self, chat_id: int, chat_type: str, title: str | None) -> None:
        with self.connect() as con:
            con.execute(
                """
                INSERT INTO group_subscriptions (chat_id, chat_type, title, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    chat_type = excluded.chat_type,
                    title = excluded.title
                """,
                (chat_id, chat_type, title, _now()),
            )

    def remove_group_subscription(self, chat_id: int) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM group_subscriptions WHERE chat_id = ?", (chat_id,))

    def list_group_subscribers(self) -> list[int]:
        with self.connect() as con:
            rows = con.execute("SELECT chat_id FROM group_subscriptions ORDER BY chat_id")
            return [int(row["chat_id"]) for row in rows]

    def disable_occurrence(self, service_date: str, service_key: str) -> None:
        with self.connect() as con:
            con.execute(
                """
                INSERT OR IGNORE INTO disabled_occurrences (service_date, service_key, created_at)
                VALUES (?, ?, ?)
                """,
                (service_date, service_key, _now()),
            )

    def enable_occurrence(self, service_date: str, service_key: str) -> None:
        with self.connect() as con:
            con.execute(
                "DELETE FROM disabled_occurrences WHERE service_date = ? AND service_key = ?",
                (service_date, service_key),
            )

    def is_occurrence_disabled(self, service_date: str, service_key: str) -> bool:
        with self.connect() as con:
            row = con.execute(
                "SELECT 1 FROM disabled_occurrences WHERE service_date = ? AND service_key = ?",
                (service_date, service_key),
            ).fetchone()
            return row is not None

    def list_disabled_occurrence_keys(self, occurrences: Iterable[Occurrence]) -> set[tuple[str, str]]:
        pairs = {(occ.date_key, occ.service_key) for occ in occurrences}
        if not pairs:
            return set()

        result: set[tuple[str, str]] = set()
        with self.connect() as con:
            for service_date, service_key in pairs:
                row = con.execute(
                    "SELECT service_date, service_key FROM disabled_occurrences WHERE service_date = ? AND service_key = ?",
                    (service_date, service_key),
                ).fetchone()
                if row is not None:
                    result.add((str(row["service_date"]), str(row["service_key"])))
        return result

    def add_approval_message(self, pending_user_id: int, admin_user_id: int, chat_id: int, message_id: int) -> None:
        with self.connect() as con:
            con.execute(
                """
                INSERT INTO approval_messages (pending_user_id, admin_user_id, chat_id, message_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(pending_user_id, admin_user_id) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    message_id = excluded.message_id,
                    created_at = excluded.created_at
                """,
                (pending_user_id, admin_user_id, chat_id, message_id, _now()),
            )

    def list_approval_messages(self, pending_user_id: int) -> list[dict]:
        with self.connect() as con:
            rows = con.execute(
                "SELECT * FROM approval_messages WHERE pending_user_id = ?",
                (pending_user_id,),
            )
            return [_row(row) for row in rows]

    def clear_approval_messages(self, pending_user_id: int) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM approval_messages WHERE pending_user_id = ?", (pending_user_id,))

    def get_signups(self, occurrences: Iterable[Occurrence]) -> dict[tuple[str, str, str], dict]:
        pairs = {(occ.date_key, occ.service_key) for occ in occurrences}
        if not pairs:
            return {}

        result: dict[tuple[str, str, str], dict] = {}
        with self.connect() as con:
            for service_date, service_key in pairs:
                rows = con.execute(
                    """
                    SELECT s.service_date, s.service_key, s.service_role, u.telegram_id, u.username, u.first_name, u.last_name
                    FROM signups s
                    JOIN users u ON u.telegram_id = s.user_id
                    WHERE s.service_date = ? AND s.service_key = ?
                    """,
                    (service_date, service_key),
                )
                for row in rows:
                    data = _row(row)
                    result[(data["service_date"], data["service_key"], data["service_role"])] = data
        return result

    def get_signups_for_occurrence(self, service_date: str, service_key: str) -> dict[str, dict]:
        with self.connect() as con:
            rows = con.execute(
                """
                SELECT s.service_role, u.telegram_id, u.username, u.first_name, u.last_name
                FROM signups s
                JOIN users u ON u.telegram_id = s.user_id
                WHERE s.service_date = ? AND s.service_key = ?
                """,
                (service_date, service_key),
            )
            return {row["service_role"]: _row(row) for row in rows}

    def assign_signup(self, service_date: str, service_key: str, service_role: str, user_id: int) -> None:
        now = _now()
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            existing = _maybe_one(
                con.execute(
                    """
                    SELECT user_id
                    FROM signups
                    WHERE service_date = ? AND service_key = ? AND service_role = ?
                    """,
                    (service_date, service_key, service_role),
                )
            )
            if existing and int(existing["user_id"]) != user_id:
                raise SignupConflictError("service role is already occupied")

            con.execute(
                "DELETE FROM signups WHERE service_date = ? AND service_key = ? AND user_id = ?",
                (service_date, service_key, user_id),
            )
            con.execute(
                """
                INSERT INTO signups (service_date, service_key, service_role, user_id, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (service_date, service_key, service_role, user_id, now),
            )

    def remove_signup_by_user(self, service_date: str, service_key: str, user_id: int) -> int:
        with self.connect() as con:
            cursor = con.execute(
                "DELETE FROM signups WHERE service_date = ? AND service_key = ? AND user_id = ?",
                (service_date, service_key, user_id),
            )
            return int(cursor.rowcount)

    def admin_assign_signup(self, service_date: str, service_key: str, service_role: str, user_id: int) -> None:
        now = _now()
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "DELETE FROM signups WHERE service_date = ? AND service_key = ? AND user_id = ?",
                (service_date, service_key, user_id),
            )
            con.execute(
                """
                INSERT INTO signups (service_date, service_key, service_role, user_id, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(service_date, service_key, service_role) DO UPDATE SET
                    user_id = excluded.user_id,
                    updated_at = excluded.updated_at
                """,
                (service_date, service_key, service_role, user_id, now),
            )

    def admin_clear_signup(self, service_date: str, service_key: str, service_role: str) -> int:
        with self.connect() as con:
            cursor = con.execute(
                "DELETE FROM signups WHERE service_date = ? AND service_key = ? AND service_role = ?",
                (service_date, service_key, service_role),
            )
            return int(cursor.rowcount)

    def get_preachers(self, occurrences: Iterable[Occurrence]) -> dict[tuple[str, str], str]:
        pairs = {(occ.date_key, occ.service_key) for occ in occurrences}
        if not pairs:
            return {}

        result: dict[tuple[str, str], str] = {}
        with self.connect() as con:
            for service_date, service_key in pairs:
                row = _maybe_one(
                    con.execute(
                        "SELECT name FROM preachers WHERE service_date = ? AND service_key = ?",
                        (service_date, service_key),
                    )
                )
                if row:
                    result[(service_date, service_key)] = row["name"]
        return result

    def get_preacher(self, service_date: str, service_key: str) -> str | None:
        with self.connect() as con:
            row = _maybe_one(
                con.execute(
                    "SELECT name FROM preachers WHERE service_date = ? AND service_key = ?",
                    (service_date, service_key),
                )
            )
            return str(row["name"]) if row else None

    def set_preacher(self, service_date: str, service_key: str, name: str | None) -> None:
        with self.connect() as con:
            if name is None:
                con.execute(
                    "DELETE FROM preachers WHERE service_date = ? AND service_key = ?",
                    (service_date, service_key),
                )
            else:
                con.execute(
                    """
                    INSERT INTO preachers (service_date, service_key, name, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(service_date, service_key) DO UPDATE SET
                        name = excluded.name,
                        updated_at = excluded.updated_at
                    """,
                    (service_date, service_key, name, _now()),
                )

    def get_comments(self, occurrences: Iterable[Occurrence]) -> dict[tuple[str, str], str]:
        pairs = {(occ.date_key, occ.service_key) for occ in occurrences}
        if not pairs:
            return {}

        result: dict[tuple[str, str], str] = {}
        with self.connect() as con:
            for service_date, service_key in pairs:
                row = _maybe_one(
                    con.execute(
                        "SELECT text FROM occurrence_comments WHERE service_date = ? AND service_key = ?",
                        (service_date, service_key),
                    )
                )
                if row:
                    result[(service_date, service_key)] = row["text"]
        return result

    def get_comment(self, service_date: str, service_key: str) -> str | None:
        with self.connect() as con:
            row = _maybe_one(
                con.execute(
                    "SELECT text FROM occurrence_comments WHERE service_date = ? AND service_key = ?",
                    (service_date, service_key),
                )
            )
            return str(row["text"]) if row else None

    def set_comment(self, service_date: str, service_key: str, text: str | None) -> None:
        with self.connect() as con:
            if text is None:
                con.execute(
                    "DELETE FROM occurrence_comments WHERE service_date = ? AND service_key = ?",
                    (service_date, service_key),
                )
            else:
                con.execute(
                    """
                    INSERT INTO occurrence_comments (service_date, service_key, text, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(service_date, service_key) DO UPDATE SET
                        text = excluded.text,
                        updated_at = excluded.updated_at
                    """,
                    (service_date, service_key, text, _now()),
                )


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _row(row: sqlite3.Row) -> dict:
    return dict(row)


def _one(cursor: sqlite3.Cursor) -> dict:
    row = cursor.fetchone()
    if row is None:
        raise LookupError("expected one row")
    return _row(row)


def _maybe_one(cursor: sqlite3.Cursor) -> dict | None:
    row = cursor.fetchone()
    return _row(row) if row is not None else None
