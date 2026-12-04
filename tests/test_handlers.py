import asyncio
from collections import deque
import json
import re

import httpx
import pytest
from telegram import Update, User
from telegram.request import HTTPXRequest

from app.config import BotConfig, ServiceTemplate
from app.db import Database, UNCONNECTED_SCHEDULE
from app.main import build_application
from app.schedule import next_occurrences


GROUP = -1000000000101
OTHER_GROUP = -1000000000102
BOT = {"id": 101, "first_name": "Scheduler", "is_bot": True, "username": "schedule_bot"}
ROOT = {"id": 102, "first_name": "Администратор", "is_bot": False, "username": "root"}
IVAN = {"id": 103, "first_name": "Иван", "is_bot": False, "username": "ivan"}
PAVEL = {"id": 104, "first_name": "Павел", "is_bot": False, "username": "pavel"}
GROUP_HINT = "Я работаю только в групповом чате собрания."


def message(text, user, chat_id=GROUP, *, kind="supergroup", reply_to=None):
    chat = {"id": chat_id, "type": kind}
    entities = [
        {
            "type": "mention",
            "offset": len(text[:match.start()].encode("utf-16-le")) // 2,
            "length": len(match[0]),
        }
        for match in re.finditer(r"@[a-zA-Z0-9_]+", text)
    ]
    result = {"message_id": 1, "date": 1700000000, "chat": chat, "from": user, "text": text, "entities": entities}
    if reply_to is not None:
        result["reply_to_message"] = reply_to
    return result


def membership(chat_id, old="left", new="member"):
    return {
        "my_chat_member": {
            "chat": {"id": chat_id, "type": "supergroup"},
            "from": ROOT,
            "date": 1700000000,
            "old_chat_member": {"status": old, "user": BOT},
            "new_chat_member": {"status": new, "user": BOT},
        },
    }


def private(text, user):
    return message(text, user, user["id"], kind="private")


def intent(action, events=(), **fields):
    return {"action": action, "events": list(events), **fields}


