from datetime import date

from app.config import ServiceTemplate
from app.keyboards import occurrence_keyboard
from app.schedule import Occurrence


def occurrence(service_date, key, name, day, order):
    return Occurrence(
        service_date=service_date,
        service=ServiceTemplate(key=key, name=name, day=day, times=("17:30",), roles=("админ",), order=order),
    )


def test_occurrence_keyboard_groups_same_week_in_one_row():
    occurrences = [
        occurrence(date(2026, 9, 19), "svc_0", "СБ", 6, 0),
        occurrence(date(2026, 9, 20), "svc_1", "ВС", 7, 1),
        occurrence(date(2026, 9, 26), "svc_0", "СБ", 6, 0),
        occurrence(date(2026, 9, 27), "svc_1", "ВС", 7, 1),
    ]

    keyboard = occurrence_keyboard(occurrences, "s:o", group_by_week=True)

    rows = keyboard.inline_keyboard
    assert [[button.text for button in row] for row in rows] == [
        ["19.09 СБ", "20.09 ВС"],
        ["26.09 СБ", "27.09 ВС"],
    ]


def test_occurrence_keyboard_keeps_one_button_per_row_without_week_grouping():
    occurrences = [
        occurrence(date(2026, 9, 19), "svc_0", "СБ", 6, 0),
        occurrence(date(2026, 9, 20), "svc_1", "ВС", 7, 1),
    ]

    keyboard = occurrence_keyboard(occurrences, "ed:o")

    rows = keyboard.inline_keyboard
    assert [[button.text for button in row] for row in rows] == [
        ["19.09 СБ"],
        ["20.09 ВС"],
    ]


def test_occurrence_keyboard_grouping_keeps_single_service_weeks_single_column():
    occurrences = [
        occurrence(date(2026, 9, 20), "svc_0", "4.0", 7, 0),
        occurrence(date(2026, 9, 27), "svc_0", "4.0", 7, 0),
    ]

    keyboard = occurrence_keyboard(occurrences, "ed:o", group_by_week=True)

    rows = keyboard.inline_keyboard
    assert [[button.text for button in row] for row in rows] == [
        ["20.09 4.0"],
        ["27.09 4.0"],
    ]
