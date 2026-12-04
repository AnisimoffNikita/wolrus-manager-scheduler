from app.config import load_config


def test_load_config_reads_runtime_settings(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
bot_token: "123:ABC"
ai-tunnel-key: "example-ai-key"
root_admin_id: 42
database_path: "/app/data/bot.sqlite3"
sqlite_path: "/app/data/scheduler-ai.sqlite3"
log_level: "debug"
timezone: Europe/Moscow
ai:
  model: configured-model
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
    assert config.aitunnel_api_key == "example-ai-key"
    assert config.root_admin_id == 42
    assert config.sqlite_path == "/app/data/scheduler-ai.sqlite3"
    assert config.ai_model == "configured-model"
    assert config.log_level == "DEBUG"
    assert config.services[0].name == "4.0"
    assert "example-ai-key" not in repr(config)
    assert "123:ABC" not in repr(config)

