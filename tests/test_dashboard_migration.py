"""Exercise the heating app lifecycle with a local dashboard and no HA connection."""

import logging
import os
from datetime import UTC
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import TestClient, TestServer
from domovoy.core.app_infra import AppStatus
from domovoy.mixins.dashboard import DashboardServer, DashboardServerConfig, set_dashboard_server


class DashboardMigrationTests(IsolatedAsyncioTestCase):
    async def test_saved_schedule_and_dashboard_lifecycle(self):
        with patch.dict(os.environ, HEATING_CONFIG_FILE="/app/heating.example.yml"), patch(
            "domovoy.applications.registration.register_app"
        ):
            from upstream_apps import heating_upstream as heating

        defaults = heating.load_heating_config(Path("/app/heating.example.yml"))
        directory = self.enterContext(TemporaryDirectory())
        path = Path(directory) / "web-ui.json"
        app_name = "home_heating_control"
        rows = [
            {"name": "Morning", "enabled": False, "cron": "0 7 * * *", "targets": {"climate.bedroom": 19}},
            {"weekday": 2, "time": "08:30", "temperature": 20},
        ]
        config = DashboardServerConfig(settings_file=path, require_auth=False)
        DashboardServer(config).settings.save(app_name, {"schedule": rows})
        server = DashboardServer(config)
        set_dashboard_server(server)
        self.addCleanup(set_dashboard_server, None)
        self.enterContext(patch.object(server, "start", AsyncMock()))
        self.enterContext(patch.dict(os.environ, HA_URL="ws://localhost:8123", HA_TOKEN="example"))
        self.enterContext(patch.object(heating, "get_main_config", return_value=Mock(get_timezone=lambda: UTC)))
        self.enterContext(patch.object(heating.HeatingController, "initialize", AsyncMock()))
        self.enterContext(patch("apps.heating_artifacts.Artifact.ensure", AsyncMock(return_value="sensor.test")))
        logger = logging.Logger("test-heating")
        log = SimpleNamespace(_wrapper=SimpleNamespace(logger=logger))
        meta = Mock(get_app_name=lambda: app_name, get_status=lambda: AppStatus.RUNNING)
        callbacks = Mock()
        hass = Mock(get_all_entities=lambda: [])
        app = heating.HeatingControlApp(defaults, meta, log, callbacks, hass, Mock(), Mock(), Mock())
        async with TestClient(TestServer(server.application())) as client:
            await super(heating.HeatingControlApp, app).initialize()
            try:
                await app.initialize()
                self.assertEqual(app.config.schedule, rows)
                self.assertEqual(defaults.schedule, [])
                self.assertEqual(len(logger.handlers), 1)
                callbacks.run_every.assert_called_once()
                response = await client.get(f"/dashboard/api/apps/{app_name}")
                data = await response.json()
                self.assertEqual(data["title"], "Home heating")
                schedule = next(field for field in data["fields"] if field["name"] == "schedule")
                self.assertEqual(schedule["value"], rows)
                self.assertEqual(len(schedule["setpoint_entities"]), 2)
            finally:
                await app.finalize()
            self.assertEqual(logger.handlers, [])
            self.assertEqual(await (await client.get("/dashboard/api/apps")).json(), [])
