from concurrent.futures import ThreadPoolExecutor
from datetime import date
import sqlite3

import pytest
from telegram import User

from app.config import ServiceTemplate
from app.db import Database, SignupConflictError
from app.schedule import Occurrence


CHAT = -100


@pytest.fixture
def scheduling(tmp_path):
    database = Database(tmp_path / "bot.sqlite3")
    database.init_schema()
    database.remember(CHAT, User(1, "Иван", False, username="ivan"))
    database.remember(CHAT, User(2, "Павел", False, username="pavel"))
    service = ServiceTemplate("sunday", "ВС", 7, ("11:00", "14:00"), ("админ", "помощник"), 0)
    return database, Occurrence(date(2026, 12, 6), service)


def test_repeated_signup_and_failed_switch_keep_existing_assignments(scheduling):
    database, occurrence = scheduling

    assert database.assign_signup(CHAT, occurrence, "админ", 1)
    assert not database.assign_signup(CHAT, occurrence, "админ", 1)
    assert database.assign_signup(CHAT, occurrence, "помощник", 2)
    with pytest.raises(SignupConflictError):
        database.assign_signup(CHAT, occurrence, "помощник", 1)

    signups, _ = database.snapshot(CHAT, [occurrence])
    assert {key[-1]: row["telegram_id"] for key, row in signups.items()} == {"админ": 1, "помощник": 2}
    assert not database.remove_signup(CHAT, occurrence, 1, "помощник")
    assert database.remove_signup(CHAT, occurrence, 2, None)
    assert database.assign_signup(CHAT, occurrence, "помощник", 1)
    signups, _ = database.snapshot(CHAT, [occurrence])
    assert {key[-1]: row["telegram_id"] for key, row in signups.items()} == {"помощник": 1}


def test_concurrent_signup_only_fills_a_role_once(scheduling):
    database, occurrence = scheduling

    def try_signup(user_id):
        try:
            return database.assign_signup(CHAT, occurrence, "админ", user_id)
        except SignupConflictError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_signup, (1, 2))) == [False, True]


def test_reassigned_username_does_not_transfer_admin_rights(scheduling):
    database, _ = scheduling
    database.grant_admin(CHAT, 1)
    database.remember(CHAT, User(2, "Павел", False, username="IVAN"))

    assert database.member_id(CHAT, "ivan") == 2
    assert database.is_admin(CHAT, 1)
    assert not database.is_admin(CHAT, 2)


def test_signups_preachers_and_admins_are_separate_for_each_group(scheduling):
    database, occurrence = scheduling
    other_chat = -200
    database.remember(other_chat, User(1, "Иван", False, username="ivan"))
    database.grant_admin(CHAT, 1)
    database.assign_signup(CHAT, occurrence, "админ", 1)
    database.set_preacher(CHAT, occurrence, "Павел")

    assert not database.is_admin(other_chat, 1)
    assert database.snapshot(other_chat, [occurrence]) == ({}, {})
    assert database.assign_signup(other_chat, occurrence, "админ", 1)
    assert database.remove_signup(other_chat, occurrence, 1, None)
    signups, preachers = database.snapshot(CHAT, [occurrence])
    assert len(signups) == 1
    assert list(preachers.values()) == ["Павел"]


def test_legacy_database_cannot_be_opened_as_new_database(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE users (telegram_id INTEGER PRIMARY KEY)")
    before = path.read_bytes()

    with pytest.raises(ValueError, match="legacy database"):
        Database(path).init_schema()

    assert path.read_bytes() == before
