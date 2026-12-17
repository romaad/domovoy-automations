"""Dashboard for entity configuration and runtime activity."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiohttp import web
from pydantic import BaseModel

ASSETS = Path(__file__).with_name("dashboard_assets")
ENTITY_ID = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]+")


def configurable_fields(value, path=(), metadata=None, group=None):
    options = metadata if isinstance(metadata, dict) else {}
    domain = options.get("entity_domain")
    control = options.get("dashboard_control")
    if domain or control:
        yield path, value, domain, control, options.get("label"), group
    elif isinstance(value, BaseModel):
        for key, field in type(value).model_fields.items():
            yield from configurable_fields(getattr(value, key), (*path, key), field.json_schema_extra, group)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from configurable_fields(item, (*path, key), group=group)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            label = options.get("item_group")
            item_group = f"{label} {index + 1}" if label else group
            yield from configurable_fields(item, (*path, index), group=item_group)
    elif isinstance(value, str) and ENTITY_ID.fullmatch(value):
        yield path, value, value.split(".")[0], None, None, group


class Dashboard:
    def __init__(self, data_dir: Path, client, stop: asyncio.Event):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "app-config.json"
        self.log_path = data_dir / "activity.log"
        self.overrides = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.client = client
        self.stop = stop
        self.configs = {}
        self.artifacts = {}
        self.allowed_hosts = {"127.0.0.1", "localhost"}
        self.allowed_hosts.update(
            host.strip().lower() for host in os.environ.get("DOMOVOY_DASHBOARD_ALLOWED_HOSTS", "").split(",")
            if host.strip()
        )
        self.csrf = secrets.token_urlsafe()
        self.restarting = False
        self.log_handler = RotatingFileHandler(self.log_path, maxBytes=512_000, backupCount=2)
        self.log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logging.getLogger().addHandler(self.log_handler)

    def configure(self, name, config):
        if not isinstance(config, BaseModel):
            self.configs[name] = None
            return config

        saved = self.overrides.get(name, {})
        document = config.model_dump(mode="json")
        for path, default, _, _, _, _ in configurable_fields(config):
            key = json.dumps(path)
            if key in saved:
                self.set_at(document, path, saved[key])
            elif len(path) == 1 and isinstance(default, list):
                metadata = type(config).model_fields[path[0]].json_schema_extra or {}
                old_keys = [json.dumps([slot]) for slot in metadata.get("legacy_slots", [])]
                if any(old_key in saved for old_key in old_keys):
                    migrated = list(default)
                    for index, old_key in enumerate(old_keys):
                        if old_key in saved:
                            if index < len(migrated):
                                migrated[index] = saved[old_key]
                            else:
                                migrated.append(saved[old_key])
                    self.set_at(document, path, list(dict.fromkeys(value for value in migrated if value)))
        config = type(config).model_validate(document)
        self.configs[name] = config
        return config

    @staticmethod
    def set_at(document, path, value):
        for key in path[:-1]:
            document = document[key]
        document[path[-1]] = value

    @web.middleware
    async def check_host(self, request, handler):
        if request.host.rsplit(":", 1)[0].lower() not in self.allowed_hosts:
            raise web.HTTPForbidden()
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    async def overview(self, request):
        entities = [
            {"id": state.entity_id, "name": state.attributes.get("friendly_name", state.entity_id),
             "state": state.state, "updated": state.last_updated,
             "unit": state.attributes.get("unit_of_measurement", "")}
            for state in self.client.states.snapshot()
        ]
        apps = []
        for name, config in self.configs.items():
            fields = configurable_fields(config) if config else ()
            apps.append({"name": name, "artifacts": self.artifacts.get(name, []), "fields": [
                {"key": json.dumps(path), "path": path, "value": value, "domain": domain,
                 "control": control, "multiple": isinstance(value, list), "label": label, "group": group}
                for path, value, domain, control, label, group in fields
            ]})
        return web.json_response({"apps": apps, "entities": entities, "csrf": self.csrf})

    async def activity(self, request):
        return web.json_response({"lines": self.log_path.read_text().splitlines()[-120:]})

    async def save(self, request):
        if not secrets.compare_digest(request.headers.get("X-Domovoy-CSRF", ""), self.csrf):
            raise web.HTTPForbidden()
        if self.restarting:
            raise web.HTTPConflict(text="Configuration is already applying.")
        name = request.match_info["name"]
        config = self.configs.get(name)
        if config is None:
            raise web.HTTPNotFound()
        try:
            changes = await request.json()
        except (ValueError, TypeError) as exc:
            raise web.HTTPBadRequest(text="Expected a JSON object.") from exc
        if not isinstance(changes, dict) or not changes:
            raise web.HTTPBadRequest(text="Change a setting before saving.")
        document = config.model_dump(mode="json")
        fields = {json.dumps(path): (path, current, domain, control)
                  for path, current, domain, control, _, _ in configurable_fields(config)}
        if self.restarting:
            raise web.HTTPConflict(text="Configuration is already applying.")
        for key, value in changes.items():
            if key not in fields:
                raise web.HTTPBadRequest(text="Unknown setting.")
            path, current, domain, control = fields[key]
            if control == "interval":
                if type(value) is not int or value < 60:
                    raise web.HTTPBadRequest(text="The refresh interval must be at least one minute.")
                self.set_at(document, path, value)
                continue
            if control == "boolean":
                if type(value) is not bool:
                    raise web.HTTPBadRequest(text="Expected an on or off setting.")
                self.set_at(document, path, value)
                continue
            if value == current:
                continue
            multiple = isinstance(current, list)
            if isinstance(value, list) != multiple:
                raise web.HTTPBadRequest(text="Invalid entity selection.")
            requested = value if multiple else [value]
            previous = current if multiple else [current]
            if any(not isinstance(entity, str) for entity in requested):
                raise web.HTTPBadRequest(text="Invalid entity selection.")
            if len(requested) != len(set(requested)):
                raise web.HTTPBadRequest(text="Choose each entity only once.")
            for entity in requested:
                if (entity not in previous and
                        (not entity.startswith(domain + ".") or not ENTITY_ID.fullmatch(entity)
                         or await self.client.states.get(entity) is None)):
                    raise web.HTTPBadRequest(text=f"Choose an existing {domain} entity.")
            self.set_at(document, path, value)
        type(config).model_validate(document)

        updated = {**self.overrides, name: {**self.overrides.get(name, {}), **changes}}
        fd, temporary_path = tempfile.mkstemp(dir=self.path.parent)
        with os.fdopen(fd, "w") as file:
            json.dump(updated, file, indent=2)
        os.replace(temporary_path, self.path)
        self.restarting = True
        logging.getLogger("domovoy.dashboard").info("Saved configuration for %s", name)
        asyncio.get_running_loop().call_later(0.5, self.stop.set)
        return web.json_response({"saved": True})

    async def index(self, request):
        return web.FileResponse(ASSETS / "index.html")

    async def start(self, host, port):
        app = web.Application(middlewares=[self.check_host], client_max_size=32_768)
        app.router.add_get("/", self.index)
        app.router.add_static("/assets", ASSETS)
        app.router.add_get("/api/overview", self.overview)
        app.router.add_get("/api/activity", self.activity)
        app.router.add_put("/api/apps/{name}", self.save)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, host, port).start()

    async def close(self):
        if hasattr(self, "runner"):
            await self.runner.cleanup()
        logging.getLogger().removeHandler(self.log_handler)
        self.log_handler.close()
