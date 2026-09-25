from app.config import BotConfig, ServiceTemplate
from app.db import Database, SignupConflictError
from app.schedule import next_occurrences


def create_db(tmp_path):
    db = Database(tmp_path / "bot.sqlite3")
    db.init_schema()
    return db


def add_user(db, user_id, first="Иван", last="Петров", admin=False):
    db.create_pending_user(user_id, f"user{user_id}", first, last)
    db.approve_user(user_id)
    if admin:
        db.set_admin(user_id, True)
    return db.get_user(user_id)


def make_occurrences():
    config = BotConfig(
        bot_token="token",
        timezone="Europe/Moscow",
        services=(ServiceTemplate("svc_0", "4.0", 7, ("17:30",), ("админ", "помощник"), 0),),
    )
    return next_occurrences(config)


def test_schema_creation_is_idempotent(tmp_path):
    db = create_db(tmp_path)

    db.init_schema()

    assert db.get_user(1) is None


def test_signup_conflict_rejects_occupied_role(tmp_path):
    db = create_db(tmp_path)
    add_user(db, 1)
    add_user(db, 2)
    db.assign_signup("2026-09-06", "svc_0", "админ", 1)

    try:
        db.assign_signup("2026-09-06", "svc_0", "админ", 2)
    except SignupConflictError:
        pass
    else:
        raise AssertionError("expected SignupConflictError")

    signups = db.get_signups_for_occurrence("2026-09-06", "svc_0")
    assert signups["админ"]["telegram_id"] == 1


def test_user_can_remove_own_signup(tmp_path):
    db = create_db(tmp_path)
    add_user(db, 1)
    db.assign_signup("2026-09-06", "svc_0", "админ", 1)

    removed = db.remove_signup_by_user("2026-09-06", "svc_0", 1)

    assert removed == 1
    assert db.get_signups_for_occurrence("2026-09-06", "svc_0") == {}


def test_admin_edit_can_clear_and_assign_existing_user(tmp_path):
    db = create_db(tmp_path)
    add_user(db, 1)
    db.admin_assign_signup("2026-09-06", "svc_0", "админ", 1)
    db.admin_assign_signup("2026-09-06", "svc_0", "помощник", 1)

    signups = db.get_signups_for_occurrence("2026-09-06", "svc_0")
    assert signups["помощник"]["telegram_id"] == 1
    assert "админ" not in signups

    removed = db.admin_clear_signup("2026-09-06", "svc_0", "помощник")
    assert removed == 1
    assert db.get_signups_for_occurrence("2026-09-06", "svc_0") == {}


def test_group_subscriptions_are_idempotent_and_removable(tmp_path):
    db = create_db(tmp_path)

    db.add_group_subscription(-100, "group", "Old title")
    db.add_group_subscription(-100, "supergroup", "New title")

    assert db.list_group_subscribers() == [-100]
    with db.connect() as con:
        row = con.execute("SELECT * FROM group_subscriptions WHERE chat_id = ?", (-100,)).fetchone()
    assert row["chat_type"] == "supergroup"
    assert row["title"] == "New title"

    db.remove_group_subscription(-100)

    assert db.list_group_subscribers() == []


def test_disabled_occurrences_are_idempotent_listed_and_removable(tmp_path):
    db = create_db(tmp_path)
    occurrences = make_occurrences()
    occurrence = occurrences[0]

    db.disable_occurrence(occurrence.date_key, occurrence.service_key)
    db.disable_occurrence(occurrence.date_key, occurrence.service_key)

    assert db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key)
    assert db.list_disabled_occurrence_keys(occurrences) == {(occurrence.date_key, occurrence.service_key)}

    db.enable_occurrence(occurrence.date_key, occurrence.service_key)

    assert not db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key)
    assert db.list_disabled_occurrence_keys(occurrences) == set()


def test_comments_can_be_set_updated_listed_and_deleted(tmp_path):
    db = create_db(tmp_path)
    occurrences = make_occurrences()
    occurrence = occurrences[0]

    db.set_comment(occurrence.date_key, occurrence.service_key, "первый комментарий")
    db.set_comment(occurrence.date_key, occurrence.service_key, "обновленный комментарий")

    assert db.get_comment(occurrence.date_key, occurrence.service_key) == "обновленный комментарий"
    assert db.get_comments(occurrences) == {(occurrence.date_key, occurrence.service_key): "обновленный комментарий"}

    db.set_comment(occurrence.date_key, occurrence.service_key, None)

    assert db.get_comment(occurrence.date_key, occurrence.service_key) is None
    assert db.get_comments(occurrences) == {}
