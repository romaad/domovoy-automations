"""Domovoy runtime entrypoint: connect to HA, load apps, dispatch callbacks."""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from apps.config import load_runtime_environment

from .applications import HassApi, REGISTRY
from .dashboard import Dashboard
from .hass import HASSClient
from .loader import import_apps, load_config, to_ws_url

log = logging.getLogger("domovoy")


async def main() -> None:
    logging.basicConfig(level=os.environ.get("DOMOVOY_LOG_LEVEL", "INFO"),
                        stream=sys.stdout, force=True,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    load_runtime_environment()
    config_path = os.environ.get("DOMOVOY_CONFIG", "config.yml")
    cfg = load_config(config_path)
    app_path = os.environ.get("DOMOVOY_APP_PATH", cfg.get("app_path", "apps"))
    suffix = cfg.get("app_suffix", "_apps")
    whitelist = [a for a in os.environ.get("DOMOVOY_APPS", "").split(",") if a]

    token = cfg.get("hass_access_token")
    if not token:
        raise SystemExit("no hass_access_token (config.yml or DOMOVOY_HASS_ACCESS_TOKEN)")
    ws_url = to_ws_url(cfg.get("hass_url", "http://homeassistant.example:8123"))

    import_apps(app_path, suffix=suffix, whitelist=whitelist or None)
    log.info("loaded %d registered app(s)", len(REGISTRY))

    client = HASSClient(ws_url, token)
    stop = asyncio.Event()
    dashboard = None
    dashboard_port = int(os.environ.get("DOMOVOY_DASHBOARD_PORT", "0"))
    if dashboard_port:
        dashboard = Dashboard(Path(os.environ.get("DOMOVOY_DATA_DIR", "data")), client, stop)
    try:
        await client.start()
        log.info("connected to %s", ws_url)

        notify_targets_env = os.environ.get("DOMOVOY_NOTIFY_TARGETS")
        notify_target_env = os.environ.get("DOMOVOY_NOTIFY_TARGET")
        notify_target_extra_env = os.environ.get("DOMOVOY_NOTIFY_TARGET_EXTRA")

        for entry in REGISTRY:
            app_name = entry["name"]
            app_log = logging.getLogger(app_name)
            config = entry["config"]
            if hasattr(config, "notify_targets"):
                if notify_targets_env:
                    targets = [value.strip() for value in notify_targets_env.split(",") if value.strip()]
                else:
                    targets = list(config.notify_targets)
                    for index, override in enumerate((notify_target_env, notify_target_extra_env)):
                        if override:
                            if index < len(targets):
                                targets[index] = override
                            else:
                                targets.append(override)
                config.notify_targets = list(dict.fromkeys(targets))
            else:
                if notify_target_env and getattr(config, "notify_target", None):
                    config.notify_target = notify_target_env
                if notify_target_extra_env and getattr(config, "notify_target_extra", None):
                    config.notify_target_extra = notify_target_extra_env
            if dashboard:
                config = dashboard.configure(app_name, config)
            app = entry["class"](hass=HassApi(client), log=app_log, config=config)
            artifacts = []
            for artifact in app.artifacts:
                entity_id = await artifact.ensure(client, app_name)
                app.artifact_entities[artifact.name] = entity_id
                artifacts.append({"label": artifact.label, "entity_id": entity_id})
            if dashboard:
                dashboard.artifacts[app_name] = artifacts
            await app.initialize()
            log.info("initialized app: %s", app_name)

        if dashboard:
            await dashboard.start(os.environ.get("DOMOVOY_DASHBOARD_HOST", "127.0.0.1"), dashboard_port)
            log.info("dashboard listening on port %d", dashboard_port)

        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:
                pass
        stop_task = asyncio.create_task(stop.wait())
        disconnect_task = asyncio.create_task(client.wait_disconnected())
        try:
            await asyncio.wait((stop_task, disconnect_task), return_when=asyncio.FIRST_COMPLETED)
            if disconnect_task.done():
                await disconnect_task
                raise ConnectionError("Home Assistant websocket disconnected")
        finally:
            stop_task.cancel()
            disconnect_task.cancel()
            await asyncio.gather(stop_task, disconnect_task, return_exceptions=True)
    finally:
        if dashboard:
            await dashboard.close()
        await client.stop()


if __name__ == "__main__":
    asyncio.run(main())
