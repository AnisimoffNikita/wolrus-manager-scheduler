# Scheduler Bot

Telegram-бот для отметок на служение на ближайшие собрания. Проект рассчитан на обычную нагрузку небольшой общины: Python, `python-telegram-bot`, SQLite и YAML-конфиг.

## Быстрый старт

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
python -m app.main
```

Перед запуском укажите в `config.yaml`:

```yaml
bot_token: "telegram-bot-token"
root_admin_id: 123456789
database_path: "bot.sqlite3"
log_level: "INFO"
```

Если `root_admin_id` не задан, бот запустится в bootstrap-режиме и будет писать в лог Telegram id каждого пользователя, который отправил сообщение. Это нужно для первого запуска, чтобы узнать id root admin.

## Конфиг расписания

`day` использует ISO-нумерацию: понедельник `1`, воскресенье `7`.

```yaml
timezone: Europe/Moscow

service:
  - name: СБ
    day: 6
    times:
      - "17:30"
    roles:
      - админ
      - помощник
  - name: ВС
    day: 7
    times:
      - "11:00"
      - "14:00"
    roles:
      - админ
      - помощник
```

Несколько `times` в одном service показываются как одно собрание для отметок: роли остаются общими для всех времен этого дня.

## Команды

Пользователь в личке:

- `/start` регистрация через ввод имени и фамилии.
- `/docs` инструкция для пользователей.
- `/schedule` показать ближайшие 5 недель.
- `/serve` отметиться или снять свою отметку.

Групповой чат:

- `/schedule` показать расписание.

Админ в личке:

- `/users` управление пользователями.
- `/admins` управление админами.
- `/blocked` разблокировка пользователей.
- `/subscribe` и `/unsubscribe` подписка на изменения расписания.
- `/set_preacher` задать или очистить проповедника.
- `/comment` добавить или удалить комментарий к собранию.
- `/edit` вручную назначить или удалить служителя.
- `/disable` и `/enable` закрыть или открыть отметки на конкретное собрание.

Root admin задается через `root_admin_id` в `config.yaml`, автоматически считается одобренным админом и не может быть заблокирован или разжалован.

Меню команд Telegram обновляется по роли: новые и ожидающие одобрения пользователи видят `/start` и `/docs`, одобренные пользователи видят `/docs`, `/schedule` и `/serve`, админы видят полный набор админских команд, а заблокированным пользователям личный список команд очищается. В групповых чатах в меню остается только `/schedule`.

## Docker

Соберите образ:

```bash
docker build -t scheduler-bot .
```

Создайте рядом с проектом `config.yaml` на основе `config.example.yaml`, укажите настоящий `bot_token` и при необходимости `root_admin_id`, затем запустите:

```bash
docker run --rm \
  -v "$PWD/config.yaml:/app/config.yaml:ro" \
  -v "$PWD/data:/app/data" \
  scheduler-bot
```

Для Docker удобно указать в конфиге `database_path: "/app/data/bot.sqlite3"`, чтобы база сохранялась между перезапусками контейнера.
