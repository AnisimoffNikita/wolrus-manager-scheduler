# Деплой на VPS

Инструкция описывает минимальный стабильный запуск бота на виртуальном сервере по SSH: Docker, постоянная SQLite-база, systemd-сервис и автозапуск после перезагрузки.

Образ собирается локально на вашем Mac с M1, а сервер только загружает уже готовый Docker-образ и запускает контейнер.

Целевая схема:

- сервер Ubuntu/Debian с systemd;
- на сервере есть `/opt/scheduler-bot/config.yaml` и `/opt/scheduler-bot/data`;
- `config.yaml` монтируется в контейнер как `/app/config.yaml:ro`;
- новая база SQLite хранится на сервере в `/opt/scheduler-bot/data/scheduler-ai.sqlite3`;
- Docker-образ собирается локально под Linux-платформу и передается на сервер как `.tar`;
- systemd запускает контейнер, перезапускает его при падении и поднимает после reboot.

## 1. Собрать образ локально на Mac M1

Команды выполняются локально в корне репозитория.

Для обычного VPS на Intel/AMD собирайте `linux/amd64`:

```bash
docker buildx build \
  --platform linux/amd64 \
  -t scheduler-bot:latest \
  --output type=docker,dest=scheduler-bot-linux-amd64.tar \
  .
```

Если ваш сервер тоже ARM/aarch64, используйте `linux/arm64` и другое имя файла:

```bash
docker buildx build \
  --platform linux/arm64 \
  -t scheduler-bot:latest \
  --output type=docker,dest=scheduler-bot-linux-arm64.tar \
  .
```

Проверить архитектуру сервера можно так:

```bash
ssh root@SERVER_IP 'uname -m'
```

Обычно `x86_64` означает `linux/amd64`, а `aarch64` означает `linux/arm64`.

## 2. Скопировать образ на сервер

Для обычного `linux/amd64` VPS:

```bash
scp scheduler-bot-linux-amd64.tar root@SERVER_IP:/tmp/scheduler-bot.tar
```

Если собирали `linux/arm64`, скопируйте соответствующий tar:

```bash
scp scheduler-bot-linux-arm64.tar root@SERVER_IP:/tmp/scheduler-bot.tar
```

## 3. Подключиться к серверу

```bash
ssh root@SERVER_IP
```

Дальше команды показаны с `sudo`. Если вы работаете под `root`, `sudo` можно не писать.

## 4. Установить Docker

```bash
sudo apt update
sudo apt install -y docker.io
sudo systemctl enable --now docker
sudo docker --version
```

## 5. Подготовить директории, конфиг и данные

```bash
sudo mkdir -p /opt/scheduler-bot/data
sudo nano /opt/scheduler-bot/config.yaml
```

Для запуска используйте [пример конфига](config.example.yaml). При переключении возьмите существующие `bot_token`, `ai-tunnel-key`, `root_admin_id`, часовой пояс и шаблоны собраний. Модель задаётся в `ai.model`. Укажите отдельный `sqlite_path` внутри `/app/data`.

В BotFather разрешите добавление в группы и отключите Privacy Mode. Бот привяжет первую группу, в которую его добавят после запуска. Для группы, в которой бот уже состоит, владелец из `root_admin_id` может установить привязку первым текстовым обращением с упоминанием бота. В подключённой группе администраторы Telegram управляют расписанием и делегируют права. Статус админа Telegram у самого бота помогает надёжно проверять ники через `getChatMember`.

## 6. Загрузить Docker-образ на сервере

```bash
sudo docker load -i /tmp/scheduler-bot.tar
sudo docker image ls scheduler-bot
```

После `docker load` на сервере должен появиться образ `scheduler-bot:latest`.

## 7. Создать systemd-сервис

Создайте файл:

```bash
sudo nano /etc/systemd/system/scheduler-bot.service
```

Вставьте содержимое без изменений:

```ini
[Unit]
Description=Scheduler Telegram Bot
After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
WorkingDirectory=/opt/scheduler-bot
Restart=always
RestartSec=10
ExecStartPre=-/usr/bin/docker rm -f scheduler-bot
ExecStart=/usr/bin/docker run --name scheduler-bot \
  -v /opt/scheduler-bot/config.yaml:/app/config.yaml:ro \
  -v /opt/scheduler-bot/data:/app/data \
  scheduler-bot:latest
ExecStop=/usr/bin/docker stop scheduler-bot

[Install]
WantedBy=multi-user.target
```

