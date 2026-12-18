"""Config + app loading for the domovoy runtime."""
from __future__ import annotations

import importlib.util
import os
import sys
from typing import List, Optional

import yaml


def load_config(path: str) -> dict:
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    # The repo config.yml targets HAOS (/config/apps). When running standalone
    # (Docker) there is no HA config dir, so repoint to the bundled apps dir.
    if raw.get("app_path", "").startswith("/config/"):
        raw["app_path"] = os.environ.get("DOMOVOY_APP_PATH", "apps")
    # Env overrides (so secrets stay out of the repo)
    url_env = os.environ.get("DOMOVOY_HASS_URL") or os.environ.get("HA_URL")
    if url_env:
        raw["hass_url"] = url_env
    tok_env = os.environ.get("DOMOVOY_HASS_ACCESS_TOKEN") or os.environ.get("HA_TOKEN")
    if tok_env:
        raw["hass_access_token"] = tok_env
    return raw


def to_ws_url(hass_url: str) -> str:
    url = hass_url.strip()
    if url.startswith("wss://"):
        base = url
    elif url.startswith("ws://"):
        base = url
    elif url.startswith("https://"):
        base = "wss://" + url[len("https://"):]
    elif url.startswith("http://"):
        base = "ws://" + url[len("http://"):]
    else:
        raise ValueError(f"unsupported hass_url: {hass_url}")
    base = base.rstrip("/")
    if base.endswith("/api/websocket"):
        return base
    return base + "/api/websocket"


def import_apps(app_path: str, suffix: str = "_apps",
                whitelist: Optional[List[str]] = None) -> None:
    """Import app modules so their register_app() calls populate the registry."""
    if not os.path.isdir(app_path):
        raise FileNotFoundError(f"app_path not found: {app_path}")
    for fn in sorted(os.listdir(app_path)):
        if not fn.endswith(".py") or fn.startswith("_"):
            continue
        name = fn[:-3]
        if whitelist:
            if name not in whitelist:
                continue
        elif not name.endswith(suffix):
            continue
        spec = importlib.util.spec_from_file_location(name, os.path.join(app_path, fn))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
