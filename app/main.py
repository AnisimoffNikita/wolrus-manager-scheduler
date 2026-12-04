from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
import logging
from pathlib import Path
import sqlite3

import httpx
from telegram import (
    Bot,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import Application, ChatMemberHandler, ContextTypes, MessageHandler, filters

from app.ai import AITunnel
from app.config import BotConfig, load_config
from app.db import Database
from app.handlers import BotHandlers


LOGGER = logging.getLogger(__name__)


def build_application(config: BotConfig) -> Application:
    db = Database(config.sqlite_path)
    db.init_schema()
    client = httpx.AsyncClient(timeout=15.0)
    handlers = BotHandlers(config, db, AITunnel(client, config.aitunnel_api_key, config.ai_model))

    async def close_client(_application: Application) -> None:
        await client.aclose()

    app = Application.builder().token(config.bot_token).post_shutdown(close_client).build()
    app.add_handler(ChatMemberHandler(handlers.bot_membership, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.ChatType.GROUPS, handlers.group_message))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE, handlers.private_message))
    app.add_error_handler(error_handler)
    return app


async def error_handler(_update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Telegram client exceptions may contain a request URL with the bot token.
    LOGGER.error("Telegram update failed (%s)", type(context.error).__name__)


async def clear_legacy_commands(config: BotConfig, database_path: Path) -> None:
    uri = f"{database_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        user_ids = {row[0] for row in connection.execute("SELECT telegram_id FROM users")}
    user_ids.add(config.root_admin_id)
    scopes = [
        BotCommandScopeDefault(),
        BotCommandScopeAllGroupChats(),
        BotCommandScopeAllPrivateChats(),
        *(BotCommandScopeChat(chat_id=user_id) for user_id in sorted(user_ids)),
    ]
    async with Bot(config.bot_token) as bot:
        for scope in scopes:
            await bot.delete_my_commands(scope=scope)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Telegram group scheduler.")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--clear-legacy-commands", type=Path, metavar="OLD_DB", help="clear old Telegram command menus and exit")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except OSError:
        raise SystemExit("Could not read the scheduler configuration") from None

    try:
        logging.basicConfig(
            level=config.log_level,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        for logger in ("httpx", "httpcore", "telegram"):
            logging.getLogger(logger).setLevel(logging.CRITICAL)

        if args.clear_legacy_commands is not None:
            asyncio.run(clear_legacy_commands(config, args.clear_legacy_commands))
            LOGGER.info("Cleared legacy Telegram command menus")
            return

        application = build_application(config)
        LOGGER.info("Starting the Telegram group scheduler")
        application.run_polling(allowed_updates=[Update.MESSAGE, Update.MY_CHAT_MEMBER], bootstrap_retries=0)
    except (OSError, sqlite3.Error, TelegramError, ValueError) as error:
        raise SystemExit(f"Could not start or configure the scheduler ({type(error).__name__})") from None


if __name__ == "__main__":
    main()
