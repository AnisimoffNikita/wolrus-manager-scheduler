from __future__ import annotations

import logging
from typing import Iterable, Mapping

from telegram import BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats, BotCommandScopeChat
from telegram.error import TelegramError

from app.db import Database


LOGGER = logging.getLogger(__name__)

PRIVATE_DEFAULT_COMMANDS = (
    BotCommand("start", "регистрация"),
    BotCommand("docs", "инструкция"),
)

USER_COMMANDS = (
    BotCommand("docs", "инструкция"),
    BotCommand("schedule", "расписание"),
    BotCommand("serve", "отметиться на служение"),
)

ADMIN_COMMANDS = (
    BotCommand("docs", "инструкция"),
    BotCommand("schedule", "расписание"),
    BotCommand("serve", "отметиться на служение"),
    BotCommand("users", "пользователи"),
    BotCommand("admins", "админы"),
    BotCommand("blocked", "заблокированные"),
    BotCommand("subscribe", "подписаться на изменения"),
    BotCommand("unsubscribe", "отписаться от изменений"),
    BotCommand("set_preacher", "задать проповедника"),
    BotCommand("comment", "комментарий к собранию"),
    BotCommand("edit", "редактировать расписание"),
    BotCommand("disable", "закрыть отметки"),
    BotCommand("enable", "открыть отметки"),
)

GROUP_COMMANDS = (
    BotCommand("schedule", "расписание"),
)

EMPTY_COMMANDS: tuple[BotCommand, ...] = ()


def commands_for_user(user: Mapping[str, object], root_admin_id: int | None) -> tuple[BotCommand, ...]:
    user_id = int(user["telegram_id"])
    if root_admin_id is not None and user_id == root_admin_id:
        return ADMIN_COMMANDS
    if user.get("status") == "blocked":
        return EMPTY_COMMANDS
    if user.get("status") == "approved" and user.get("app_role") == "admin":
        return ADMIN_COMMANDS
    if user.get("status") == "approved":
        return USER_COMMANDS
    return PRIVATE_DEFAULT_COMMANDS


async def set_base_commands(bot) -> None:
    await _safe_set_my_commands(
        bot,
        PRIVATE_DEFAULT_COMMANDS,
        scope=BotCommandScopeAllPrivateChats(),
        label="private default commands",
    )
    await _safe_set_my_commands(
        bot,
        GROUP_COMMANDS,
        scope=BotCommandScopeAllGroupChats(),
        label="group commands",
    )


async def set_commands_for_user(bot, user: Mapping[str, object], root_admin_id: int | None) -> None:
    user_id = int(user["telegram_id"])
    await _safe_set_my_commands(
        bot,
        commands_for_user(user, root_admin_id),
        scope=BotCommandScopeChat(chat_id=user_id),
        label=f"commands for user {user_id}",
    )


async def sync_known_user_commands(bot, db: Database, root_admin_id: int | None) -> None:
    await set_base_commands(bot)
    users = db.list_users(statuses=("pending", "approved", "blocked"))
    await set_commands_for_users(bot, users, root_admin_id)


async def set_commands_for_users(bot, users: Iterable[Mapping[str, object]], root_admin_id: int | None) -> None:
    for user in users:
        await set_commands_for_user(bot, user, root_admin_id)


async def _safe_set_my_commands(bot, commands: tuple[BotCommand, ...], *, scope, label: str) -> None:
    try:
        await bot.set_my_commands(commands, scope=scope)
    except TelegramError:
        LOGGER.exception("Failed to set %s", label)
