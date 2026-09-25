from datetime import date

from app.config import BotConfig, ServiceTemplate
from app.schedule import format_schedule_text, next_occurrences


def service(key: str, name: str, day: int, times=("17:30",), roles=("админ", "помощник"), order=0):
    return ServiceTemplate(key=key, name=name, day=day, times=tuple(times), roles=tuple(roles), order=order)


def test_single_weekly_service_gives_five_weeks_of_occurrences():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "4.0", 7),))

    occurrences = next_occurrences(config, today=date(2026, 9, 1))

    assert len(occurrences) == 5
    assert [item.service_date for item in occurrences] == [
        date(2026, 9, 6),
        date(2026, 9, 13),
        date(2026, 9, 20),
        date(2026, 9, 27),
        date(2026, 10, 4),
    ]


def test_two_day_template_gives_up_to_ten_occurrences_for_five_weeks():
    config = BotConfig(
        bot_token="token",
        timezone="Europe/Moscow",
        services=(
            service("svc_0", "СБ", 6, order=0),
            service("svc_1", "ВС", 7, times=("11:00", "14:00"), order=1),
        ),
    )

    occurrences = next_occurrences(config, today=date(2026, 9, 1))

    assert len(occurrences) == 10
    assert occurrences[0].service_date == date(2026, 9, 5)
    assert occurrences[1].service_date == date(2026, 9, 6)


def test_multiple_times_do_not_increase_signup_slots():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "ВС", 7, times=("11:00", "14:00")),))

    occurrences = next_occurrences(config, today=date(2026, 9, 1))

    assert len(occurrences) == 5
    assert occurrences[0].service.times == ("11:00", "14:00")


def test_today_is_included_until_end_of_day():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "4.0", 7),))

    occurrences = next_occurrences(config, today=date(2026, 9, 6))

    assert occurrences[0].service_date == date(2026, 9, 6)


def test_schedule_text_marks_free_and_filled_roles():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "4.0", 7),))
    occurrence = next_occurrences(config, today=date(2026, 9, 6))[0]
    text = format_schedule_text(
        [occurrence],
        {
            (occurrence.date_key, occurrence.service_key, "админ"): {
                "telegram_id": 1,
                "first_name": "Иван",
                "last_name": "Петров",
                "username": "ivan",
            }
        },
        {(occurrence.date_key, occurrence.service_key): "Павел"},
    )

    assert "<b>6 сентября</b>" in text
    assert "<b>4.0 Павел</b>" in text
    assert "админ: @ivan" in text
    assert "помощник: свободно" in text


def test_schedule_text_places_comment_under_roles_and_escapes_html():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "4.0", 7),))
    occurrences = next_occurrences(config, today=date(2026, 9, 6))[:2]
    text = format_schedule_text(
        occurrences,
        {},
        {},
        {(occurrences[0].date_key, occurrences[0].service_key): "принести <чай>"},
    )

    first_block, second_block = text.split("\n\n", 1)
    assert "помощник: свободно\nпринести &lt;чай&gt;" in first_block
    assert "принести" not in second_block


def test_schedule_text_uses_name_when_username_is_missing():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "4.0", 7),))
    occurrence = next_occurrences(config, today=date(2026, 9, 6))[0]
    text = format_schedule_text(
        [occurrence],
        {
            (occurrence.date_key, occurrence.service_key, "админ"): {
                "telegram_id": 1,
                "first_name": "Иван",
                "last_name": "Петров",
                "username": "",
            }
        },
        {},
    )

    assert "админ: <u>Иван Петров</u>" in text


def test_schedule_text_groups_multiple_services_by_week():
    config = BotConfig(
        bot_token="token",
        timezone="Europe/Moscow",
        services=(
            service("svc_0", "СБ", 6, order=0),
            service("svc_1", "ВС", 7, order=1),
        ),
    )
    occurrences = next_occurrences(config, today=date(2026, 9, 1))[:2]
    text = format_schedule_text(
        occurrences,
        {
            (occurrences[1].date_key, occurrences[1].service_key, "админ"): {
                "telegram_id": 1,
                "first_name": "Мария",
                "last_name": "Анисимова",
                "username": "maria",
            }
        },
        {(occurrences[1].date_key, occurrences[1].service_key): "Павел"},
    )

    assert "<b>5-6 сентября</b>" not in text
    assert "<b>5 сентября, СБ</b>" in text
    assert "<b>6 сентября, ВС Павел</b>" in text
    assert "админ: @maria" in text
