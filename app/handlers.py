from __future__ import annotations

from datetime import datetime
import re

from telegram import Bot, ChatMember, Message, MessageEntity, Update, User
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from app.ai import AITunnel, Intent, InterpretationError
from app.config import BotConfig
from app.db import Database, SignupConflictError, UNCONNECTED_SCHEDULE
from app.schedule import Occurrence, format_russian_date, format_schedule_text, next_occurrences


HELP = "Спросите «Кто служит в воскресенье?» или напишите «Запиши меня помощником на воскресенье»."
PRIVATE_GROUP_ONLY = "Я работаю только в групповом чате собрания."
CLARIFY = "Уточните запрос. Для отметки укажите собрание, роль при записи и участника, если меняете чужую отметку."
GRANT_REQUEST = re.compile(
    r"(?:сделай|назначь)\s+(?:(?P<username>@[a-z0-9_]+)\s+)?админ(?:ом|истратором)",
    re.IGNORECASE,
)


class RequestError(ValueError):
    pass


class BotHandlers:
    def __init__(self, config: BotConfig, db: Database, ai: AITunnel):
        self.config = config
        self.db = db
        self.ai = ai

    async def bot_membership(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        change = update.my_chat_member
        if change is None or change.chat.type not in {"group", "supergroup"}:
            return
        if _is_member(change.new_chat_member) and not _is_member(change.old_chat_member):
            self.db.connect_chat(change.chat.id)

    async def group_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.message
        if message is None or message.chat.type not in {"group", "supergroup"}:
            return
        if message.migrate_to_chat_id is not None:
            self.db.migrate_chat(message.chat_id, message.migrate_to_chat_id)
            return
        if message.migrate_from_chat_id is not None:
            self.db.migrate_chat(message.migrate_from_chat_id, message.chat_id)
            return
        connected_chat = self.db.connected_chat_id()
        if connected_chat is not None and message.chat_id != connected_chat:
            return
        actor = message.from_user
        if actor is None or actor.is_bot or message.sender_chat is not None:
            return
        if connected_chat == message.chat_id:
            self.db.remember(message.chat_id, actor)
        if not message.text or message.text.startswith("/") or message.forward_origin is not None:
            return

        bot_tag = f"@{context.bot.username}".casefold()
        mentions = {text.casefold() for text in message.parse_entities([MessageEntity.MENTION]).values()}
        replied = message.reply_to_message
        replied_to_bot = replied and replied.from_user and replied.from_user.id == context.bot.id
        if bot_tag not in mentions and not replied_to_bot:
            return
        if connected_chat is None:
            if actor.id != self.config.root_admin_id or not self.db.connect_chat(message.chat_id):
                return
            self.db.remember(message.chat_id, actor)

        reply_user = None
        if replied and replied.chat_id == message.chat_id and replied.sender_chat is None and replied.forward_origin is None:
            if replied.from_user and not replied.from_user.is_bot:
                reply_user = replied.from_user

        await self._handle_request(message, message.chat_id, mentions, reply_user)

    async def private_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.message
        if message is None or message.chat.type != "private" or message.sender_chat is not None:
            return
        actor = message.from_user
        if actor is None or actor.is_bot or message.chat_id != actor.id:
            return
        if not message.text or message.forward_origin is not None:
            return

        chat_id = self.db.connected_chat_id() or UNCONNECTED_SCHEDULE
        try:
            is_admin = await self._is_admin(context.bot, chat_id, actor, verify_membership=True)
        except RequestError:
            return
        if not is_admin:
            await message.reply_text(PRIVATE_GROUP_ONLY, do_quote=True)
            return
        if message.text.startswith("/"):
            return

        self.db.remember(chat_id, actor)
        mentions = {text.casefold() for text in message.parse_entities([MessageEntity.MENTION]).values()}
        await self._handle_request(message, chat_id, mentions, None, verified_admin=True)

    async def _handle_request(
        self,
        message: Message,
        chat_id: int,
        mentions: set[str],
        reply_user: User | None,
        *,
        verified_admin: bool = False,
    ) -> None:
        actor = message.from_user
        assert actor is not None and message.text is not None
        bot = message.get_bot()
        bot_tag = f"@{bot.username}".casefold()
        mentions.discard(bot_tag)
        text = re.sub(rf"(?<![\w@]){re.escape(bot_tag)}\b", "", message.text, flags=re.IGNORECASE)
        text = text.strip(" \t\r\n,:")
        if not text:
            await message.reply_text(HELP, do_quote=True)
            return

        try:
            grant = GRANT_REQUEST.fullmatch(text.rstrip(".!").strip())
            if grant:
                if not verified_admin:
                    await self._require_admin(bot, chat_id, actor)
                target = grant["username"] or "reply"
                member = await self._member(bot, chat_id, target, mentions, reply_user)
                self.db.grant_admin(chat_id, member.id)
                await message.reply_text(f"У {_person(member)} теперь есть права администратора бота.", do_quote=True)
                return

            today = datetime.now(self.config.tzinfo).date()
            occurrences = next_occurrences(self.config, today)
            intent = await self.ai.interpret(text, today, occurrences, reply_user is not None)
            await self._apply_intent(
                message, chat_id, text, mentions, reply_user, occurrences, intent, verified_admin=verified_admin,
            )
        except RequestError as error:
            await message.reply_text(str(error), do_quote=True)
        except InterpretationError:
            await message.reply_text("Не удалось разобрать запрос. Попробуйте сформулировать его ещё раз.", do_quote=True)

    async def _apply_intent(
        self,
        message: Message,
        chat_id: int,
        text: str,
        mentions: set[str],
        reply_user: User | None,
        occurrences: list[Occurrence],
        intent: Intent,
        *,
        verified_admin: bool,
    ) -> None:
        actor = message.from_user
        assert actor is not None
        bot = message.get_bot()
        if intent.action == "help":
            await message.reply_text(HELP, do_quote=True)
            return
        if intent.action == "clarify" or any(index > len(occurrences) for index in intent.events):
            raise RequestError(CLARIFY)

        selected = [occurrences[index - 1] for index in intent.events]
        if intent.action == "schedule":
            selected = selected or occurrences
            signups, preachers = self.db.snapshot(chat_id, selected)
            await _reply_schedule(message, format_schedule_text(selected, signups, preachers))
            return

        if len(selected) != 1:
            raise RequestError("Уточните дату и название одного собрания.")
        occurrence = selected[0]
        title = f"{format_russian_date(occurrence.service_date)}, {occurrence.service.name}"

        if intent.action in {"set_preacher", "clear_preacher"}:
            if not verified_admin:
                await self._require_admin(bot, chat_id, actor)
            self._require_current(occurrence)
            name = (intent.preacher or "").strip() if intent.action == "set_preacher" else None
            if intent.action == "set_preacher":
                if not name or len(name.splitlines()) != 1 or name.casefold() not in text.casefold():
                    raise RequestError("Напишите имя проповедника в запросе.")
            self.db.set_preacher(chat_id, occurrence, name)
            result = f"Проповедник на собрании {title} — {name}." if name else f"Имя проповедника на собрании {title} убрано."
            await message.reply_text(result, do_quote=True)
            return

        if intent.action not in {"signup", "cancel"} or not intent.target:
            raise RequestError(CLARIFY)
        if intent.target == "self":
            if mentions:
                raise RequestError("Уточните, чью отметку нужно изменить.")
            member = actor
        else:
            if not verified_admin:
                await self._require_admin(bot, chat_id, actor)
            member = await self._member(
                bot, chat_id, intent.target, mentions, reply_user, allow_left=intent.action == "cancel",
            )

        self._require_current(occurrence)
        role = None
        if intent.role is not None:
            role = next((role for role in occurrence.service.roles if role.casefold() == intent.role.casefold()), None)
            if role is None:
                roles = ", ".join(occurrence.service.roles)
                raise RequestError(f"Укажите одну из ролей на собрании {title}. Доступны {roles}.")

        if intent.action == "cancel":
            if self.db.remove_signup(chat_id, occurrence, member.id, role):
                result = f"Отметка участника {_person(member)} на собрании {title} снята."
            else:
                result = f"Подходящей отметки участника {_person(member)} на собрании {title} нет."
        else:
            if role is None:
                raise RequestError(f"Укажите роль на собрании {title}.")
            try:
                changed = self.db.assign_signup(chat_id, occurrence, role, member.id)
            except SignupConflictError:
                raise RequestError(f"Роль «{role}» на собрании {title} уже занята.") from None
            if changed:
                result = f"Записал {_person(member)} на роль «{role}» на собрании {title}."
            else:
                result = f"Участник {_person(member)} уже записан на роль «{role}» на собрании {title}."
        await message.reply_text(result, do_quote=True)

    async def _require_admin(self, bot: Bot, chat_id: int, actor: User) -> None:
        if not await self._is_admin(bot, chat_id, actor):
            raise RequestError("Это действие доступно админам бота. Вы можете менять свои отметки.")

    async def _is_admin(self, bot: Bot, chat_id: int, actor: User, *, verify_membership: bool = False) -> bool:
        if actor.id == self.config.root_admin_id:
            return True
        if chat_id == UNCONNECTED_SCHEDULE:
            return False
        try:
            if self.db.is_admin(chat_id, actor.id):
                if not verify_membership:
                    return True
                member = await bot.get_chat_member(chat_id, actor.id)
                return member.user.id == actor.id and _is_member(member)
            admins = await bot.get_chat_administrators(chat_id)
        except TelegramError:
            raise RequestError("Telegram не смог проверить права в группе. Повторите запрос позже.") from None
        return any(member.user.id == actor.id for member in admins)

    def _require_current(self, occurrence: Occurrence) -> None:
        if occurrence.service_date < datetime.now(self.config.tzinfo).date():
            raise RequestError("Это собрание уже прошло.")

    async def _member(
        self,
        bot: Bot,
        chat_id: int,
        target: str,
        mentions: set[str],
        reply_user: User | None,
        *,
        allow_left: bool = False,
    ) -> User:
        if target == "reply" and reply_user and not mentions:
            self.db.remember(chat_id, reply_user)
            return reply_user
        if mentions != {target.casefold()} or not target.startswith("@"):
            raise RequestError("Укажите один @username участника. В группе можно ответить на его сообщение.")

        expected = target[1:].casefold()
        user_id = self.db.member_id(chat_id, expected)
        if user_id is None:
            raise RequestError("Бот ещё не знает этот ник. Попросите участника написать в подключённую группу.")
        try:
            if chat_id == UNCONNECTED_SCHEDULE:
                profile = await bot.get_chat(user_id)
                if profile.type != "private" or profile.id != user_id:
                    raise RequestError("Не удалось подтвердить, о каком участнике идёт речь.")
                user = User(
                    profile.id, profile.first_name or expected, False,
                    last_name=profile.last_name, username=profile.username,
                )
                in_group = True
            else:
                member = await bot.get_chat_member(chat_id, user_id)
                user = member.user
                in_group = _is_member(member)
        except TelegramError:
            raise RequestError(
                "Telegram не смог проверить ник. Ответьте на сообщение участника с упоминанием бота."
            ) from None

        if user.id != user_id or user.is_bot:
            raise RequestError("Не удалось подтвердить, о каком участнике идёт речь.")
        self.db.remember(chat_id, user)
        if (user.username or "").casefold() != expected:
            raise RequestError("Участник сменил ник. Укажите актуальный @username или ответьте на его сообщение.")
        if not in_group and not allow_left:
            raise RequestError("Этот человек сейчас не состоит в группе.")
        return user


def _person(user: User) -> str:
    return f"@{user.username}" if user.username else user.full_name


def _is_member(member: ChatMember) -> bool:
    return member.status in {"member", "administrator", "creator"} or (member.status == "restricted" and member.is_member)


async def _reply_schedule(message: Message, rendered: str) -> None:
    lines: list[str] = []
    length = 0
    for line in rendered.splitlines():
        line_length = len(line.encode("utf-16-le")) // 2 + 1
        if length + line_length > 4096 and lines:
            await message.reply_html("\n".join(lines).rstrip(), do_quote=True)
            lines.clear()
            length = 0
        if line or lines:
            lines.append(line)
            length += line_length
    if lines:
        await message.reply_html("\n".join(lines).rstrip(), do_quote=True)
