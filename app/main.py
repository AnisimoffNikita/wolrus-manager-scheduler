from __future__ import annotations

import logging

from telegram import Update
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.commands import set_base_commands, sync_known_user_commands
from app.config import BotConfig, load_config
from app.db import Database
from app.handlers import BotHandlers


LOGGER = logging.getLogger(__name__)
DEFAULT_CONFIG_FILE = "config.yaml"
TELEGRAM_TIMEOUT_SECONDS = 30.0


def build_application(config: BotConfig) -> Application:
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    if config.root_admin_id is None:
        async def post_init(application: Application) -> None:
            await set_base_commands(application.bot)

        app = _application_builder(config.bot_token).post_init(post_init).build()
        LOGGER.warning("root_admin_id is not set in config.yaml. Bot runs in bootstrap mode.")
        app.add_error_handler(error_handler)
        app.add_handler(MessageHandler(filters.ALL, bootstrap_logger))
        return app

    db = Database(config.database_path)
    db.init_schema()

    async def post_init(application: Application) -> None:
        await sync_known_user_commands(application.bot, db, config.root_admin_id)

    app = _application_builder(config.bot_token).post_init(post_init).build()
    handlers = BotHandlers(db=db, config=config, root_admin_id=config.root_admin_id)
    app.add_error_handler(error_handler)

    app.add_handler(CommandHandler("start", handlers.start_command))
    app.add_handler(CommandHandler("docs", handlers.docs_command))
    app.add_handler(CommandHandler("schedule", handlers.schedule_command))
    app.add_handler(CommandHandler("serve", handlers.serve_command))
    app.add_handler(CommandHandler("users", handlers.users_command))
    app.add_handler(CommandHandler("admins", handlers.admins_command))
    app.add_handler(CommandHandler("blocked", handlers.blocked_command))
    app.add_handler(CommandHandler("subscribe", handlers.subscribe_command))
    app.add_handler(CommandHandler("unsubscribe", handlers.unsubscribe_command))
    app.add_handler(CommandHandler("set_preacher", handlers.set_preacher_command))
    app.add_handler(CommandHandler("comment", handlers.comment_command))
    app.add_handler(CommandHandler("edit", handlers.edit_command))
    app.add_handler(CommandHandler("disable", handlers.disable_command))
    app.add_handler(CommandHandler("enable", handlers.enable_command))

    app.add_handler(CallbackQueryHandler(handlers.approval_callback, pattern=r"^reg:"))
    app.add_handler(CallbackQueryHandler(handlers.serve_callback, pattern=r"^s:"))
    app.add_handler(CallbackQueryHandler(handlers.user_callback, pattern=r"^u:"))
    app.add_handler(CallbackQueryHandler(handlers.preacher_callback, pattern=r"^pre:"))
    app.add_handler(CallbackQueryHandler(handlers.comment_callback, pattern=r"^com:"))
    app.add_handler(CallbackQueryHandler(handlers.edit_callback, pattern=r"^ed:"))
    app.add_handler(CallbackQueryHandler(handlers.occurrence_status_callback, pattern=r"^occ:"))
    app.add_handler(CallbackQueryHandler(handlers.noop_callback, pattern=r"^noop$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.text_message))
    return app


def _application_builder(token: str) -> ApplicationBuilder:
    return (
        ApplicationBuilder()
        .token(token)
        .connect_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .read_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .write_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .pool_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .get_updates_connect_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .get_updates_read_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .get_updates_write_timeout(TELEGRAM_TIMEOUT_SECONDS)
        .get_updates_pool_timeout(TELEGRAM_TIMEOUT_SECONDS)
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    if isinstance(error, NetworkError):
        LOGGER.warning("Telegram network error while handling update: %s", error)
        return

    if error is None:
        LOGGER.error("Unknown error while handling update")
        return

    LOGGER.error(
        "Unhandled error while handling update",
        exc_info=(type(error), error, error.__traceback__),
    )


async def bootstrap_logger(update: Update, _context) -> None:
    user = update.effective_user
    if user is None:
        return
    LOGGER.warning(
        "bootstrap message from telegram_id=%s username=%s first_name=%s last_name=%s",
        user.id,
        user.username,
        user.first_name,
        user.last_name,
    )
    if update.effective_chat and update.effective_chat.type == "private" and update.effective_message:
        await update.effective_message.reply_text("Бот запущен в режиме настройки. Ваш Telegram id записан в лог.")


def main() -> None:
    config = load_config(DEFAULT_CONFIG_FILE)
    application = build_application(config)
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
