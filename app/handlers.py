from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape
import logging
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from app.commands import set_commands_for_user
from app.config import BotConfig
from app.db import Database, SignupConflictError
from app.docs import START_HELP_TEXT, USER_DOC_TEXT
from app.keyboards import occurrence_keyboard, pager_buttons
from app.schedule import (
    Occurrence,
    find_occurrence,
    format_schedule_text,
    format_short_date,
    format_user,
    format_user_short,
    next_occurrences,
    occurrence_title,
)


LOGGER = logging.getLogger(__name__)
USERS_PAGE_SIZE = 8


@dataclass(frozen=True)
class UserProfile:
    telegram_id: int
    username: str | None
    first_name: str
    last_name: str


class BotHandlers:
    def __init__(self, db: Database, config: BotConfig, root_admin_id: int | None):
        self.db = db
        self.config = config
        self.root_admin_id = root_admin_id

    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_private(update):
            await update.effective_message.reply_text("Регистрация доступна в личном чате с ботом.")
            return

        profile = self._profile_from_update(update)
        if profile is None:
            return

        if self._is_root(profile.telegram_id):
            user = self.db.ensure_root_user(profile.telegram_id, profile.username, profile.first_name, profile.last_name)
            await set_commands_for_user(context.bot, user, self.root_admin_id)
            await update.effective_message.reply_text("Root admin активирован. Можно пользоваться админскими командами.")
            return

        user = self.db.get_user(profile.telegram_id)
        if user and user["status"] == "blocked":
            await update.effective_message.reply_text("Доступ заблокирован.")
            return
        if user and user["status"] == "approved":
            self.db.update_seen_profile(profile.telegram_id, profile.username)
            await update.effective_message.reply_text("Вы уже зарегистрированы. Инструкция доступна по /docs.")
            return
        if user and user["status"] == "pending":
            self.db.update_seen_profile(profile.telegram_id, profile.username)
            await update.effective_message.reply_text("Заявка уже отправлена. Дождитесь одобрения администратора.\n\nИнструкция доступна по /docs.")
            return

        context.user_data["awaiting"] = "registration_name"
        await update.effective_message.reply_text(START_HELP_TEXT)

    async def text_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_private(update):
            return

        awaiting = context.user_data.get("awaiting")
        if awaiting == "registration_name":
            await self._handle_registration_name(update, context)
            return
        if awaiting == "preacher_name":
            await self._handle_preacher_text(update, context)
            return
        if awaiting == "comment_text":
            await self._handle_comment_text(update, context)
            return

        user = self._profile_from_update(update)
        if user and self._is_blocked(user.telegram_id):
            await update.effective_message.reply_text("Доступ заблокирован.")
            return
        await update.effective_message.reply_text("Используйте /start, /docs, /schedule или /serve.")

    async def docs_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_private(update):
            await update.effective_message.reply_text("Инструкция доступна в личном чате с ботом.")
            return

        profile = self._profile_from_update(update)
        if profile and self._is_blocked(profile.telegram_id):
            await update.effective_message.reply_text("Доступ заблокирован.")
            return

        await update.effective_message.reply_text(USER_DOC_TEXT)

    async def schedule_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        profile = self._profile_from_update(update)
        if profile and self._is_blocked(profile.telegram_id):
            await update.effective_message.reply_text("Доступ заблокирован.")
            return

        if self._is_private(update):
            user = await self._require_approved_private(update)
            if user is None:
                return

        occurrences = next_occurrences(self.config)
        signups = self.db.get_signups(occurrences)
        preachers = self.db.get_preachers(occurrences)
        comments = self.db.get_comments(occurrences)
        await update.effective_message.reply_html(format_schedule_text(occurrences, signups, preachers, comments))

    async def serve_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = await self._require_approved_private(update)
        if user is None:
            return

        occurrences = self._active_occurrences(next_occurrences(self.config))
        if not occurrences:
            await update.effective_message.reply_text("Нет доступных собраний для отметок.")
            return
        preachers = self.db.get_preachers(occurrences)
        await update.effective_message.reply_text(
            "Выберите собрание:",
            reply_markup=occurrence_keyboard(occurrences, "s:o", preachers, group_by_week=True),
        )

    async def serve_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()

        user = await self._require_approved_callback(update)
        if user is None:
            return

        parts = query.data.split(":")
        action = parts[1] if len(parts) > 1 else ""

        if action == "o" and len(parts) == 4:
            occurrence = find_occurrence(self.config, parts[2], parts[3])
            if occurrence is None:
                await query.edit_message_text("Собрание не найдено. Откройте /serve заново.")
                return
            if self.db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key):
                await query.edit_message_text("Отметки на это собрание закрыты.")
                return
            await self._show_serve_roles(query, occurrence, int(user["telegram_id"]))
            return

        if action == "r" and len(parts) == 5:
            occurrence = find_occurrence(self.config, parts[2], parts[3])
            if occurrence is None:
                await query.edit_message_text("Собрание не найдено. Откройте /serve заново.")
                return
            if self.db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key):
                await query.edit_message_text("Отметки на это собрание закрыты.")
                return
            role_index = int(parts[4])
            if role_index < 0 or role_index >= len(occurrence.service.roles):
                await query.edit_message_text("Роль не найдена. Откройте /serve заново.")
                return
            if not self._can_change_occurrence(occurrence):
                await query.edit_message_text("Это собрание уже нельзя изменить.")
                return
            role = occurrence.service.roles[role_index]
            try:
                self.db.assign_signup(occurrence.date_key, occurrence.service_key, role, int(user["telegram_id"]))
            except SignupConflictError:
                await query.answer("Эта роль уже занята.", show_alert=True)
                await query.edit_message_text("Эта роль уже занята. Откройте /serve заново.")
            else:
                await self._notify_schedule_change(
                    context,
                    f"{format_user(user)} отметил(ся) на {role}: {self._plain_occurrence_title(occurrence)}",
                )
                await query.edit_message_text(f"Готово: {role} на {self._plain_occurrence_title(occurrence)}.")
            return

        if action == "u" and len(parts) == 4:
            occurrence = find_occurrence(self.config, parts[2], parts[3])
            if occurrence is None:
                await query.edit_message_text("Собрание не найдено. Откройте /serve заново.")
                return
            if self.db.is_occurrence_disabled(occurrence.date_key, occurrence.service_key):
                await query.edit_message_text("Отметки на это собрание закрыты.")
                return
            if not self._can_change_occurrence(occurrence):
                await query.edit_message_text("Это собрание уже нельзя изменить.")
                return
            removed = self.db.remove_signup_by_user(occurrence.date_key, occurrence.service_key, int(user["telegram_id"]))
            if removed:
                await self._notify_schedule_change(
                    context,
                    f"{format_user(user)} снял(а) отметку: {self._plain_occurrence_title(occurrence)}",
                )
                await query.edit_message_text(f"Отметка снята: {self._plain_occurrence_title(occurrence)}.")
            else:
                await query.edit_message_text("Активной отметки не найдено. Откройте /serve заново.")
            return

    async def users_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        await self._send_user_list(update, "users", 0)

    async def admins_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        await self._send_user_list(update, "admins", 0)

    async def blocked_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        await self._send_user_list(update, "blocked", 0)

    async def user_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if await self._require_admin_callback(update) is None:
            return

        parts = query.data.split(":")
        if len(parts) < 3:
            return
        action = parts[1]

        if action == "l" and len(parts) == 4:
            await self._edit_user_list(query, parts[2], int(parts[3]))
            return

        if action == "d" and len(parts) == 5:
            await self._edit_user_detail(query, parts[2], int(parts[3]), int(parts[4]))
            return

        if action == "act" and len(parts) == 6:
            await self._handle_user_action(query, context, parts[2], parts[3], int(parts[4]), int(parts[5]))
            return

    async def subscribe_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self._is_private(update):
            user = await self._require_admin_private(update)
            if user is None:
                return
            self.db.add_subscription(int(user["telegram_id"]))
            await update.effective_message.reply_text("Подписка на изменения расписания включена.")
            return

        if not self._is_group(update) or not self._is_bot_admin(update):
            return

        chat = update.effective_chat
        self.db.add_group_subscription(int(chat.id), chat.type, chat.title)
        await update.effective_message.reply_text("Ок, чат подписан.")

    async def unsubscribe_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self._is_private(update):
            user = await self._require_admin_private(update)
            if user is None:
                return
            self.db.remove_subscription(int(user["telegram_id"]))
            await update.effective_message.reply_text("Подписка отключена.")
            return

        if not self._is_group(update) or not self._is_bot_admin(update):
            return

        self.db.remove_group_subscription(int(update.effective_chat.id))
        await update.effective_message.reply_text("Ок, чат отписан.")

    async def disable_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        occurrences = self._active_occurrences(next_occurrences(self.config))
        if not occurrences:
            await update.effective_message.reply_text("Нет активных ближайших собраний.")
            return
        preachers = self.db.get_preachers(occurrences)
        await update.effective_message.reply_text(
            "Выберите собрание, чтобы закрыть отметки:",
            reply_markup=occurrence_keyboard(occurrences, "occ:d", preachers, group_by_week=True),
        )

    async def enable_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        occurrences = self._disabled_occurrences(next_occurrences(self.config))
        if not occurrences:
            await update.effective_message.reply_text("Нет закрытых ближайших собраний.")
            return
        preachers = self.db.get_preachers(occurrences)
        await update.effective_message.reply_text(
            "Выберите собрание, чтобы открыть отметки:",
            reply_markup=occurrence_keyboard(occurrences, "occ:e", preachers, group_by_week=True),
        )

    async def occurrence_status_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if await self._require_admin_callback(update) is None:
            return

        parts = query.data.split(":")
        if len(parts) != 4:
            return
        action = parts[1]
        occurrence = find_occurrence(self.config, parts[2], parts[3])
        if occurrence is None:
            await query.edit_message_text("Собрание не найдено. Откройте команду заново.")
            return

        if action == "d":
            self.db.disable_occurrence(occurrence.date_key, occurrence.service_key)
            await query.edit_message_text(f"Ок, отметки закрыты: {self._plain_occurrence_title(occurrence)}.")
            return
        if action == "e":
            self.db.enable_occurrence(occurrence.date_key, occurrence.service_key)
            await query.edit_message_text(f"Ок, отметки открыты: {self._plain_occurrence_title(occurrence)}.")
            return

    async def set_preacher_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        occurrences = next_occurrences(self.config)
        preachers = self.db.get_preachers(occurrences)
        await update.effective_message.reply_text(
            "Выберите собрание для проповедника:",
            reply_markup=occurrence_keyboard(occurrences, "pre:s", preachers, group_by_week=True),
        )

    async def preacher_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if await self._require_admin_callback(update) is None:
            return

        parts = query.data.split(":")
        if len(parts) != 4:
            return
        occurrence = find_occurrence(self.config, parts[2], parts[3])
        if occurrence is None:
            await query.edit_message_text("Собрание не найдено. Откройте /set_preacher заново.")
            return

        context.user_data["awaiting"] = "preacher_name"
        context.user_data["preacher_target"] = (occurrence.date_key, occurrence.service_key)
        await query.edit_message_text(
            f"Введите имя проповедника для {self._plain_occurrence_title(occurrence)}.\n"
            "Отправьте - чтобы очистить."
        )

    async def comment_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        occurrences = next_occurrences(self.config)
        preachers = self.db.get_preachers(occurrences)
        await update.effective_message.reply_text(
            "Выберите собрание для комментария:",
            reply_markup=occurrence_keyboard(occurrences, "com:s", preachers, group_by_week=True),
        )

    async def comment_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if await self._require_admin_callback(update) is None:
            return

        parts = query.data.split(":")
        if len(parts) != 4:
            return
        occurrence = find_occurrence(self.config, parts[2], parts[3])
        if occurrence is None:
            await query.edit_message_text("Собрание не найдено. Откройте /comment заново.")
            return

        context.user_data["awaiting"] = "comment_text"
        context.user_data["comment_target"] = (occurrence.date_key, occurrence.service_key)
        current = self.db.get_comment(occurrence.date_key, occurrence.service_key)
        text = f"Введите комментарий для {self._plain_occurrence_title(occurrence)}.\nОтправьте - чтобы очистить."
        if current:
            text = f"{text}\n\nТекущий комментарий:\n{current}"
        await query.edit_message_text(text)

    async def edit_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._require_admin_private(update) is None:
            return
        occurrences = next_occurrences(self.config)
        preachers = self.db.get_preachers(occurrences)
        await update.effective_message.reply_text(
            "Выберите собрание для редактирования:",
            reply_markup=occurrence_keyboard(occurrences, "ed:o", preachers, group_by_week=True),
        )

    async def edit_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if await self._require_admin_callback(update) is None:
            return

        parts = query.data.split(":")
        if len(parts) < 2:
            return
        action = parts[1]

        if action == "o" and len(parts) == 4:
            occurrence = find_occurrence(self.config, parts[2], parts[3])
            if occurrence is None:
                await query.edit_message_text("Собрание не найдено. Откройте /edit заново.")
                return
            await self._show_edit_roles(query, occurrence)
            return

        if action in {"r", "p", "a", "c"} and len(parts) >= 5:
            occurrence = find_occurrence(self.config, parts[2], parts[3])
            if occurrence is None:
                await query.edit_message_text("Собрание не найдено. Откройте /edit заново.")
                return
            role_index = int(parts[4])
            if role_index < 0 or role_index >= len(occurrence.service.roles):
                await query.edit_message_text("Роль не найдена. Откройте /edit заново.")
                return
            role = occurrence.service.roles[role_index]

            if action == "r":
                await self._show_edit_users(query, occurrence, role_index, 0)
                return
            if action == "p" and len(parts) == 6:
                await self._show_edit_users(query, occurrence, role_index, int(parts[5]))
                return
            if action == "c":
                self.db.admin_clear_signup(occurrence.date_key, occurrence.service_key, role)
                await self._notify_schedule_change(
                    context,
                    f"Админ очистил роль {role}: {self._plain_occurrence_title(occurrence)}",
                )
                await query.edit_message_text("Отметка удалена.")
                return
            if action == "a" and len(parts) == 6:
                target_id = int(parts[5])
                target = self.db.get_user(target_id)
                if not target or target["status"] != "approved":
                    await query.edit_message_text("Пользователь недоступен для назначения.")
                    return
                self.db.admin_assign_signup(occurrence.date_key, occurrence.service_key, role, target_id)
                await self._notify_schedule_change(
                    context,
                    f"Админ назначил {format_user(target)} на {role}: {self._plain_occurrence_title(occurrence)}",
                )
                await query.edit_message_text(f"Назначено: {format_user(target)} на {role}.")
                return

    async def approval_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if await self._require_admin_callback(update) is None:
            return

        parts = query.data.split(":")
        if len(parts) != 3:
            return
        action = parts[1]
        target_id = int(parts[2])
        target = self.db.get_user(target_id)
        if not target:
            await query.edit_message_text("Заявка не найдена.")
            return

        if action == "a":
            if target["status"] == "pending":
                target = self.db.approve_user(target_id) or target
                await self._notify_user_approved(context, target)
            await set_commands_for_user(context.bot, target, self.root_admin_id)
            text = approval_done_text(target, "одобрен")
        elif action == "b":
            target = self.db.block_user(target_id) or target
            await set_commands_for_user(context.bot, target, self.root_admin_id)
            text = approval_done_text(target, "заблокирован")
        else:
            return

        await self._edit_approval_messages(context, target_id, text)

    async def noop_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.callback_query:
            await update.callback_query.answer("Недоступно", show_alert=False)

    async def _handle_registration_name(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        profile = self._profile_from_update(update)
        if profile is None:
            return
        if self._is_blocked(profile.telegram_id):
            context.user_data.pop("awaiting", None)
            await update.effective_message.reply_text("Доступ заблокирован.")
            return

        parts = (update.effective_message.text or "").strip().split()
        if len(parts) < 2:
            await update.effective_message.reply_text("Нужно ввести имя и фамилию, например: Иван Петров.")
            return

        first_name = parts[0]
        last_name = " ".join(parts[1:])
        user = self.db.create_pending_user(profile.telegram_id, profile.username, first_name, last_name)
        context.user_data.pop("awaiting", None)
        await update.effective_message.reply_text("Заявка отправлена администраторам. Дождитесь одобрения.")
        await self._notify_admins_about_registration(context, user)

    async def _handle_preacher_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = await self._require_admin_private(update)
        if user is None:
            return
        target = context.user_data.get("preacher_target")
        if not target:
            context.user_data.pop("awaiting", None)
            await update.effective_message.reply_text("Не вижу выбранного собрания. Запустите /set_preacher заново.")
            return

        name = (update.effective_message.text or "").strip()
        if not name:
            await update.effective_message.reply_text("Введите имя проповедника или - чтобы очистить.")
            return

        service_date, service_key = target
        occurrence = find_occurrence(self.config, service_date, service_key)
        if occurrence is None:
            context.user_data.pop("awaiting", None)
            context.user_data.pop("preacher_target", None)
            await update.effective_message.reply_text("Собрание больше не найдено в конфиге.")
            return

        preacher = None if name == "-" else name
        self.db.set_preacher(service_date, service_key, preacher)
        context.user_data.pop("awaiting", None)
        context.user_data.pop("preacher_target", None)
        if preacher:
            message = f"Проповедник установлен: {preacher} для {self._plain_occurrence_title(occurrence)}"
        else:
            message = f"Проповедник очищен для {self._plain_occurrence_title(occurrence)}"
        await update.effective_message.reply_text(message)
        await self._notify_schedule_change(context, message)

    async def _handle_comment_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = await self._require_admin_private(update)
        if user is None:
            return
        target = context.user_data.get("comment_target")
        if not target:
            context.user_data.pop("awaiting", None)
            await update.effective_message.reply_text("Не вижу выбранного собрания. Запустите /comment заново.")
            return

        text = update.effective_message.text
        if text is None:
            await update.effective_message.reply_text("Введите комментарий или - чтобы очистить.")
            return

        comment_text = text.strip()
        if not comment_text:
            await update.effective_message.reply_text("Введите комментарий или - чтобы очистить.")
            return

        service_date, service_key = target
        occurrence = find_occurrence(self.config, service_date, service_key)
        if occurrence is None:
            context.user_data.pop("awaiting", None)
            context.user_data.pop("comment_target", None)
            await update.effective_message.reply_text("Собрание больше не найдено в конфиге.")
            return

        comment = None if comment_text == "-" else comment_text
        self.db.set_comment(service_date, service_key, comment)
        context.user_data.pop("awaiting", None)
        context.user_data.pop("comment_target", None)
        if comment:
            message = f"Комментарий установлен для {self._plain_occurrence_title(occurrence)}."
        else:
            message = f"Комментарий удален для {self._plain_occurrence_title(occurrence)}."
        await update.effective_message.reply_text(message)

    async def _notify_admins_about_registration(self, context: ContextTypes.DEFAULT_TYPE, user: dict) -> None:
        text = (
            "Новая заявка на регистрацию:\n"
            f"{escape(format_user(user))}\n"
            f"id: <code>{user['telegram_id']}</code>"
        )
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Одобрить", callback_data=f"reg:a:{user['telegram_id']}"),
                    InlineKeyboardButton("Заблокировать", callback_data=f"reg:b:{user['telegram_id']}"),
                ]
            ]
        )
        for admin_id in self.db.list_admin_ids(self.root_admin_id):
            if admin_id == int(user["telegram_id"]):
                continue
            try:
                sent = await context.bot.send_message(admin_id, text, parse_mode="HTML", reply_markup=keyboard)
            except TelegramError:
                LOGGER.exception("Failed to send approval request to admin %s", admin_id)
                continue
            self.db.add_approval_message(int(user["telegram_id"]), admin_id, sent.chat_id, sent.message_id)

    async def _edit_approval_messages(self, context: ContextTypes.DEFAULT_TYPE, pending_user_id: int, text: str) -> None:
        messages = self.db.list_approval_messages(pending_user_id)
        for message in messages:
            try:
                await context.bot.edit_message_text(
                    text,
                    chat_id=message["chat_id"],
                    message_id=message["message_id"],
                    parse_mode="HTML",
                )
            except TelegramError:
                LOGGER.exception("Failed to edit approval message %s", message)
        self.db.clear_approval_messages(pending_user_id)

    async def _show_serve_roles(self, query: Any, occurrence: Occurrence, current_user_id: int) -> None:
        signups = self.db.get_signups_for_occurrence(occurrence.date_key, occurrence.service_key)
        rows: list[list[InlineKeyboardButton]] = []
        own_signup = None
        for role in occurrence.service.roles:
            user = signups.get(role)
            if user and int(user["telegram_id"]) == current_user_id:
                own_signup = role
                break

        for index, role in enumerate(occurrence.service.roles):
            user = signups.get(role)
            if user and int(user["telegram_id"]) == current_user_id:
                rows.append([InlineKeyboardButton(f"✓ {role}: снять отметку", callback_data=f"s:u:{occurrence.date_key}:{occurrence.service_key}")])
            elif user:
                rows.append([InlineKeyboardButton(f"{role}: {format_user_short(user)}", callback_data="noop")])
            else:
                prefix = "↪ " if own_signup else ""
                rows.append([InlineKeyboardButton(f"{prefix}{role}: свободно", callback_data=f"s:r:{occurrence.date_key}:{occurrence.service_key}:{index}")])

        await query.edit_message_text(
            f"{self._plain_occurrence_title(occurrence)}\nВыберите роль:",
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def _send_user_list(self, update: Update, kind: str, page: int) -> None:
        text, keyboard = self._build_user_list(kind, page)
        await update.effective_message.reply_text(text, reply_markup=keyboard)

    async def _edit_user_list(self, query: Any, kind: str, page: int) -> None:
        text, keyboard = self._build_user_list(kind, page)
        await query.edit_message_text(text, reply_markup=keyboard)

    def _build_user_list(self, kind: str, page: int) -> tuple[str, InlineKeyboardMarkup | None]:
        users = self._users_for_kind(kind)
        title = {"users": "Пользователи", "admins": "Админы", "blocked": "Заблокированные"}.get(kind, "Пользователи")
        if not users:
            return f"{title}: список пуст.", None

        start = page * USERS_PAGE_SIZE
        chunk = users[start : start + USERS_PAGE_SIZE]
        rows: list[list[InlineKeyboardButton]] = []
        for user in chunk:
            label = self._user_button_label(user)
            rows.append([InlineKeyboardButton(label, callback_data=f"u:d:{kind}:{user['telegram_id']}:{page}")])

        pager = pager_buttons(f"u:l:{kind}", page, start + USERS_PAGE_SIZE < len(users))
        if pager:
            rows.append(pager)
        return title, InlineKeyboardMarkup(rows)

    async def _edit_user_detail(self, query: Any, kind: str, user_id: int, page: int) -> None:
        user = self.db.get_user(user_id)
        if not user:
            await query.edit_message_text("Пользователь не найден.")
            return
        text, keyboard = self._build_user_detail(kind, user, page)
        await query.edit_message_text(text, reply_markup=keyboard)

    def _build_user_detail(self, kind: str, user: dict, page: int) -> tuple[str, InlineKeyboardMarkup]:
        is_root = self._is_root(int(user["telegram_id"]))
        lines = [
            format_user(user),
            f"id: {user['telegram_id']}",
            f"статус: {user['status']}",
            f"роль: {'root admin' if is_root else user['app_role']}",
        ]
        rows: list[list[InlineKeyboardButton]] = []
        if is_root:
            rows.append([InlineKeyboardButton("Root admin неизменяем", callback_data="noop")])
        elif user["status"] == "blocked":
            rows.append([InlineKeyboardButton("Разблокировать", callback_data=f"u:act:unblock:{kind}:{user['telegram_id']}:{page}")])
        else:
            if user["status"] == "pending":
                rows.append([InlineKeyboardButton("Одобрить", callback_data=f"u:act:approve:{kind}:{user['telegram_id']}:{page}")])
            if user["status"] == "approved" and user["app_role"] == "admin":
                rows.append([InlineKeyboardButton("Убрать админа", callback_data=f"u:act:remove_admin:{kind}:{user['telegram_id']}:{page}")])
            elif user["status"] == "approved":
                rows.append([InlineKeyboardButton("Сделать админом", callback_data=f"u:act:make_admin:{kind}:{user['telegram_id']}:{page}")])
            rows.append([InlineKeyboardButton("Заблокировать", callback_data=f"u:act:block:{kind}:{user['telegram_id']}:{page}")])
        rows.append([InlineKeyboardButton("Назад", callback_data=f"u:l:{kind}:{page}")])
        return "\n".join(lines), InlineKeyboardMarkup(rows)

    async def _handle_user_action(self, query: Any, context: ContextTypes.DEFAULT_TYPE, action: str, kind: str, user_id: int, page: int) -> None:
        if self._is_root(user_id) and action in {"block", "remove_admin"}:
            await query.edit_message_text("Root admin нельзя заблокировать или разжаловать.")
            return
        if action == "approve":
            before = self.db.get_user(user_id)
            self.db.approve_user(user_id)
            if before and before["status"] == "pending":
                approved_user = self.db.get_user(user_id)
                if approved_user:
                    await self._notify_user_approved(context, approved_user)
        elif action == "make_admin":
            self.db.set_admin(user_id, True)
        elif action == "remove_admin":
            self.db.set_admin(user_id, False)
        elif action == "block":
            self.db.block_user(user_id)
        elif action == "unblock":
            self.db.unblock_user(user_id)
        else:
            return

        user = self.db.get_user(user_id)
        if not user:
            await query.edit_message_text("Пользователь не найден.")
            return
        await set_commands_for_user(context.bot, user, self.root_admin_id)
        text, keyboard = self._build_user_detail(kind, user, page)
        await query.edit_message_text(text, reply_markup=keyboard)

    async def _show_edit_roles(self, query: Any, occurrence: Occurrence) -> None:
        signups = self.db.get_signups_for_occurrence(occurrence.date_key, occurrence.service_key)
        rows = []
        for index, role in enumerate(occurrence.service.roles):
            current = signups.get(role)
            label = f"{role}: {format_user_short(current)}" if current else f"{role}: свободно"
            rows.append([InlineKeyboardButton(label, callback_data=f"ed:r:{occurrence.date_key}:{occurrence.service_key}:{index}")])
        await query.edit_message_text(
            f"{self._plain_occurrence_title(occurrence)}\nВыберите роль:",
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def _show_edit_users(self, query: Any, occurrence: Occurrence, role_index: int, page: int) -> None:
        users = self.db.list_approved_users()
        role = occurrence.service.roles[role_index]
        start = page * USERS_PAGE_SIZE
        chunk = users[start : start + USERS_PAGE_SIZE]
        rows: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton("Очистить роль", callback_data=f"ed:c:{occurrence.date_key}:{occurrence.service_key}:{role_index}")]
        ]
        for user in chunk:
            rows.append(
                [
                    InlineKeyboardButton(
                        format_user(user),
                        callback_data=f"ed:a:{occurrence.date_key}:{occurrence.service_key}:{role_index}:{user['telegram_id']}",
                    )
                ]
            )
        pager = pager_buttons(f"ed:p:{occurrence.date_key}:{occurrence.service_key}:{role_index}", page, start + USERS_PAGE_SIZE < len(users))
        if pager:
            rows.append(pager)
        await query.edit_message_text(
            f"{self._plain_occurrence_title(occurrence)}\n{role}: выберите пользователя",
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def _notify_schedule_change(self, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
        for user_id in self.db.list_subscribers():
            try:
                await context.bot.send_message(user_id, text)
            except TelegramError:
                LOGGER.exception("Failed to send schedule notification to %s", user_id)
        for chat_id in self.db.list_group_subscribers():
            try:
                await context.bot.send_message(chat_id, text)
            except TelegramError:
                LOGGER.exception("Failed to send schedule notification to group %s", chat_id)

    async def _notify_user_approved(self, context: ContextTypes.DEFAULT_TYPE, user: dict) -> None:
        try:
            await context.bot.send_message(int(user["telegram_id"]), "Ваша заявка одобрена. Теперь можно пользоваться /docs, /schedule и /serve.")
        except TelegramError:
            LOGGER.exception("Failed to send approval notification to user %s", user["telegram_id"])

    async def _require_approved_private(self, update: Update) -> dict | None:
        if not self._is_private(update):
            await update.effective_message.reply_text("Эта команда доступна в личном чате с ботом.")
            return None
        profile = self._profile_from_update(update)
        if profile is None:
            return None
        return await self._require_approved_user(update, profile)

    async def _require_admin_private(self, update: Update) -> dict | None:
        user = await self._require_approved_private(update)
        if user is None:
            return None
        if not self.db.is_admin(int(user["telegram_id"]), self.root_admin_id):
            await update.effective_message.reply_text("Команда доступна только администраторам.")
            return None
        return user

    async def _require_approved_callback(self, update: Update) -> dict | None:
        profile = self._profile_from_update(update)
        if profile is None:
            return None
        return await self._require_approved_user(update, profile, callback=True)

    async def _require_admin_callback(self, update: Update) -> dict | None:
        user = await self._require_approved_callback(update)
        if user is None:
            return None
        if not self.db.is_admin(int(user["telegram_id"]), self.root_admin_id):
            if update.callback_query:
                await update.callback_query.edit_message_text("Команда доступна только администраторам.")
            return None
        return user

    async def _require_approved_user(self, update: Update, profile: UserProfile, callback: bool = False) -> dict | None:
        if self._is_root(profile.telegram_id):
            return self.db.ensure_root_user(profile.telegram_id, profile.username, profile.first_name, profile.last_name)

        user = self.db.get_user(profile.telegram_id)
        if user:
            self.db.update_seen_profile(profile.telegram_id, profile.username)
        message = update.callback_query if callback else update.effective_message

        if user and user["status"] == "blocked":
            await message.reply_text("Доступ заблокирован.") if not callback else await message.edit_message_text("Доступ заблокирован.")
            return None
        if not user:
            await message.reply_text("Сначала зарегистрируйтесь через /start.") if not callback else await message.edit_message_text("Сначала зарегистрируйтесь через /start.")
            return None
        if user["status"] == "pending":
            await message.reply_text("Заявка ожидает одобрения администратора.") if not callback else await message.edit_message_text("Заявка ожидает одобрения администратора.")
            return None
        return user

    def _users_for_kind(self, kind: str) -> list[dict]:
        if kind == "admins":
            users = self.db.list_users(admin_only=True)
            if self.root_admin_id is not None and all(int(row["telegram_id"]) != self.root_admin_id for row in users):
                root = self.db.get_user(self.root_admin_id)
                if root:
                    users.insert(0, root)
            return users
        if kind == "blocked":
            return self.db.list_users(statuses=("blocked",))
        return self.db.list_users(statuses=("pending", "approved"))

    def _user_button_label(self, user: dict) -> str:
        tags = []
        if self._is_root(int(user["telegram_id"])):
            tags.append("root")
        elif user["app_role"] == "admin":
            tags.append("admin")
        if user["status"] != "approved":
            tags.append(user["status"])
        suffix = f" ({', '.join(tags)})" if tags else ""
        return f"{format_user_short(user)}{suffix}"

    def _profile_from_update(self, update: Update) -> UserProfile | None:
        tg_user = update.effective_user
        if tg_user is None:
            return None
        return UserProfile(
            telegram_id=int(tg_user.id),
            username=tg_user.username,
            first_name=tg_user.first_name or "",
            last_name=tg_user.last_name or "",
        )

    def _is_private(self, update: Update) -> bool:
        return bool(update.effective_chat and update.effective_chat.type == "private")

    def _is_group(self, update: Update) -> bool:
        return bool(update.effective_chat and update.effective_chat.type in {"group", "supergroup"})

    def _is_bot_admin(self, update: Update) -> bool:
        profile = self._profile_from_update(update)
        return bool(profile and self.db.is_admin(profile.telegram_id, self.root_admin_id))

    def _is_root(self, user_id: int) -> bool:
        return self.root_admin_id is not None and user_id == self.root_admin_id

    def _is_blocked(self, user_id: int) -> bool:
        user = self.db.get_user(user_id)
        return bool(user and user["status"] == "blocked" and not self._is_root(user_id))

    def _active_occurrences(self, occurrences: list[Occurrence]) -> list[Occurrence]:
        disabled = self.db.list_disabled_occurrence_keys(occurrences)
        return [occ for occ in occurrences if (occ.date_key, occ.service_key) not in disabled]

    def _disabled_occurrences(self, occurrences: list[Occurrence]) -> list[Occurrence]:
        disabled = self.db.list_disabled_occurrence_keys(occurrences)
        return [occ for occ in occurrences if (occ.date_key, occ.service_key) in disabled]

    def _can_change_occurrence(self, occurrence: Occurrence) -> bool:
        today = datetime.now(self.config.tzinfo).date()
        return occurrence.service_date >= today

    def _plain_occurrence_title(self, occurrence: Occurrence) -> str:
        preacher = self.db.get_preacher(occurrence.date_key, occurrence.service_key)
        return f"{format_short_date(occurrence.service_date)} {occurrence_title(occurrence, preacher)}"


def approval_done_text(user: dict, status_text: str) -> str:
    return f"Пользователь {status_text}: {escape(format_user(user))}"
