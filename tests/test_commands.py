import asyncio

from app.commands import ADMIN_COMMANDS, EMPTY_COMMANDS, USER_COMMANDS, commands_for_user, set_base_commands, set_commands_for_user


class FakeBot:
    def __init__(self):
        self.commands = []

    async def set_my_commands(self, commands, **kwargs):
        self.commands.append((tuple(command.command for command in commands), kwargs.get("scope")))


def test_commands_for_approved_user():
    user = {"telegram_id": 1, "status": "approved", "app_role": "user"}

    commands = commands_for_user(user, root_admin_id=100)

    assert commands == USER_COMMANDS


def test_commands_for_admin_and_root():
    admin = {"telegram_id": 1, "status": "approved", "app_role": "admin"}
    root = {"telegram_id": 100, "status": "approved", "app_role": "user"}

    assert commands_for_user(admin, root_admin_id=100) == ADMIN_COMMANDS
    assert commands_for_user(root, root_admin_id=100) == ADMIN_COMMANDS


def test_commands_for_blocked_user_are_empty():
    user = {"telegram_id": 1, "status": "blocked", "app_role": "user"}

    commands = commands_for_user(user, root_admin_id=100)

    assert commands == EMPTY_COMMANDS


def test_set_base_commands_sets_private_and_group_scopes():
    bot = FakeBot()

    asyncio.run(set_base_commands(bot))

    assert [commands for commands, _scope in bot.commands] == [("start", "docs"), ("schedule",)]


def test_set_commands_for_user_uses_chat_scope():
    bot = FakeBot()
    user = {"telegram_id": 1, "status": "approved", "app_role": "user"}

    asyncio.run(set_commands_for_user(bot, user, root_admin_id=100))

    commands, scope = bot.commands[0]
    assert commands == ("docs", "schedule", "serve")
    assert scope.chat_id == 1
