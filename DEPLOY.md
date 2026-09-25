# Деплой на VPS

Инструкция описывает минимальный стабильный запуск бота на виртуальном сервере по SSH: Docker, постоянная SQLite-база, systemd-сервис и автозапуск после перезагрузки.

Целевая схема:

- сервер Ubuntu/Debian с systemd;
- код лежит в `/opt/scheduler-bot`;
- `config.yaml` монтируется в контейнер как `/app/config.yaml:ro`;
- база SQLite хранится на сервере в `/opt/scheduler-bot/data/bot.sqlite3`;
- Docker-образ собирается локально на сервере из `Dockerfile`;
- systemd запускает контейнер, перезапускает его при падении и поднимает после reboot.

## 1. Подключиться к серверу

```bash
ssh root@SERVER_IP
```

Дальше команды показаны с `sudo`. Если вы работаете под `root`, `sudo` можно не писать.

## 2. Установить Docker и git

```bash
sudo apt update
sudo apt install -y docker.io git
sudo systemctl enable --now docker
sudo docker --version
```

## 3. Загрузить проект

```bash
sudo mkdir -p /opt
cd /opt
sudo git clone <URL_РЕПОЗИТОРИЯ> scheduler-bot
cd /opt/scheduler-bot
```

Если репозиторий приватный, заранее настройте SSH-ключ или используйте доступный вам HTTPS/SSH URL.

## 4. Подготовить конфиг и данные

```bash
sudo mkdir -p /opt/scheduler-bot/data
sudo cp config.example.yaml config.yaml
sudo nano config.yaml
```

Минимально проверьте в `config.yaml`:

```yaml
bot_token: "telegram-bot-token"
root_admin_id: 123456789
database_path: "/app/data/bot.sqlite3"
log_level: "INFO"
timezone: Europe/Moscow
```

`database_path` должен быть именно внутри `/app/data`, потому что эта директория будет смонтирована из `/opt/scheduler-bot/data`. Так база переживет пересборку образа, рестарт контейнера и перезагрузку сервера.

Если `root_admin_id` пока неизвестен, оставьте его пустым, запустите бота, отправьте ему сообщение в Telegram и посмотрите id в логах. После этого впишите id в `config.yaml` и перезапустите сервис.

## 5. Собрать Docker-образ

```bash
cd /opt/scheduler-bot
sudo docker build -t scheduler-bot:latest .
```

## 6. Создать systemd-сервис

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

## 7. Логи и управление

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

## 8. Обновление версии

```bash
cd /opt/scheduler-bot
sudo git pull
sudo docker build -t scheduler-bot:latest .
sudo systemctl restart scheduler-bot
sudo systemctl status scheduler-bot
```

База и `config.yaml` при этом остаются на сервере и не удаляются.

## 9. Backup SQLite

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

## 10. Troubleshooting

Если сервис не запускается:

```bash
sudo systemctl status scheduler-bot
sudo journalctl -u scheduler-bot -n 100 --no-pager
```

Частые причины:

- неверный `bot_token`: Telegram API будет отклонять запуск или запросы;
- пустой `root_admin_id`: бот работает в bootstrap-режиме и пишет Telegram id пользователей в лог;
- `database_path` оставлен как `bot.sqlite3`: база окажется внутри контейнера и может потеряться при пересоздании контейнера;
- не создана директория `/opt/scheduler-bot/data`: создайте ее и перезапустите сервис;
- контейнер уже существует после ручного запуска: `ExecStartPre` удаляет контейнер `scheduler-bot`, но можно проверить вручную через `sudo docker ps -a`;
- Docker не запущен: выполните `sudo systemctl enable --now docker`.
