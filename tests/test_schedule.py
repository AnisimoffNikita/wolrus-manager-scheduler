from datetime import date

from app.config import BotConfig, ServiceTemplate
from app.schedule import format_schedule_text, next_occurrences


def service(key: str, name: str, day: int, times=("17:30",), roles=("админ", "помощник"), order=0):
    return ServiceTemplate(key=key, name=name, day=day, times=tuple(times), roles=tuple(roles), order=order)


def test_single_weekly_service_gives_four_occurrences():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "4.0", 7),))

    occurrences = next_occurrences(config, today=date(2026, 9, 1))

    assert len(occurrences) == 4
    assert [item.service_date for item in occurrences] == [
        date(2026, 9, 6),
        date(2026, 9, 13),
        date(2026, 9, 20),
        date(2026, 9, 27),
    ]


def test_two_day_template_gives_up_to_eight_occurrences_for_four_weeks():
    config = BotConfig(
        bot_token="token",
        timezone="Europe/Moscow",
        services=(
            service("svc_0", "СБ", 6, order=0),
            service("svc_1", "ВС", 7, times=("11:00", "14:00"), order=1),
        ),
    )

    occurrences = next_occurrences(config, today=date(2026, 9, 1))

    assert len(occurrences) == 8
    assert occurrences[0].service_date == date(2026, 9, 5)
    assert occurrences[1].service_date == date(2026, 9, 6)


def test_multiple_times_do_not_increase_signup_slots():
    config = BotConfig(bot_token="token", timezone="Europe/Moscow", services=(service("svc_0", "ВС", 7, times=("11:00", "14:00")),))

    occurrences = next_occurrences(config, today=date(2026, 9, 1))

    assert len(occurrences) == 4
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
    assert "<b>4.0 &lt;Павел&gt;</b>" in text
    assert "админ: Иван Петров, @ivan" in text
    assert "помощник: свободно" in text
