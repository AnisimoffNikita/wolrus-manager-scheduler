import asyncio

from app.config import BotConfig, ServiceTemplate
from app.db import Database
from app.handlers import BotHandlers
from app.schedule import format_short_date, next_occurrences


class FakeUser:
    def __init__(self, user_id, username="user", first_name="Test", last_name="User"):
        self.id = user_id
        self.username = username
        self.first_name = first_name
        self.last_name = last_name


class FakeChat:
    def __init__(self, chat_type="private", chat_id=1, title=None):
        self.type = chat_type
        self.id = chat_id
        self.title = title


class FakeMessage:
    def __init__(self, text=""):
        self.text = text
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(("text", text, kwargs))

    async def reply_html(self, text, **kwargs):
        self.replies.append(("html", text, kwargs))


class FakeQuery:
    def __init__(self, data, from_user):
        self.data = data
        self.from_user = from_user
        self.edits = []
        self.answers = []

    async def answer(self, *args, **kwargs):
        self.answers.append((args, kwargs))

    async def edit_message_text(self, text, **kwargs):
        self.edits.append((text, kwargs))


class FakeBot:
    def __init__(self):
        self.edits = []
        self.sent = []
        self.commands = []

    async def edit_message_text(self, text, **kwargs):
        self.edits.append((text, kwargs))

    async def send_message(self, user_id, text, **kwargs):
        self.sent.append((user_id, text, kwargs))

    async def set_my_commands(self, commands, **kwargs):
        self.commands.append((tuple(command.command for command in commands), kwargs.get("scope")))


class FakeContext:
    def __init__(self):
        self.user_data = {}
        self.bot = FakeBot()


class FakeUpdate:
    def __init__(self, user, chat, message=None, callback_query=None):
        self.effective_user = user
        self.effective_chat = chat
        self.effective_message = message
        self.callback_query = callback_query


def make_handlers(tmp_path, root_id=100):
    db = Database(tmp_path / "bot.sqlite3")
    db.init_schema()
    config = BotConfig(
        bot_token="token",
        timezone="Europe/Moscow",
        services=(ServiceTemplate("svc_0", "4.0", 7, ("17:30",), ("админ", "помощник"), 0),),
    )
    return BotHandlers(db, config, root_id), db


def keyboard_callback_data(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def test_registration_approval_edits_saved_admin_messages(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    db.create_pending_user(200, "newbie", "Иван", "Петров")
    db.add_approval_message(200, 100, 100, 55)
    query = FakeQuery("reg:a:200", FakeUser(100, "root"))
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.approval_callback(update, context))

    assert db.get_user(200)["status"] == "approved"
    assert context.bot.edits
    assert "Пользователь одобрен: Иван Петров, @newbie" in context.bot.edits[0][0]
    assert context.bot.sent == [(200, "Ваша заявка одобрена. Теперь можно пользоваться /docs, /schedule и /serve.", {})]
    assert context.bot.commands[-1][0] == ("docs", "schedule", "serve")
    assert context.bot.commands[-1][1].chat_id == 200


def test_blocked_user_is_rejected_even_in_group_schedule(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "blocked", "Bad", "User")
    db.block_user(200)
    message = FakeMessage("/schedule")
    update = FakeUpdate(FakeUser(200, "blocked"), FakeChat("group"), message=message)
    context = FakeContext()

    asyncio.run(handlers.schedule_command(update, context))

    assert message.replies[0][1] == "Доступ заблокирован."


def test_group_schedule_works_without_registration(tmp_path):
    handlers, _db = make_handlers(tmp_path)
    message = FakeMessage("/schedule")
    update = FakeUpdate(FakeUser(300, "guest"), FakeChat("group"), message=message)
    context = FakeContext()

    asyncio.run(handlers.schedule_command(update, context))

    assert message.replies[0][0] == "html"
    assert "4.0" in message.replies[0][1]


def test_start_for_new_user_sends_short_docs(tmp_path):
    handlers, _db = make_handlers(tmp_path)
    message = FakeMessage("/start")
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.start_command(update, context))

    assert context.user_data["awaiting"] == "registration_name"
    assert "Полная инструкция: /docs" in message.replies[0][1]
    assert "Введите имя и фамилию" in message.replies[0][1]


