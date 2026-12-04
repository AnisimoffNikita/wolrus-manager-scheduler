from __future__ import annotations

from dataclasses import dataclass, field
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
    bot_token: str = field(repr=False)
    aitunnel_api_key: str = field(repr=False)
    root_admin_id: int
    timezone: str
    services: tuple[ServiceTemplate, ...]
    ai_model: str = "auto"
    sqlite_path: str = "data/scheduler-ai.sqlite3"
    log_level: str = "INFO"

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_config(path: str | Path) -> BotConfig:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError:
        raise ValueError("config.yaml contains invalid YAML") from None

    if not isinstance(raw, dict):
        raise ValueError("config.yaml must contain a mapping at the top level")

    bot_token = _normalize_text(raw.get("bot_token"), "bot_token")
    aitunnel_key = _normalize_text(raw.get("ai-tunnel-key"), "ai-tunnel-key")
    root_admin_id = _telegram_id(raw.get("root_admin_id"), "root_admin_id")
    if root_admin_id <= 0:
        raise ValueError("root_admin_id must be a positive Telegram user ID")

    ai = raw.get("ai", {})
    if not isinstance(ai, dict):
        raise ValueError("ai must be a mapping")
    ai_model = _normalize_text(ai.get("model", "auto"), "ai.model")
    sqlite_path = _normalize_text(raw.get("sqlite_path", "data/scheduler-ai.sqlite3"), "sqlite_path")
    legacy_path = raw.get("database_path") or "bot.sqlite3"
    if isinstance(legacy_path, str) and Path(sqlite_path).resolve() == Path(legacy_path).resolve():
        raise ValueError("sqlite_path must point to a separate database from the legacy database_path")
    log_level = _normalize_text(raw.get("log_level", "INFO"), "log_level").upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError("log_level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")

    timezone = _normalize_text(raw.get("timezone", "Europe/Moscow"), "timezone")
    try:
        ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("timezone must be a valid IANA timezone") from None

    service_items = raw.get("service")
    if not isinstance(service_items, list) or not service_items:
        raise ValueError("config.yaml must contain a non-empty service list")

    services: list[ServiceTemplate] = []
    service_keys: set[str] = set()
    for index, item in enumerate(service_items):
        if not isinstance(item, dict):
            raise ValueError(f"service[{index}] must be a mapping")

        name = _schedule_label(item.get("name"), f"service[{index}].name")
        day = item.get("day")
        if type(day) is not int or not 1 <= day <= 7:
            raise ValueError(f"service[{index}].day must be an ISO weekday from 1 to 7")

        key = _normalize_text(item.get("key", f"{day}:{name}"), f"service[{index}].key")
        if key in service_keys:
            raise ValueError("Each service template must have a unique key")
        service_keys.add(key)
        times = tuple(_normalize_time(value, f"service[{index}].times") for value in _require_list(item, "times", index))
        roles = tuple(_schedule_label(value, f"service[{index}].roles") for value in _require_list(item, "roles", index))
        if len({role.casefold() for role in roles}) != len(roles):
            raise ValueError(f"service[{index}].roles must be distinct")

        services.append(
            ServiceTemplate(
                key=key,
                name=name,
                day=day,
                times=times,
                roles=roles,
                order=index,
            )
        )

    return BotConfig(
        bot_token=bot_token,
        aitunnel_api_key=aitunnel_key,
        timezone=timezone,
        services=tuple(services),
        root_admin_id=root_admin_id,
        ai_model=ai_model,
        sqlite_path=sqlite_path,
        log_level=log_level,
    )


def _require_list(item: dict, field: str, index: int) -> list:
    value = item.get(field)
    if not isinstance(value, list) or not value:
        raise ValueError(f"service[{index}].{field} must be a non-empty list")
    return value


def _normalize_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _schedule_label(value: object, field: str) -> str:
    if type(value) in {int, float}:
        value = str(value)
    label = _normalize_text(value, field)
    if len(label) > 160 or len(label.splitlines()) != 1:
        raise ValueError(f"{field} must fit on one line of up to 160 characters")
    return label


def _normalize_time(value: object, field: str) -> str:
    if type(value) is int:
        hour, minute = divmod(value, 60)
        text = f"{hour:02d}:{minute:02d}"
    else:
        text = str(value or "").strip()

    match = TIME_RE.match(text)
    if not match:
        raise ValueError(f"{field} contains an invalid time; expected HH:MM")

    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    return f"{hour:02d}:{minute:02d}"


def _telegram_id(value: object, field: str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,19}", value.strip()):
        return int(value)
    raise ValueError(f"{field} must be a numeric Telegram ID")
