"""Load deployment settings and app mappings from mounted YAML files."""

import os
from pathlib import Path

import yaml


def read_mapping(path: Path) -> dict:
    values = yaml.safe_load(path.read_text())
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return values


def load_runtime_environment() -> None:
    path = Path(os.environ.get("DOMOVOY_RUNTIME_CONFIG", "/config/local/runtime.yml"))
    if not path.is_file():
        return
    values = read_mapping(path)
    for key in (
        "HA_URL", "HA_TOKEN", "DOMOVOY_TIMEZONE", "DOMOVOY_DASHBOARD_TOKEN",
        "DOMOVOY_DASHBOARD_REQUIRE_AUTH", "SHUF_ALERTS_TELEGRAM_CHAT_ID",
        "SHUF_ALERTS_MQTT_TOPIC",
    ):
        value = values.get(key)
        if value is not None:
            os.environ[key] = str(value)


def bundled_app_config(app_name: str) -> dict:
    path = Path(os.environ.get("DOMOVOY_BUNDLED_APPS_CONFIG", "/config/local/apps.yml"))
    config = read_mapping(path).get(app_name)
    if not isinstance(config, dict):
        raise ValueError(f"Add a {app_name} mapping to {path}")
    return config