def test_docs_command_is_available_before_approval(tmp_path):
    handlers, _db = make_handlers(tmp_path)
    message = FakeMessage("/docs")
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.docs_command(update, context))

    assert message.replies[0][0] == "text"
    assert "Инструкция для пользователей" in message.replies[0][1]
    assert "/serve - отметиться" in message.replies[0][1]


def test_docs_command_rejects_blocked_user(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "blocked", "Bad", "User")
    db.block_user(200)
    message = FakeMessage("/docs")
    update = FakeUpdate(FakeUser(200, "blocked"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.docs_command(update, context))

    assert message.replies[0][1] == "Доступ заблокирован."


def test_serve_signup_removes_inline_menu_after_success(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    occurrence = next_occurrences(handlers.config)[0]
    query = FakeQuery(f"s:r:{occurrence.date_key}:{occurrence.service_key}:0", FakeUser(200, "user"))
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.serve_callback(update, context))

    assert db.get_signups_for_occurrence(occurrence.date_key, occurrence.service_key)["админ"]["telegram_id"] == 200
    text, kwargs = query.edits[-1]
    assert text == f"Готово: админ на {format_short_date(occurrence.service_date)} 4.0."
    assert "reply_markup" not in kwargs


def test_serve_unserve_removes_inline_menu_after_success(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    occurrence = next_occurrences(handlers.config)[0]
    db.assign_signup(occurrence.date_key, occurrence.service_key, "админ", 200)
    query = FakeQuery(f"s:u:{occurrence.date_key}:{occurrence.service_key}", FakeUser(200, "user"))
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.serve_callback(update, context))

    assert db.get_signups_for_occurrence(occurrence.date_key, occurrence.service_key) == {}
    text, kwargs = query.edits[-1]
    assert text == f"Отметка снята: {format_short_date(occurrence.service_date)} 4.0."
    assert "reply_markup" not in kwargs


def test_root_cannot_be_blocked_or_demoted(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    query = FakeQuery("u:act:block:users:100:0", FakeUser(100, "root"))
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.user_callback(update, context))

    assert db.get_user(100)["status"] == "approved"
    assert query.edits[0][0] == "Root admin нельзя заблокировать или разжаловать."


def test_root_start_sets_admin_commands(tmp_path):
    handlers, db = make_handlers(tmp_path)
    message = FakeMessage("/start")
    update = FakeUpdate(FakeUser(100, "root", "Root", "Admin"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.start_command(update, context))

    assert db.get_user(100)["app_role"] == "admin"
    assert context.bot.commands[-1][0] == (
        "docs",
        "schedule",
        "serve",
        "users",
        "admins",
        "blocked",
        "subscribe",
        "unsubscribe",
        "set_preacher",
        "comment",
        "edit",
        "disable",
        "enable",
    )
    assert context.bot.commands[-1][1].chat_id == 100


def test_admin_role_changes_update_command_menu(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    context = FakeContext()

    make_admin_query = FakeQuery("u:act:make_admin:users:200:0", FakeUser(100, "root"))
    make_admin_update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=make_admin_query)
    asyncio.run(handlers.user_callback(make_admin_update, context))

    assert context.bot.commands[-1][0] == (
        "docs",
        "schedule",
        "serve",
        "users",
        "admins",
        "blocked",
        "subscribe",
        "unsubscribe",
        "set_preacher",
        "comment",
        "edit",
        "disable",
        "enable",
    )
    assert context.bot.commands[-1][1].chat_id == 200

    remove_admin_query = FakeQuery("u:act:remove_admin:users:200:0", FakeUser(100, "root"))
    remove_admin_update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=remove_admin_query)
    asyncio.run(handlers.user_callback(remove_admin_update, context))

    assert context.bot.commands[-1][0] == ("docs", "schedule", "serve")
    assert context.bot.commands[-1][1].chat_id == 200


def test_block_and_unblock_update_command_menu(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    context = FakeContext()

    block_query = FakeQuery("u:act:block:users:200:0", FakeUser(100, "root"))
    block_update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=block_query)
    asyncio.run(handlers.user_callback(block_update, context))

    assert context.bot.commands[-1][0] == ()
    assert context.bot.commands[-1][1].chat_id == 200

    unblock_query = FakeQuery("u:act:unblock:blocked:200:0", FakeUser(100, "root"))
    unblock_update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=unblock_query)
    asyncio.run(handlers.user_callback(unblock_update, context))

    assert context.bot.commands[-1][0] == ("docs", "schedule", "serve")
    assert context.bot.commands[-1][1].chat_id == 200