Включите автозапуск и запустите бота:

```bash
sudo systemctl daemon-reload
sudo systemctl enable scheduler-bot
sudo systemctl start scheduler-bot
sudo systemctl status scheduler-bot
```

После перезагрузки сервера systemd сам поднимет сервис:

```bash
sudo reboot
```

## 8. Переключение с предыдущей версии

Сохраните прежний образ и базу для отката. На один токен должен приходиться один процесс опроса Telegram. Остановите действующий экземпляр перед переключением, затем очистите меню команд для известных чатов и пользователей. В последнем аргументе укажите путь к прежней базе внутри контейнера.

```bash
sudo systemctl stop scheduler-bot
sudo docker run --rm \
  -v /opt/scheduler-bot/config.yaml:/app/config.yaml:ro \
  -v /opt/scheduler-bot/data:/app/data:ro \
  scheduler-bot:latest python -m app.main --clear-legacy-commands /app/data/bot.sqlite3
sudo systemctl start scheduler-bot
```

Для проверки добавьте бота в группу, упомяните его и попросите показать расписание. Затем проверьте запись и отмену своей отметки.

## 9. Логи и управление

Смотреть логи в реальном времени:

```bash
sudo journalctl -u scheduler-bot -f
```

Показать последние 100 строк:

```bash
sudo journalctl -u scheduler-bot -n 100 --no-pager
```

Перезапустить сервис:

```bash
sudo systemctl restart scheduler-bot
```

Остановить сервис:

```bash
sudo systemctl stop scheduler-bot
```

Проверить контейнер:

```bash
sudo docker ps
sudo docker logs scheduler-bot
```

## 9. Обновление версии

Локально на Mac M1 пересоберите образ под платформу сервера:

```bash
docker buildx build \
  --platform linux/amd64 \
  -t scheduler-bot:latest \
  --output type=docker,dest=scheduler-bot-linux-amd64.tar \
  .
scp scheduler-bot-linux-amd64.tar root@SERVER_IP:/tmp/scheduler-bot.tar
```

На сервере загрузите новый образ и перезапустите сервис:

```bash
sudo docker load -i /tmp/scheduler-bot.tar
sudo systemctl restart scheduler-bot
sudo systemctl status scheduler-bot
```

База и `config.yaml` при этом остаются на сервере и не удаляются.

## 10. Backup SQLite

Остановить сервис на время копирования:

```bash
sudo systemctl stop scheduler-bot
sudo mkdir -p /opt/scheduler-bot/backups
sudo cp /opt/scheduler-bot/data/bot.sqlite3 /opt/scheduler-bot/backups/bot-$(date +%F-%H%M%S).sqlite3
sudo systemctl start scheduler-bot
```

Проверьте, что backup появился:

```bash
sudo ls -lh /opt/scheduler-bot/backups
```

## 11. Troubleshooting

Если сервис не запускается:

```bash
sudo systemctl status scheduler-bot
sudo journalctl -u scheduler-bot -n 100 --no-pager
```

Частые причины:

- образ собран не под ту архитектуру: проверьте `uname -m` на сервере и используйте `--platform linux/amd64` для `x86_64` или `--platform linux/arm64` для `aarch64`;
- образ не загружен на сервере: выполните `sudo docker load -i /tmp/scheduler-bot.tar` и проверьте `sudo docker image ls scheduler-bot`;
- неверный `bot_token`: Telegram API будет отклонять запуск или запросы;
- пустой `root_admin_id`: бот работает в bootstrap-режиме и пишет Telegram id пользователей в лог;
- `database_path` оставлен как `bot.sqlite3`: база окажется внутри контейнера и может потеряться при пересоздании контейнера;
- не создана директория `/opt/scheduler-bot/data`: создайте ее и перезапустите сервис;
- контейнер уже существует после ручного запуска: `ExecStartPre` удаляет контейнер `scheduler-bot`, но можно проверить вручную через `sudo docker ps -a`;
- Docker не запущен: выполните `sudo systemctl enable --now docker`.
