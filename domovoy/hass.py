"""Minimal Home Assistant websocket client with the callback API domovoy apps use."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import aiohttp
from apps.heating_helper_api import HeatingHelperApi

class CommandError(RuntimeError):
    def __init__(self, error):
        super().__init__(f"Home Assistant command failed: {error}")
        self.code = error.get("code")


log = logging.getLogger("domovoy.hass")


@dataclass
class State:
    entity_id: str
    state: str
    attributes: dict = field(default_factory=dict)
    last_updated: str | None = None

    def get(self, key, default=None):  # convenience
        return self.attributes.get(key, default)


class Callbacks:
    """listen_state(entity_id, callback, new=None, old=None, duration=None)
    run_every(period=seconds, callback=kwargs_callback)
    """

    def __init__(self, client: "HASSClient"):
        self._client = client
        self._listeners: list[dict] = []
        self._duration_tasks: dict[tuple, asyncio.Task] = {}

    def listen_state(self, entity_id: str, callback: Callable, new: Optional[str] = None,
                     old: Optional[str] = None, duration: Optional[float] = None, **kwargs):
        self._listeners.append({
            "entity_id": entity_id,
            "callback": callback,
            "new": new,
            "old": old,
            "duration": duration,
        })
        log.debug("listen_state registered: %s new=%s duration=%s", entity_id, new, duration)

    def run_every(self, period: float, callback: Callable, **kwargs):
        asyncio.get_event_loop().create_task(self._periodic(period, callback))

    async def _periodic(self, period: float, callback: Callable):
        while True:
            await asyncio.sleep(period)
            try:
                await callback({})
            except Exception:
                log.exception("periodic callback failed")

    async def dispatch(self, entity_id: str, old: Optional[str], new: Optional[str]):
        for li in self._listeners:
            if li["entity_id"] != entity_id:
                continue
            key = (id(li), entity_id)
            # cancel pending duration timer if state moved away from the trigger state
            if li["duration"] is not None and li["new"] is not None and new != li["new"]:
                task = self._duration_tasks.pop(key, None)
                if task:
                    task.cancel()
                continue
            if li["new"] is not None and new != li["new"]:
                continue
            if li["old"] is not None and old != li["old"]:
                continue
            if li["duration"] is not None:
                task = asyncio.get_event_loop().create_task(self._delayed(li, entity_id, old, new))
                self._duration_tasks[key] = task
            else:
                try:
                    await li["callback"](entity_id, old, new)
                except Exception:
                    log.exception("listen_state callback failed for %s", entity_id)

    async def _delayed(self, li: dict, entity_id: str, old, new):
        try:
            await asyncio.sleep(li["duration"])
        except asyncio.CancelledError:
            return
        self._duration_tasks.pop((id(li), entity_id), None)
        try:
            await li["callback"](entity_id, old, new)
        except Exception:
            log.exception("duration callback failed for %s", entity_id)


class HASSClient(HeatingHelperApi):
    def __init__(self, ws_url: str, token: str):
        self.ws_url = ws_url
        self.token = token
        self.callbacks = Callbacks(self)
        self._states: dict[str, State] = {}
        self._pending: dict[int, asyncio.Future] = {}
        self._mid = 0
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws = None
        self._reader_task = None
        self._dispatch_task = None
        self._state_changes = asyncio.Queue()
        self.states = HASSClient.StatesFacade(self)
        self.services = HASSClient.ServicesFacade(self)

    # --- connection ----------------------------------------------------
    async def start(self):
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        self._ws = await self._session.ws_connect(self.ws_url, heartbeat=30)
        msg = await self._recv_json()
        if msg.get("type") != "auth_required":
            raise RuntimeError(f"unexpected first message: {msg}")
        await self._send({"type": "auth", "access_token": self.token})
        msg = await self._recv_json()
        if msg.get("type") != "auth_ok":
            raise RuntimeError(f"auth failed: {msg}")

        self._reader_task = asyncio.create_task(self._pump())
        states = await self._command("get_states")
        for s in states:
            self._states[s["entity_id"]] = State(
                s["entity_id"], s["state"], s.get("attributes", {}), s.get("last_updated")
            )
        log.info("loaded %d initial states", len(self._states))

        await self._command("subscribe_events", event_type="state_changed")
        self._dispatch_task = asyncio.create_task(self._dispatch_state_changes())

    async def command(self, command: str, **payload):
        return await self._command(command, **payload)

    async def wait_disconnected(self):
        await asyncio.shield(self._reader_task)

    async def stop(self):
        tasks = [task for task in (self._dispatch_task, self._reader_task) if task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._ws:
            await self._ws.close()
        if self._session:
            await self._session.close()

    # --- messaging -----------------------------------------------------
    def _next_id(self) -> int:
        self._mid += 1
        return self._mid

    async def _send(self, payload: dict):
        await self._ws.send_json(payload)

    async def _recv_json(self) -> dict:
        msg = await asyncio.wait_for(self._ws.receive(), timeout=15)
        if msg.type != aiohttp.WSMsgType.TEXT:
            raise RuntimeError(f"unexpected ws message: {msg.type}")
        return msg.json()

    async def _command(self, type_: str, **kwargs) -> Any:
        mid = self._next_id()
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending[mid] = fut
        try:
            await self._send({"id": mid, "type": type_, **kwargs})
            return await asyncio.wait_for(fut, timeout=15)
        finally:
            self._pending.pop(mid, None)

    async def _pump(self):
        try:
            async for msg in self._ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = msg.json()
                mtype = data.get("type")
                if mtype == "result":
                    fut = self._pending.pop(data.get("id"), None)
                    if fut and not fut.done():
                        if data.get("success"):
                            fut.set_result(data.get("result"))
                        else:
                            fut.set_exception(CommandError(data.get("error") or {}))
                elif mtype == "event":
                    ev = data.get("event", {})
                    if ev.get("event_type") == "state_changed":
                        self._on_state_changed(ev.get("data", {}))
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionError("Home Assistant websocket disconnected"))

    def _on_state_changed(self, data: dict):
        entity_id = data.get("entity_id")
        new = data.get("new_state")
        old = data.get("old_state")
        new_state_str = new.get("state") if new else None
        old_state_str = old.get("state") if old else None
        if new:
            self._states[entity_id] = State(
                entity_id, new_state_str, new.get("attributes", {}), new.get("last_updated")
            )
        else:
            self._states.pop(entity_id, None)
        self._state_changes.put_nowait((entity_id, old_state_str, new_state_str))

    async def _dispatch_state_changes(self):
        while True:
            change = await self._state_changes.get()
            await self.callbacks.dispatch(*change)

    # --- app-facing facades ---------------------------------------------
    class StatesFacade:
        def __init__(self, client):
            self._client = client

        async def get(self, entity_id: str) -> Optional[State]:
            return self._client._states.get(entity_id)

        def snapshot(self) -> list[State]:
            return list(self._client._states.values())

    class ServicesFacade:
        def __init__(self, client):
            self._client = client

        async def call(self, domain: str, service: str, service_data: dict | None = None,
                       target: dict | None = None):
            data = dict(service_data or {})
            # Allow apps to pass target inside service_data (legacy domovoy style)
            if target is None and isinstance(data.get("target"), (list, dict, str)):
                t = data.pop("target")
                target = {"entity_id": t} if isinstance(t, str) else (
                    {"entity_id": t} if isinstance(t, list) else t)
            payload = {"domain": domain, "service": service, "service_data": data}
            if target:
                payload["target"] = target
            await self._client._command("call_service", **payload)