def test_users_menu_approve_notifies_user(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    db.create_pending_user(200, "user", "Иван", "Петров")
    query = FakeQuery("u:act:approve:users:200:0", FakeUser(100, "root"))
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.user_callback(update, context))

    assert db.get_user(200)["status"] == "approved"
    assert context.bot.sent == [(200, "Ваша заявка одобрена. Теперь можно пользоваться /docs, /schedule и /serve.", {})]


def test_disable_command_shows_active_occurrences_for_admin(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    occurrence = next_occurrences(handlers.config)[0]
    message = FakeMessage("/disable")
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.disable_command(update, context))

    kind, text, kwargs = message.replies[0]
    assert kind == "text"
    assert text == "Выберите собрание, чтобы закрыть отметки:"
    assert f"occ:d:{occurrence.date_key}:{occurrence.service_key}" in keyboard_callback_data(kwargs["reply_markup"])


def test_disable_callback_closes_occurrence(tmp_path):
    handlers, db = make_handlers(tmp_path)
    occurrence = next_occurrences(handlers.config)[0]
    query = FakeQuery(f"occ:d:{occurrence.date_key}:{occurrence.service_key}", FakeUser(100, "root"))
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.occurrence_status_callback(update, context))

    assert db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key)
    assert query.edits == [(f"Ок, отметки закрыты: {format_short_date(occurrence.service_date)} 4.0.", {})]


def test_serve_command_hides_disabled_occurrence(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    occurrences = next_occurrences(handlers.config)
    disabled = occurrences[0]
    visible = occurrences[1]
    db.disable_occurrence(disabled.date_key, disabled.service_key)
    message = FakeMessage("/serve")
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.serve_command(update, context))

    callback_data = keyboard_callback_data(message.replies[0][2]["reply_markup"])
    assert f"s:o:{disabled.date_key}:{disabled.service_key}" not in callback_data
    assert f"s:o:{visible.date_key}:{visible.service_key}" in callback_data


def test_serve_callback_rejects_disabled_occurrence_assignment(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    occurrence = next_occurrences(handlers.config)[0]
    db.disable_occurrence(occurrence.date_key, occurrence.service_key)
    query = FakeQuery(f"s:r:{occurrence.date_key}:{occurrence.service_key}:0", FakeUser(200, "user"))
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.serve_callback(update, context))

    assert db.get_signups_for_occurrence(occurrence.date_key, occurrence.service_key) == {}
    assert query.edits == [("Отметки на это собрание закрыты.", {})]


def test_serve_callback_rejects_disabled_occurrence_unserve(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    occurrence = next_occurrences(handlers.config)[0]
    db.assign_signup(occurrence.date_key, occurrence.service_key, "админ", 200)
    db.disable_occurrence(occurrence.date_key, occurrence.service_key)
    query = FakeQuery(f"s:u:{occurrence.date_key}:{occurrence.service_key}", FakeUser(200, "user"))
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.serve_callback(update, context))

    assert "админ" in db.get_signups_for_occurrence(occurrence.date_key, occurrence.service_key)
    assert query.edits == [("Отметки на это собрание закрыты.", {})]


