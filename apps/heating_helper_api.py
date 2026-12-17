"""Home Assistant helper configuration flows used by heating."""

from yarl import URL


def home_assistant_ws_base(value: str) -> str:
    """Normalize the HTTP or WebSocket URL used by either runtime."""
    url = URL(value.strip().rstrip("/"))
    scheme = {"http": "ws", "https": "wss", "ws": "ws", "wss": "wss"}.get(url.scheme)
    if scheme is None or not url.host:
        raise ValueError("Home Assistant URL must use http, https, ws, or wss")
    return str(url.with_scheme(scheme).with_path(url.path.removesuffix("/api/websocket"))).rstrip("/")


class HeatingHelperApi:
    async def create_template_binary_sensor(self, name: str, template: str) -> str:
        return await self.create_config_entry("template", [
            {"next_step_id": "binary_sensor"},
            {"name": name, "state": template},
        ])

    async def create_config_entry(self, handler: str, steps: list[dict]) -> str:
        headers = {"Authorization": f"Bearer {self.token}"}
        base = URL(self.ws_url)
        scheme = "https" if base.scheme == "wss" else "http"
        url = base.with_scheme(scheme).with_path("/api/config/config_entries/flow")

        async def submit(target, payload):
            async with self._session.post(target, json=payload, headers=headers) as response:
                response.raise_for_status()
                return await response.json()

        result = await submit(url, {"handler": handler})
        flow_url = url / result["flow_id"]
        completed = False
        try:
            for payload in steps:
                result = await submit(flow_url, payload)
                if result.get("errors"):
                    raise RuntimeError(f"Home Assistant rejected {handler} configuration: {result['errors']}")
            if result.get("type") != "create_entry":
                raise RuntimeError(f"Home Assistant did not complete {handler} configuration")
            completed = True
            return result["result"]["entry_id"]
        finally:
            if not completed:
                async with self._session.delete(flow_url, headers=headers):
                    pass

    async def ensure_history_stats_window(self, entry_id: str, start: str, end: str):
        await self.ensure_options(entry_id, {"start": start, "end": end})

    async def ensure_options(self, entry_id: str, values: dict):
        headers = {"Authorization": f"Bearer {self.token}"}
        base = URL(self.ws_url)
        url = base.with_scheme("https" if base.scheme == "wss" else "http").with_path(
            "/api/config/config_entries/options/flow"
        )
        async with self._session.post(url, json={"handler": entry_id}, headers=headers) as response:
            response.raise_for_status()
            flow = await response.json()
        flow_url = url / flow["flow_id"]
        completed = False
        try:
            existing = {field["name"]: field.get("description", {}).get("suggested_value")
                        for field in flow["data_schema"]}
            if all(existing.get(key) == value for key, value in values.items()):
                return
            async with self._session.post(flow_url, json=values,
                                          headers=headers) as response:
                response.raise_for_status()
                result = await response.json()
            if result.get("type") != "create_entry":
                raise RuntimeError(f"Home Assistant rejected helper options: {result.get('errors')}")
            completed = True
        finally:
            if not completed:
                async with self._session.delete(flow_url, headers=headers):
                    pass
