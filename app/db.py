from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from typing import TYPE_CHECKING, Sequence

from app.schedule import Occurrence

if TYPE_CHECKING:
    from telegram import User


# Telegram group IDs are negative. Slot zero holds the schedule before the first group connects.
UNCONNECTED_SCHEDULE = 0


class SignupConflictError(ValueError):
    pass


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    def init_schema(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            legacy = connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'")
            if legacy.fetchone():
                raise ValueError("sqlite_path points to the legacy database; choose a fresh SQLite file")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS connected_group (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    chat_id INTEGER NOT NULL CHECK (chat_id < 0)
                );

                CREATE TABLE IF NOT EXISTS members (
                    chat_id INTEGER NOT NULL,
                    telegram_id INTEGER NOT NULL,
                    username TEXT COLLATE NOCASE,
                    first_name TEXT NOT NULL,
                    last_name TEXT NOT NULL,
                    PRIMARY KEY (chat_id, telegram_id),
                    UNIQUE (chat_id, username)
                );

                CREATE TABLE IF NOT EXISTS admins (
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (chat_id, user_id),
                    FOREIGN KEY (chat_id, user_id) REFERENCES members(chat_id, telegram_id)
                );

                CREATE TABLE IF NOT EXISTS signups (
                    chat_id INTEGER NOT NULL,
                    service_date TEXT NOT NULL,
                    service_key TEXT NOT NULL,
                    service_role TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (chat_id, service_date, service_key, service_role),
                    UNIQUE (chat_id, service_date, service_key, user_id),
                    FOREIGN KEY (chat_id, user_id) REFERENCES members(chat_id, telegram_id)
                );

                CREATE TABLE IF NOT EXISTS preachers (
                    chat_id INTEGER NOT NULL,
                    service_date TEXT NOT NULL,
                    service_key TEXT NOT NULL,
                    name TEXT NOT NULL,
                    PRIMARY KEY (chat_id, service_date, service_key)
                );
                """
            )

    def connected_chat_id(self) -> int | None:
        with self.connect() as connection:
            row = connection.execute("SELECT chat_id FROM connected_group WHERE singleton = 1").fetchone()
            return row["chat_id"] if row else None

    def connect_chat(self, chat_id: int) -> bool:
        with self.connect() as connection:
            added = connection.execute(
                "INSERT INTO connected_group (singleton, chat_id) VALUES (1, ?) ON CONFLICT (singleton) DO NOTHING",
                (chat_id,),
            )
            if added.rowcount:
                self._move_schedule(connection, UNCONNECTED_SCHEDULE, chat_id)
                return True
            row = connection.execute("SELECT chat_id FROM connected_group WHERE singleton = 1").fetchone()
            return row["chat_id"] == chat_id

    def migrate_chat(self, old_chat_id: int, new_chat_id: int) -> None:
        with self.connect() as connection:
            updated = connection.execute(
                "UPDATE connected_group SET chat_id = ? WHERE singleton = 1 AND chat_id = ?",
                (new_chat_id, old_chat_id),
            )
            if updated.rowcount:
                self._move_schedule(connection, old_chat_id, new_chat_id)

    @staticmethod
    def _move_schedule(connection: sqlite3.Connection, old_chat_id: int, new_chat_id: int) -> None:
        connection.execute("PRAGMA defer_foreign_keys = ON")
        for table in ("members", "admins", "signups", "preachers"):
            connection.execute(f"UPDATE {table} SET chat_id = ? WHERE chat_id = ?", (new_chat_id, old_chat_id))

    def remember(self, chat_id: int, user: User) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE members SET username = NULL WHERE chat_id = ? AND username = ? AND telegram_id <> ?",
                (chat_id, user.username, user.id),
            )
            connection.execute(
                """
                INSERT INTO members (chat_id, telegram_id, username, first_name, last_name)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (chat_id, telegram_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = excluded.first_name,
                    last_name = excluded.last_name
                """,
                (chat_id, user.id, user.username, user.first_name, user.last_name or ""),
            )

    def member_id(self, chat_id: int, username: str) -> int | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT telegram_id FROM members WHERE chat_id = ? AND username = ?", (chat_id, username)
            ).fetchone()
            return row["telegram_id"] if row else None

    def is_admin(self, chat_id: int, user_id: int) -> bool:
        with self.connect() as connection:
            row = connection.execute("SELECT 1 FROM admins WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
            return row.fetchone() is not None

    def grant_admin(self, chat_id: int, user_id: int) -> None:
        with self.connect() as connection:
            connection.execute("INSERT OR IGNORE INTO admins (chat_id, user_id) VALUES (?, ?)", (chat_id, user_id))

    def assign_signup(self, chat_id: int, occurrence: Occurrence, role: str, user_id: int) -> bool:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            occupied = connection.execute(
                "SELECT user_id FROM signups WHERE chat_id = ? AND service_date = ? AND service_key = ? AND service_role = ?",
                (chat_id, occurrence.date_key, occurrence.service_key, role),
            ).fetchone()
            if occupied:
                if occupied["user_id"] == user_id:
                    return False
                raise SignupConflictError("service role is already occupied")
            connection.execute(
                """
                INSERT INTO signups (chat_id, service_date, service_key, service_role, user_id)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (chat_id, service_date, service_key, user_id) DO UPDATE SET service_role = excluded.service_role
                """,
                (chat_id, occurrence.date_key, occurrence.service_key, role, user_id),
            )
            return True

    def remove_signup(self, chat_id: int, occurrence: Occurrence, user_id: int, role: str | None) -> bool:
        with self.connect() as connection:
            removed = connection.execute(
                """
                DELETE FROM signups
                WHERE chat_id = ? AND service_date = ? AND service_key = ? AND user_id = ?
                    AND (? IS NULL OR service_role = ?)
                """,
                (chat_id, occurrence.date_key, occurrence.service_key, user_id, role, role),
            )
            return removed.rowcount > 0

    def set_preacher(self, chat_id: int, occurrence: Occurrence, name: str | None) -> None:
        key = (chat_id, occurrence.date_key, occurrence.service_key)
        with self.connect() as connection:
            if name is None:
                connection.execute("DELETE FROM preachers WHERE chat_id = ? AND service_date = ? AND service_key = ?", key)
                return
            connection.execute(
                """
                INSERT INTO preachers (chat_id, service_date, service_key, name) VALUES (?, ?, ?, ?)
                ON CONFLICT (chat_id, service_date, service_key) DO UPDATE SET name = excluded.name
                """,
                (*key, name),
            )

    def snapshot(self, chat_id: int, occurrences: Sequence[Occurrence]) -> tuple[dict, dict]:
        if not occurrences:
            return {}, {}

        dates = [occurrence.date_key for occurrence in occurrences]
        date_range = (chat_id, min(dates), max(dates))
        with self.connect() as connection:
            connection.execute("BEGIN")
            signups = connection.execute(
                """
                SELECT s.service_date, s.service_key, s.service_role, m.*
                FROM signups AS s JOIN members AS m ON m.chat_id = s.chat_id AND m.telegram_id = s.user_id
                WHERE s.chat_id = ? AND s.service_date BETWEEN ? AND ?
                """,
                date_range,
            )
            preachers = connection.execute(
                "SELECT service_date, service_key, name FROM preachers WHERE chat_id = ? AND service_date BETWEEN ? AND ?",
                date_range,
            )
            return (
                {(row["service_date"], row["service_key"], row["service_role"]): dict(row) for row in signups},
                {(row["service_date"], row["service_key"]): row["name"] for row in preachers},
            )