def test_enable_command_shows_disabled_occurrences_and_opens_selected(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    occurrence = next_occurrences(handlers.config)[0]
    db.disable_occurrence(occurrence.date_key, occurrence.service_key)
    message = FakeMessage("/enable")
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.enable_command(update, context))

    kind, text, kwargs = message.replies[0]
    assert kind == "text"
    assert text == "Выберите собрание, чтобы открыть отметки:"
    assert f"occ:e:{occurrence.date_key}:{occurrence.service_key}" in keyboard_callback_data(kwargs["reply_markup"])

    query = FakeQuery(f"occ:e:{occurrence.date_key}:{occurrence.service_key}", FakeUser(100, "root"))
    callback_update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=query)
    asyncio.run(handlers.occurrence_status_callback(callback_update, context))

    assert not db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key)
    assert query.edits == [(f"Ок, отметки открыты: {format_short_date(occurrence.service_date)} 4.0.", {})]


def test_disable_command_rejects_non_admin(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    message = FakeMessage("/disable")
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.disable_command(update, context))

    assert message.replies == [("text", "Команда доступна только администраторам.", {})]


def test_comment_command_shows_occurrences_for_admin(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    occurrence = next_occurrences(handlers.config)[0]
    message = FakeMessage("/comment")
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.comment_command(update, context))

    kind, text, kwargs = message.replies[0]
    assert kind == "text"
    assert text == "Выберите собрание для комментария:"
    assert f"com:s:{occurrence.date_key}:{occurrence.service_key}" in keyboard_callback_data(kwargs["reply_markup"])


def test_comment_callback_saves_target_and_asks_for_text(tmp_path):
    handlers, db = make_handlers(tmp_path)
    occurrence = next_occurrences(handlers.config)[0]
    db.set_comment(occurrence.date_key, occurrence.service_key, "старый комментарий")
    query = FakeQuery(f"com:s:{occurrence.date_key}:{occurrence.service_key}", FakeUser(100, "root"))
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.comment_callback(update, context))

    assert context.user_data["awaiting"] == "comment_text"
    assert context.user_data["comment_target"] == (occurrence.date_key, occurrence.service_key)
    assert "Введите комментарий" in query.edits[0][0]
    assert "старый комментарий" in query.edits[0][0]


def test_comment_text_saves_comment(tmp_path):
    handlers, db = make_handlers(tmp_path)
    occurrence = next_occurrences(handlers.config)[0]
    context = FakeContext()
    context.user_data["awaiting"] = "comment_text"
    context.user_data["comment_target"] = (occurrence.date_key, occurrence.service_key)
    message = FakeMessage("новый\nкомментарий")
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), message=message)

    asyncio.run(handlers.text_message(update, context))

    assert db.get_comment(occurrence.date_key, occurrence.service_key) == "новый\nкомментарий"
    assert "awaiting" not in context.user_data
    assert "comment_target" not in context.user_data
    assert message.replies == [(("text", f"Комментарий установлен для {format_short_date(occurrence.service_date)} 4.0.", {}))]


def test_comment_text_dash_deletes_comment(tmp_path):
    handlers, db = make_handlers(tmp_path)
    occurrence = next_occurrences(handlers.config)[0]
    db.set_comment(occurrence.date_key, occurrence.service_key, "старый комментарий")
    context = FakeContext()
    context.user_data["awaiting"] = "comment_text"
    context.user_data["comment_target"] = (occurrence.date_key, occurrence.service_key)
    message = FakeMessage("-")
    update = FakeUpdate(FakeUser(100, "root"), FakeChat(), message=message)

    asyncio.run(handlers.text_message(update, context))

    assert db.get_comment(occurrence.date_key, occurrence.service_key) is None
    assert message.replies == [(("text", f"Комментарий удален для {format_short_date(occurrence.service_date)} 4.0.", {}))]


def test_comment_command_rejects_non_admin(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    message = FakeMessage("/comment")
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), message=message)
    context = FakeContext()

    asyncio.run(handlers.comment_command(update, context))

    assert message.replies == [("text", "Команда доступна только администраторам.", {})]


