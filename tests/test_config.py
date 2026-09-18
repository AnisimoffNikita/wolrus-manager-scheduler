from app.config import load_config


def test_load_config_reads_runtime_settings(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
bot_token: "123:ABC"
root_admin_id: 42
database_path: "/app/data/bot.sqlite3"
log_level: "debug"
timezone: Europe/Moscow
service:
  - name: "4.0"
    day: 7
    times:
      - "17:30"
    roles:
      - админ
""",
        encoding="utf-8",
    )

    config = load_config(config_path)

    assert config.bot_token == "123:ABC"
    assert config.root_admin_id == 42
    assert config.database_path == "/app/data/bot.sqlite3"
    assert config.log_level == "DEBUG"
    assert config.services[0].name == "4.0"

