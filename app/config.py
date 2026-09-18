from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

import yaml


TIME_RE = re.compile(r"^(?P<hour>[01]?\d|2[0-3]):(?P<minute>[0-5]\d)$")


@dataclass(frozen=True)
class ServiceTemplate:
    key: str
    name: str
    day: int
    times: tuple[str, ...]
    roles: tuple[str, ...]
    order: int


@dataclass(frozen=True)
class BotConfig:
    bot_token: str
    timezone: str
    services: tuple[ServiceTemplate, ...]
    root_admin_id: int | None = None
    database_path: str = "bot.sqlite3"
    log_level: str = "INFO"

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_config(path: str | Path) -> BotConfig:
    source = Path(path)
    with source.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}

    if not isinstance(raw, dict):
        raise ValueError("config.yaml must contain a mapping at the top level")

    bot_token = str(raw.get("bot_token") or "").strip()
    if not bot_token:
        raise ValueError("config.yaml must contain bot_token")

    root_admin_id = _optional_int(raw.get("root_admin_id"), "root_admin_id")
    database_path = str(raw.get("database_path") or "bot.sqlite3").strip()
    if not database_path:
        raise ValueError("database_path must not be empty")

    log_level = str(raw.get("log_level") or "INFO").strip().upper()
    if not log_level:
        raise ValueError("log_level must not be empty")

    timezone = str(raw.get("timezone") or "Europe/Moscow").strip()
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone: {timezone}") from exc

    service_items = raw.get("service")
    if not isinstance(service_items, list) or not service_items:
        raise ValueError("config.yaml must contain a non-empty service list")

    services: list[ServiceTemplate] = []
    for index, item in enumerate(service_items):
        if not isinstance(item, dict):
            raise ValueError(f"service[{index}] must be a mapping")

        name = str(item.get("name") or "").strip()
        if not name:
            raise ValueError(f"service[{index}].name is required")

        day = item.get("day")
        if not isinstance(day, int) or not 1 <= day <= 7:
            raise ValueError(f"service[{index}].day must be an ISO weekday from 1 to 7")

        times = tuple(_normalize_time(value, f"service[{index}].times") for value in _require_list(item, "times", index))
        roles = tuple(_normalize_text(value, f"service[{index}].roles") for value in _require_list(item, "roles", index))

        services.append(
            ServiceTemplate(
                key=f"svc_{index}",
                name=name,
                day=day,
                times=times,
                roles=roles,
                order=index,
            )
        )

    return BotConfig(
        bot_token=bot_token,
        timezone=timezone,
        services=tuple(services),
        root_admin_id=root_admin_id,
        database_path=database_path,
        log_level=log_level,
    )


def _require_list(item: dict, field: str, index: int) -> list:
    value = item.get(field)
    if not isinstance(value, list) or not value:
        raise ValueError(f"service[{index}].{field} must be a non-empty list")
    return value


def _normalize_text(value: object, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field} contains an empty value")
    return text


def _normalize_time(value: object, field: str) -> str:
    if isinstance(value, int):
        hour, minute = divmod(value, 60)
        text = f"{hour:02d}:{minute:02d}"
    else:
        text = str(value or "").strip()

    match = TIME_RE.match(text)
    if not match:
        raise ValueError(f"{field} contains invalid time {value!r}; expected HH:MM")

    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    return f"{hour:02d}:{minute:02d}"


def _optional_int(value: object, field: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be an integer or empty")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer or empty") from exc
