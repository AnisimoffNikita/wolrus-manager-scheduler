from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from typing import Iterable, Mapping

from app.config import BotConfig, ServiceTemplate


MONTHS_RU = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


@dataclass(frozen=True)
class Occurrence:
    service_date: date
    service: ServiceTemplate

    @property
    def date_key(self) -> str:
        return self.service_date.isoformat()

    @property
    def service_key(self) -> str:
        return self.service.key


def next_occurrences(config: BotConfig, today: date | None = None, weeks: int = 5) -> list[Occurrence]:
    if today is None:
        today = datetime.now(config.tzinfo).date()

    week_start = today - timedelta(days=today.isoweekday() - 1)
    occurrences: list[Occurrence] = []

    for week_offset in range(weeks):
        base = week_start + timedelta(days=7 * week_offset)
        for service in config.services:
            service_date = base + timedelta(days=service.day - 1)
            if service_date >= today:
                occurrences.append(Occurrence(service_date=service_date, service=service))

    return sorted(occurrences, key=lambda item: (item.service_date, item.service.order))


def format_russian_date(value: date) -> str:
    return f"{value.day} {MONTHS_RU[value.month - 1]}"


def occurrence_title(occurrence: Occurrence, preacher: str | None = None) -> str:
    title = occurrence.service.name
    if preacher:
        title = f"{title} {preacher}"
    return title


def format_user_short(row: Mapping[str, object]) -> str:
    first_name = str(row.get("first_name") or "").strip()
    last_name = str(row.get("last_name") or "").strip()
    full_name = " ".join(part for part in (first_name, last_name) if part).strip()
    return full_name or f"id {row.get('telegram_id') or row.get('user_id')}"


def format_user_html(row: Mapping[str, object] | None) -> str:
    if not row:
        return "свободно"

    username = str(row.get("username") or "").strip()
    if username:
        return f"@{escape(username)}"
    full_name = escape(format_user_short(row))
    return f"<u>{full_name}</u>"


def format_schedule_text(
    occurrences: Iterable[Occurrence],
    signups: Mapping[tuple[str, str, str], Mapping[str, object]],
    preachers: Mapping[tuple[str, str], str],
) -> str:
    occurrences = sorted(occurrences, key=lambda item: (item.service_date, item.service.order))
    if not occurrences:
        return "Расписание пока пустое."

    weeks: dict[date, list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        weeks[_week_start(occurrence.service_date)].append(occurrence)

    weekly = any(len(items) > 1 for items in weeks.values())
    blocks: list[str] = []
    for week_occurrences in weeks.values():
        lines: list[str] = []
        for occurrence in week_occurrences:
            local_date = escape(format_russian_date(occurrence.service_date))
            preacher = preachers.get((occurrence.date_key, occurrence.service_key))
            title = escape(occurrence_title(occurrence, preacher))
            if weekly:
                lines.append(f"<b>{local_date}, {title}</b>")
            else:
                lines.extend((f"<b>{local_date}</b>", f"<b>{title}</b>"))
            for role in occurrence.service.roles:
                signup = signups.get((occurrence.date_key, occurrence.service_key, role))
                lines.append(f"{escape(role)}: {format_user_html(signup)}")
        blocks.append("\n".join(lines))

    return "\n\n".join(blocks)


def _week_start(value: date) -> date:
    return value - timedelta(days=value.isoweekday() - 1)
