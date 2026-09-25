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


def find_occurrence(config: BotConfig, date_key: str, service_key: str) -> Occurrence | None:
    try:
        service_date = date.fromisoformat(date_key)
    except ValueError:
        return None

    for service in config.services:
        if service.key == service_key:
            return Occurrence(service_date=service_date, service=service)
    return None


def format_russian_date(value: date) -> str:
    return f"{value.day} {MONTHS_RU[value.month - 1]}"


def format_short_date(value: date) -> str:
    return value.strftime("%d.%m")


def occurrence_title(occurrence: Occurrence, preacher: str | None = None) -> str:
    title = occurrence.service.name
    if preacher:
        title = f"{title} {preacher}"
    return title


def occurrence_button_text(occurrence: Occurrence, preacher: str | None = None) -> str:
    return f"{format_short_date(occurrence.service_date)} {occurrence_title(occurrence, preacher)}"


def format_user(row: Mapping[str, object] | None) -> str:
    if not row:
        return "свободно"

    first_name = str(row.get("first_name") or "").strip()
    last_name = str(row.get("last_name") or "").strip()
    username = str(row.get("username") or "").strip()
    full_name = " ".join(part for part in (first_name, last_name) if part).strip()
    if not full_name:
        full_name = f"id {row.get('telegram_id') or row.get('user_id')}"
    if username:
        return f"{full_name}, @{username}"
    return full_name


def format_user_short(row: Mapping[str, object] | None) -> str:
    if not row:
        return "свободно"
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
    comments: Mapping[tuple[str, str], str] | None = None,
) -> str:
    comments = comments or {}
    occurrences = sorted(occurrences, key=lambda item: (item.service_date, item.service.order))
    grouped: dict[date, list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        grouped[occurrence.service_date].append(occurrence)

    if not grouped:
        return "Расписание пока пустое."

    if _should_group_by_week(occurrences):
        return _format_weekly_schedule_text(occurrences, signups, preachers, comments)

    lines: list[str] = []
    for service_date in sorted(grouped):
        if lines:
            lines.append("")
        lines.append(f"<b>{escape(format_russian_date(service_date))}</b>")
        for occurrence in sorted(grouped[service_date], key=lambda item: item.service.order):
            preacher = preachers.get((occurrence.date_key, occurrence.service_key))
            lines.append(f"<b>{escape(occurrence_title(occurrence, preacher))}</b>")
            for role in occurrence.service.roles:
                signup = signups.get((occurrence.date_key, occurrence.service_key, role))
                lines.append(f"{escape(role)}: {format_user_html(signup)}")
            comment = comments.get((occurrence.date_key, occurrence.service_key))
            if comment:
                lines.append(escape(comment))

    return "\n".join(lines)


def _should_group_by_week(occurrences: list[Occurrence]) -> bool:
    weeks: dict[date, list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        weeks[_week_start(occurrence.service_date)].append(occurrence)
    return any(len(items) > 1 for items in weeks.values())


def _format_weekly_schedule_text(
    occurrences: list[Occurrence],
    signups: Mapping[tuple[str, str, str], Mapping[str, object]],
    preachers: Mapping[tuple[str, str], str],
    comments: Mapping[tuple[str, str], str],
) -> str:
    weeks: dict[date, list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        weeks[_week_start(occurrence.service_date)].append(occurrence)

    lines: list[str] = []
    for week_start in sorted(weeks):
        week_occurrences = sorted(weeks[week_start], key=lambda item: (item.service_date, item.service.order))
        if lines:
            lines.append("")

        for occurrence in week_occurrences:
            preacher = preachers.get((occurrence.date_key, occurrence.service_key))
            lines.append(f"<b>{escape(format_russian_date(occurrence.service_date))}, {escape(occurrence_title(occurrence, preacher))}</b>")
            for role in occurrence.service.roles:
                signup = signups.get((occurrence.date_key, occurrence.service_key, role))
                lines.append(f"{escape(role)}: {format_user_html(signup)}")
            comment = comments.get((occurrence.date_key, occurrence.service_key))
            if comment:
                lines.append(escape(comment))

    return "\n".join(lines)


def _week_start(value: date) -> date:
    return value - timedelta(days=value.isoweekday() - 1)
