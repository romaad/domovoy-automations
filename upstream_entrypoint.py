"""Start the pinned upstream Domovoy runtime with deployment configuration."""

import asyncio
import os

import yaml
from domovoy.core.configuration import load_main_config_from_yaml

from apps.config import load_runtime_environment
from apps.heating_helper_api import home_assistant_ws_base

load_runtime_environment()
url = os.environ.get("HA_URL")
token = os.environ.get("HA_TOKEN")
if not url or not token:
    raise ValueError("Set HA_URL and HA_TOKEN in runtime.yml or the environment")
url = home_assistant_ws_base(url)
auth_mode = os.environ.get("DOMOVOY_DASHBOARD_REQUIRE_AUTH", "true").strip().lower()
if auth_mode not in {"true", "false"}:
    raise ValueError("DOMOVOY_DASHBOARD_REQUIRE_AUTH must be true or false")
if auth_mode == "true" and not os.environ.get("DOMOVOY_DASHBOARD_TOKEN"):
    raise ValueError("Set DOMOVOY_DASHBOARD_TOKEN or explicitly disable dashboard password protection")

load_main_config_from_yaml(yaml.safe_dump({
    "app_suffix": "_upstream",
    "app_path": "/app/upstream_apps",
    "hass_url": url,
    "hass_access_token": token,
    "timezone": os.environ.get("DOMOVOY_TIMEZONE", "Europe/London"),
    "install_pip_dependencies": False,
    "logs": {"_base": {"handlers": [{"StreamLoggingHandler": {"stream": "stdout", "log_level": "info"}}]}},
}), "upstream compose environment")

from domovoy.app import start

asyncio.run(start())