def test_bot_admin_can_subscribe_group_chat(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "admin", "Анна", "Админ")
    db.approve_user(200)
    db.set_admin(200, True)
    message = FakeMessage("/subscribe")
    update = FakeUpdate(FakeUser(200, "admin"), FakeChat("supergroup", -100, "Служение"), message=message)
    context = FakeContext()

    asyncio.run(handlers.subscribe_command(update, context))

    assert db.list_group_subscribers() == [-100]
    assert message.replies == [("text", "Ок, чат подписан.", {})]


def test_root_admin_can_subscribe_group_chat_without_user_row(tmp_path):
    handlers, db = make_handlers(tmp_path)
    message = FakeMessage("/subscribe")
    update = FakeUpdate(FakeUser(100, "root"), FakeChat("group", -101, "Root group"), message=message)
    context = FakeContext()

    asyncio.run(handlers.subscribe_command(update, context))

    assert db.list_group_subscribers() == [-101]
    assert message.replies == [("text", "Ок, чат подписан.", {})]


def test_non_bot_admin_group_subscribe_and_unsubscribe_are_silent(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    subscribe_message = FakeMessage("/subscribe")
    subscribe_update = FakeUpdate(FakeUser(200, "user"), FakeChat("group", -100, "Group"), message=subscribe_message)
    context = FakeContext()

    asyncio.run(handlers.subscribe_command(subscribe_update, context))

    assert db.list_group_subscribers() == []
    assert subscribe_message.replies == []

    db.add_group_subscription(-100, "group", "Group")
    unsubscribe_message = FakeMessage("/unsubscribe")
    unsubscribe_update = FakeUpdate(FakeUser(200, "user"), FakeChat("group", -100, "Group"), message=unsubscribe_message)

    asyncio.run(handlers.unsubscribe_command(unsubscribe_update, context))

    assert db.list_group_subscribers() == [-100]
    assert unsubscribe_message.replies == []


def test_bot_admin_can_unsubscribe_group_chat(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "admin", "Анна", "Админ")
    db.approve_user(200)
    db.set_admin(200, True)
    db.add_group_subscription(-100, "group", "Group")
    message = FakeMessage("/unsubscribe")
    update = FakeUpdate(FakeUser(200, "admin"), FakeChat("group", -100, "Group"), message=message)
    context = FakeContext()

    asyncio.run(handlers.unsubscribe_command(update, context))

    assert db.list_group_subscribers() == []
    assert message.replies == [("text", "Ок, чат отписан.", {})]


def test_private_admin_subscribe_and_unsubscribe_still_work(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "admin", "Анна", "Админ")
    db.approve_user(200)
    db.set_admin(200, True)
    context = FakeContext()

    subscribe_message = FakeMessage("/subscribe")
    subscribe_update = FakeUpdate(FakeUser(200, "admin"), FakeChat(), message=subscribe_message)
    asyncio.run(handlers.subscribe_command(subscribe_update, context))

    assert db.list_subscribers() == [200]
    assert subscribe_message.replies == [("text", "Подписка на изменения расписания включена.", {})]

    unsubscribe_message = FakeMessage("/unsubscribe")
    unsubscribe_update = FakeUpdate(FakeUser(200, "admin"), FakeChat(), message=unsubscribe_message)
    asyncio.run(handlers.unsubscribe_command(unsubscribe_update, context))

    assert db.list_subscribers() == []
    assert unsubscribe_message.replies == [("text", "Подписка отключена.", {})]


def test_schedule_change_notifications_include_group_subscribers(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.ensure_root_user(100, "root", "Root", "Admin")
    db.add_subscription(100)
    db.add_group_subscription(-100, "group", "Group")
    context = FakeContext()

    asyncio.run(handlers._notify_schedule_change(context, "Расписание изменено."))

    assert context.bot.sent == [
        (100, "Расписание изменено.", {}),
        (-100, "Расписание изменено.", {}),
    ]
