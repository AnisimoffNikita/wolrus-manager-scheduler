import asyncio

from app.config import BotConfig, ServiceTemplate
from app.db import Database
from app.handlers import BotHandlers


class FakeUser:
    def __init__(self, user_id, username="user", first_name="Test", last_name="User"):
        self.id = user_id
        self.username = username
        self.first_name = first_name
        self.last_name = last_name


class FakeChat:
    def __init__(self, chat_type="private"):
        self.type = chat_type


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
    query = FakeQuery("s:r:2026-09-20:svc_0:0", FakeUser(200, "user"))
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.serve_callback(update, context))

    assert db.get_signups_for_occurrence("2026-09-20", "svc_0")["админ"]["telegram_id"] == 200
    text, kwargs = query.edits[-1]
    assert text == "Готово: админ на 20.09 4.0."
    assert "reply_markup" not in kwargs


def test_serve_unserve_removes_inline_menu_after_success(tmp_path):
    handlers, db = make_handlers(tmp_path)
    db.create_pending_user(200, "user", "Иван", "Петров")
    db.approve_user(200)
    db.assign_signup("2026-09-20", "svc_0", "админ", 200)
    query = FakeQuery("s:u:2026-09-20:svc_0", FakeUser(200, "user"))
    update = FakeUpdate(FakeUser(200, "user"), FakeChat(), callback_query=query)
    context = FakeContext()

    asyncio.run(handlers.serve_callback(update, context))

    assert db.get_signups_for_occurrence("2026-09-20", "svc_0") == {}
    text, kwargs = query.edits[-1]
    assert text == "Отметка снята: 20.09 4.0."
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
        "edit",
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
        "edit",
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
