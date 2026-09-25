from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.schedule import Occurrence, occurrence_button_text


def occurrence_keyboard(
    occurrences: list[Occurrence],
    prefix: str,
    preachers: dict[tuple[str, str], str] | None = None,
    group_by_week: bool = False,
) -> InlineKeyboardMarkup:
    preachers = preachers or {}
    occurrences = sorted(occurrences, key=lambda item: (item.service_date, item.service.order))
    if group_by_week:
        return InlineKeyboardMarkup(_weekly_rows(occurrences, prefix, preachers))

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


def _weekly_rows(
    occurrences: list[Occurrence],
    prefix: str,
    preachers: dict[tuple[str, str], str],
) -> list[list[InlineKeyboardButton]]:
    weeks: dict[date, list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        weeks[_week_start(occurrence.service_date)].append(occurrence)

    rows: list[list[InlineKeyboardButton]] = []
    for week_start in sorted(weeks):
        row = []
        for occurrence in sorted(weeks[week_start], key=lambda item: (item.service_date, item.service.order)):
            preacher = preachers.get((occurrence.date_key, occurrence.service_key))
            row.append(
                InlineKeyboardButton(
                    occurrence_button_text(occurrence, preacher),
                    callback_data=f"{prefix}:{occurrence.date_key}:{occurrence.service_key}",
                )
            )
        rows.append(row)
    return rows


def _week_start(value: date) -> date:
    return value - timedelta(days=value.isoweekday() - 1)


def pager_buttons(prefix: str, page: int, has_next: bool) -> list[InlineKeyboardButton]:
    buttons: list[InlineKeyboardButton] = []
    if page > 0:
        buttons.append(InlineKeyboardButton("←", callback_data=f"{prefix}:{page - 1}"))
    if has_next:
        buttons.append(InlineKeyboardButton("→", callback_data=f"{prefix}:{page + 1}"))
    return buttons