class GroupBot:
    def __init__(self, path):
        self.config = BotConfig(
            bot_token="101:fake",
            aitunnel_api_key="test-key",
            root_admin_id=ROOT["id"],
            timezone="Europe/Moscow",
            services=(ServiceTemplate("sunday", "4.0", 7, ("11:00", "14:00"), ("админ", "помощник"), 0),),
            ai_model="chosen-test-model",
            sqlite_path=str(path),
        )
        self.db = Database(path)
        self.profiles = {user["id"]: user for user in (ROOT, IVAN, PAVEL)}
        self.admins = {}
        self.responses = deque()
        self.sent = []
        self.ai_inputs = []
        self.member_lookups = []
        self.member_status = {}
        self.private_lookups = []

    async def telegram(self, url, method, request_data=None, **_timeouts):
        endpoint = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        if endpoint == "getMe":
            result = BOT
        elif endpoint == "getChatMember":
            self.member_lookups.append((params["chat_id"], params["user_id"]))
            result = {
                "status": self.member_status.get(params["user_id"], "member"),
                "user": self.profiles[params["user_id"]],
            }
        elif endpoint == "getChat":
            self.private_lookups.append(params["chat_id"])
            result = {
                **self.profiles[params["chat_id"]],
                "type": "private",
                "accent_color_id": 1,
                "max_reaction_count": 1,
                "accepted_gift_types": {
                    "unlimited_gifts": False, "limited_gifts": False, "unique_gifts": False,
                    "premium_subscription": False, "gifts_from_channels": False,
                },
            }
        elif endpoint == "getChatAdministrators":
            result = [{"status": "creator", "user": user, "is_anonymous": False} for user in self.admins.get(params["chat_id"], ())]
        elif endpoint == "sendMessage":
            self.sent.append(params)
            result = message(params["text"], BOT, params["chat_id"])
        else:
            raise AssertionError(f"Unexpected Telegram call: {endpoint}")
        return 200, json.dumps({"ok": True, "result": result}).encode()

    async def ai(self, url, *, headers, json):
        assert url == "https://api.aitunnel.ru/v1/chat/completions"
        assert headers == {"Authorization": "Bearer test-key"}
        assert json["model"] == self.config.ai_model
        self.ai_inputs.append(json["messages"][-1]["content"])
        result = self.responses.popleft()
        request = httpx.Request("POST", url)
        if isinstance(result, int):
            return httpx.Response(result, request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": result}}]}, request=request)

    def run(self, messages, responses, *, connect=True):
        self.responses.extend(json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else item for item in responses)

        async def run_updates():
            application = build_application(self.config)
            async with application:
                updates = [membership(GROUP)] if connect else []
                updates.extend(data if "my_chat_member" in data else {"message": data} for data in messages)
                for index, data in enumerate(updates, start=1):
                    await application.process_update(Update.de_json({"update_id": index, **data}, application.bot))
            await application.post_shutdown(application)

        asyncio.run(run_updates())
        assert not self.responses

    def snapshot(self, chat_id=GROUP):
        return self.db.snapshot(chat_id, next_occurrences(self.config))


@pytest.fixture
def bot(monkeypatch, tmp_path):
    harness = GroupBot(tmp_path / "scheduler.sqlite3")

    async def telegram_request(_client, *args, **kwargs):
        return await harness.telegram(*args, **kwargs)

    async def ai_request(_client, *args, **kwargs):
        return await harness.ai(*args, **kwargs)

    monkeypatch.setattr(HTTPXRequest, "do_request", telegram_request)
    monkeypatch.setattr(httpx.AsyncClient, "post", ai_request)
    return harness


def test_group_activation_ignores_requests_from_other_groups(bot):
    bot.run(
        [
            message("Привет", IVAN),
            message("/schedule@schedule_bot", IVAN),
            message("👋 @schedule_bot запиши меня помощником", IVAN),
            message("@schedule_bot покажи расписание", PAVEL, OTHER_GROUP),
            message("покажи расписание", IVAN, reply_to=message("ответ", BOT)),
            message("сними мою отметку", IVAN, reply_to=message("расписание", BOT)),
        ],
        [
            intent("signup", [1], role="помощник", target="self"),
            intent("schedule", [1]),
            intent("cancel", [1], target="self"),
        ],
    )

    assert len(bot.ai_inputs) == 3
    assert "@schedule_bot" not in bot.ai_inputs[0]
    assert len(bot.sent) == 3
    assert {sent["chat_id"] for sent in bot.sent} == {GROUP}
    assert "помощник: @ivan" in bot.sent[1]["text"]
    assert "снята" in bot.sent[2]["text"]
    assert bot.snapshot() == ({}, {})


def test_user_cannot_change_others_or_preacher_or_admin_rights(bot):
    bot.run(
        [
            message("Всем привет", PAVEL),
            message("@schedule_bot запиши меня помощником", PAVEL),
            message("@schedule_bot сними @pavel", IVAN),
            message("@schedule_bot запиши @pavel админом", IVAN),
            message("@schedule_bot проповедник в воскресенье — Павел", IVAN),
            message("@schedule_bot сделай @pavel админом", IVAN),
        ],
        [
            intent("signup", [1], role="помощник", target="self"),
            intent("cancel", [1], target="@pavel"),
            intent("signup", [1], target="self", role="админ"),
            intent("set_preacher", [1], preacher="Павел"),
        ],
    )

    signups, preachers = bot.snapshot()
    assert [(key[-1], user["telegram_id"]) for key, user in signups.items()] == [("помощник", PAVEL["id"])]
    assert preachers == {}
    assert not bot.db.is_admin(GROUP, PAVEL["id"])
    assert bot.member_lookups == []
    assert sum("доступно админам" in response["text"] for response in bot.sent) == 3


def test_group_admin_can_delegate_then_assignee_can_manage_the_same_group(bot):
    bot.admins[GROUP] = [PAVEL]
    bot.run(
        [
            message("Всем привет", IVAN),
            message("@schedule_bot сделай @ivan админом", PAVEL),
            message("@schedule_bot запиши @pavel помощником", IVAN),
            message("@schedule_bot проповедник на воскресенье — Павел Иванов", IVAN),
            message("@schedule_bot кто служит в воскресенье?", PAVEL),
            message("@schedule_bot сними отметку на воскресенье", IVAN, reply_to=message("Привет", PAVEL)),
            message("@schedule_bot убери проповедника в воскресенье", IVAN, OTHER_GROUP),
        ],
        [
            intent("signup", [1], role="помощник", target="@pavel"),
            intent("set_preacher", [1], preacher="Павел Иванов"),
            intent("schedule", [1]),
            intent("cancel", [1], target="reply"),
        ],
    )

    assert bot.db.is_admin(GROUP, IVAN["id"])
    assert not bot.db.is_admin(OTHER_GROUP, IVAN["id"])
    assert bot.member_lookups == [(GROUP, IVAN["id"]), (GROUP, PAVEL["id"])]
    assert "4.0 Павел Иванов</b>" in bot.sent[3]["text"]
    assert "помощник: @pavel" in bot.sent[3]["text"]
    assert {sent["chat_id"] for sent in bot.sent} == {GROUP}
    assert bot.snapshot() == ({}, {(next_occurrences(bot.config)[0].date_key, "sunday"): "Павел Иванов"})


def test_renamed_user_does_not_get_rights_by_old_nick(bot):
    bot.profiles[IVAN["id"]] = {**IVAN, "username": "new_ivan"}
    bot.run([message("Всем привет", IVAN), message("@schedule_bot сделай @ivan админом", ROOT)], [])

    assert "сменил ник" in bot.sent[-1]["text"]
    assert bot.db.member_id(GROUP, "ivan") is None
    assert not bot.db.is_admin(GROUP, IVAN["id"])


def test_first_join_gets_seeded_schedule_and_survives_restart(bot):
    bot.db.init_schema()
    occurrence = next_occurrences(bot.config)[0]
    bot.db.remember(UNCONNECTED_SCHEDULE, User.de_json(IVAN, None))
    bot.db.assign_signup(UNCONNECTED_SCHEDULE, occurrence, "помощник", IVAN["id"])
    bot.db.set_preacher(UNCONNECTED_SCHEDULE, occurrence, "Андрей")

    bot.run([membership(GROUP), membership(OTHER_GROUP), membership(GROUP, "member", "left")], [], connect=False)
    bot.run(
        [
            message("@schedule_bot расписание", PAVEL, OTHER_GROUP),
            message("@schedule_bot расписание", PAVEL),
        ],
        [intent("schedule", [1])],
        connect=False,
    )

    assert bot.db.connected_chat_id() == GROUP
    assert bot.snapshot(UNCONNECTED_SCHEDULE) == ({}, {})
    assert "4.0 Андрей</b>" in bot.sent[0]["text"]
    assert "помощник: @ivan" in bot.sent[0]["text"]


def test_configured_root_can_connect_an_existing_group(bot):
    bot.run(
        [
            message("@schedule_bot расписание", IVAN),
            message("@schedule_bot расписание", ROOT, OTHER_GROUP),
            message("@schedule_bot расписание", ROOT),
        ],
        [intent("schedule", [1])],
        connect=False,
    )

    assert bot.db.connected_chat_id() == OTHER_GROUP
    assert [sent["chat_id"] for sent in bot.sent] == [OTHER_GROUP]


def test_root_can_manage_and_delegate_the_seed_schedule_before_a_group_connects(bot):
    bot.db.init_schema()
    bot.db.remember(UNCONNECTED_SCHEDULE, User.de_json(IVAN, None))
    bot.run(
        [
            private("Покажи расписание", PAVEL),
            private("Запиши @ivan помощником на воскресенье", ROOT),
            private("Сделай @ivan админом", ROOT),
            private("Проповедник в воскресенье — Андрей", ROOT),
            private("Покажи расписание", IVAN),
        ],
        [intent("signup", [1], role="помощник", target="@ivan"), intent("set_preacher", [1], preacher="Андрей")],
        connect=False,
    )

    assert bot.db.connected_chat_id() is None
    assert bot.db.is_admin(UNCONNECTED_SCHEDULE, IVAN["id"])
    assert bot.private_lookups == [IVAN["id"], IVAN["id"]]
    assert [sent["chat_id"] for sent in bot.sent] == [PAVEL["id"], ROOT["id"], ROOT["id"], ROOT["id"], IVAN["id"]]
    assert bot.sent[0]["text"] == bot.sent[-1]["text"] == GROUP_HINT
    bot.run(
        [membership(GROUP), private("Покажи расписание", IVAN)],
        [intent("schedule", [1])],
        connect=False,
    )
    assert bot.db.connected_chat_id() == GROUP
    assert bot.db.is_admin(GROUP, IVAN["id"])
    assert bot.member_lookups == [(GROUP, IVAN["id"])]
    assert bot.sent[-1]["chat_id"] == IVAN["id"]
    assert "помощник: @ivan" in bot.sent[-1]["text"]
    assert "4.0 Андрей</b>" in bot.sent[-1]["text"]


def test_group_admin_private_changes_appear_in_group_and_replies_stay_private(bot):
    bot.admins[GROUP] = [PAVEL]
    bot.run(
        [
            message("Привет", IVAN),
            private("Запиши @ivan помощником на воскресенье", PAVEL),
            private("Сделай @ivan админом", PAVEL),
            message("@schedule_bot покажи расписание", IVAN),
            private("Сними @ivan с воскресенья", PAVEL),
            private("Покажи расписание", IVAN),
        ],
        [
            intent("signup", [1], role="помощник", target="@ivan"),
            intent("schedule", [1]),
            intent("cancel", [1], target="@ivan"),
            intent("schedule", [1]),
        ],
    )

    assert [sent["chat_id"] for sent in bot.sent] == [PAVEL["id"], PAVEL["id"], GROUP, PAVEL["id"], IVAN["id"]]
    assert "помощник: @ivan" in bot.sent[2]["text"]
    assert "помощник: свободно" in bot.sent[-1]["text"]
    assert bot.db.is_admin(GROUP, IVAN["id"])
    assert bot.member_lookups == [(GROUP, IVAN["id"])] * 4
    assert bot.snapshot(PAVEL["id"]) == ({}, {})


def test_departed_delegated_admin_cannot_read_schedule_in_private(bot):
    bot.db.init_schema()
    bot.db.connect_chat(GROUP)
    bot.db.remember(GROUP, User.de_json(IVAN, None))
    bot.db.grant_admin(GROUP, IVAN["id"])
    bot.member_status[IVAN["id"]] = "left"
    bot.run([private("Покажи расписание", IVAN)], [], connect=False)

    assert bot.member_lookups == [(GROUP, IVAN["id"])]
    assert [(sent["chat_id"], sent["text"]) for sent in bot.sent] == [(IVAN["id"], GROUP_HINT)]
    assert not bot.ai_inputs


def test_nonadmin_gets_group_hint_for_private_text_and_start(bot):
    bot.run([private("/start", IVAN), private("Покажи расписание", IVAN)], [])

    assert [(sent["chat_id"], sent["text"]) for sent in bot.sent] == [(IVAN["id"], GROUP_HINT)] * 2
    assert not bot.ai_inputs
    assert bot.db.member_id(GROUP, IVAN["username"]) is None


def test_admin_question_cannot_grant_privileges_through_the_model(bot):
    bot.run(
        [message("Привет", IVAN), message("@schedule_bot можно ли сделать @ivan админом?", ROOT)],
        [intent("grant_admin", target="@ivan")],
    )

    assert not bot.db.is_admin(GROUP, IVAN["id"])
    assert bot.member_lookups == []


def test_ambiguous_malformed_and_failed_ai_requests_do_not_write_signups(bot):
    bot.run(
        [message("@schedule_bot запиши меня", IVAN)] * 4,
        [
            intent("clarify"),
            intent("signup", [1, 2], target="self", role="админ"),
            '{"action":"signup","events":[true],"target":123}',
            429,
        ],
    )

    assert bot.snapshot() == ({}, {})
    assert "Уточните" in bot.sent[0]["text"]
    assert "одного собрания" in bot.sent[1]["text"]
    assert all("Не удалось разобрать" in item["text"] for item in bot.sent[2:])
