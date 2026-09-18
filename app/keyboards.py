from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.schedule import Occurrence, occurrence_button_text


def occurrence_keyboard(occurrences: list[Occurrence], prefix: str, preachers: dict[tuple[str, str], str] | None = None) -> InlineKeyboardMarkup:
    preachers = preachers or {}
    rows = []
    for occurrence in occurrences:
        preacher = preachers.get((occurrence.date_key, occurrence.service_key))
        rows.append(
            [
                InlineKeyboardButton(
                    occurrence_button_text(occurrence, preacher),
                    callback_data=f"{prefix}:{occurrence.date_key}:{occurrence.service_key}",
                )
            ]
        )
    return InlineKeyboardMarkup(rows)


def pager_buttons(prefix: str, page: int, has_next: bool) -> list[InlineKeyboardButton]:
    buttons: list[InlineKeyboardButton] = []
    if page > 0:
        buttons.append(InlineKeyboardButton("←", callback_data=f"{prefix}:{page - 1}"))
    if has_next:
        buttons.append(InlineKeyboardButton("→", callback_data=f"{prefix}:{page + 1}"))
    return buttons

