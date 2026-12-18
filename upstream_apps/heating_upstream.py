"""Run the heating controller on upstream Domovoy."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path

import aiohttp
import yaml
from domovoy.applications import AppBase, AppConfigBase
from domovoy.mixins.dashboard import (
    AppDashboard, DashboardArtifact, DashboardConfig, DashboardHistoryFunction, DashboardMixin,
    WeeklySetpoint, validate_weekly_setpoints,
)
from domovoy.applications.registration import register_app
from domovoy.applications.types import Interval
from domovoy.core.configuration import get_main_config
from domovoy.plugins.hass.dashboards import LovelaceCardUpdate, LovelaceDashboard
from domovoy.plugins.hass.domains import get_type_instance_for_entity_id
from domovoy.plugins.hass.exceptions import HassUnknownEntityError

from apps.heating_artifacts import heating_artifacts
from apps.heating_control import HeatingController
from apps.heating_helper_api import HeatingHelperApi, home_assistant_ws_base
from upstream_apps.trv_history import trv_history
from upstream_apps.trv_schedule import TRVSchedule


@dataclass(frozen=True, kw_only=True)
class TRVConfig:
    climate_entity: str = field(metadata={"dashboard": DashboardConfig(
        label="Radiator thermostat", domains=("climate",),
    )})
    temp_sensor: str = field(metadata={"dashboard": DashboardConfig(
        label="Room temperature sensor", domains=("sensor",),
    )})
    update_interval_seconds: int = field(metadata={"dashboard": DashboardConfig(
        label="Refresh interval (seconds)", minimum=60,
    )})
    update_on_sensor_change: bool = field(default=False, metadata={"dashboard": DashboardConfig(
        label="Send on room temperature changes",
    )})

    def __post_init__(self):
        if self.update_interval_seconds < 60:
            raise ValueError("TRV refresh interval must be at least 60 seconds")


@dataclass(frozen=True, kw_only=True)
class HeatingConfig(AppConfigBase):
    demand_thermostats: list[str] = field(metadata={"dashboard": DashboardConfig(
        label="Thermostats that can request heat", domains=("climate",),
    )})
    boiler_switch_entity: str = field(metadata={"dashboard": DashboardConfig(
        label="Boiler switch", domains=("switch",),
    )})
    boiler_return_temp_sensor: str = field(metadata={"dashboard": DashboardConfig(
        label="Boiler return temperature", domains=("sensor",),
    )})
    boiler_target_temp_input: str = field(metadata={"dashboard": DashboardConfig(
        label="Boiler flow temperature setpoint", domains=("input_number",),
    )})
    trvs: list[TRVConfig] = field(default_factory=list, metadata={"dashboard": DashboardConfig(label="TRV")})
    notify_targets: list[str] = field(default_factory=list, metadata={"dashboard": DashboardConfig(
        label="Notification recipients", domains=("notify",),
    )})
    schedule: list[WeeklySetpoint] = field(default_factory=list, metadata={"dashboard": DashboardConfig(
        label="TRV schedule", weekly_setpoints=True, setpoint_entities_from=("trvs", "climate_entity"),
    )})
    legacy_heating_enabled_entity: str | None = None
    mqtt_topic: str = "ebusd/bai/SetMode/set"
    boiler_update_interval_seconds: int = 600

    def __post_init__(self):
        heating_artifacts(self.demand_thermostats)
        validate_weekly_setpoints(self.schedule, {trv.climate_entity for trv in self.trvs})
        if self.boiler_update_interval_seconds <= 0:
            raise ValueError("Boiler refresh interval must be positive")


class HeatingHomeAssistant(HeatingHelperApi):
    """Adapt the controller to upstream state, service, and dashboard APIs."""

    def __init__(self, hass, ws_url, token):
        self.hass = hass
        self.ws_url = home_assistant_ws_base(ws_url)
        self.token = token
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        self.states = self
        self.services = self

    async def close(self):
        await self._session.close()

    async def get(self, entity_id):
        try:
            return self.hass.get_full_state(get_type_instance_for_entity_id(entity_id))
        except HassUnknownEntityError:
            return None

    async def command(self, name, **data):
        return await self.hass.send_raw_command(name, data)

    async def call(self, domain, service, service_data=None, target=None):
        data = dict(service_data or {})
        if target:
            ids = target["entity_id"]
            data["entity_id"] = (
                [get_type_instance_for_entity_id(entity) for entity in ids]
                if isinstance(ids, list) else get_type_instance_for_entity_id(ids)
            )
        return await self.hass.call_service(f"{domain}.{service}", throw_on_error=True, **data)

    async def publish_heating_dashboard(self, config, report):
        await self.hass.dashboards.ensure(LovelaceDashboard(
            url_path="domovoy-heating", title="Home Heating", icon="mdi:radiator", config=config,
        ))
        for url in ("dashboard-heating", "domovoy-heating"):
            await self.hass.dashboards.update_card(LovelaceCardUpdate(
                dashboard_path=url,
                card_type=report["type"],
                title=report["title"],
                properties={"content": report["content"]},
            ))


class ScheduledCallback:
    """Upstream's scheduler invokes a bound app callback."""

    def __init__(self, callback):
        self.callback = callback

    async def invoke(self):
        await self.callback()


class HeatingCallbacks:
    def __init__(self, callbacks):
        self.callbacks = callbacks

    def run_every(self, *, period, callback):
        self.callbacks.run_every(
            Interval(seconds=period),
            ScheduledCallback(callback).invoke,
            start=datetime.now(UTC) + timedelta(seconds=period),
        )

    def listen_state(self, *, entity_id, callback):
        async def changed(entity_id, old, new):
            await callback(str(entity_id), old, new)

        self.callbacks.listen_state(get_type_instance_for_entity_id(entity_id), changed)


class HeatingLog:
    def __init__(self, log):
        self.log = log

    def info(self, message, *args):
        self.log.info(message % args if args else message)

    def warning(self, message, *args):
        self.log.warning(message % args if args else message)

    def exception(self, message, *args):
        self.log.exception(message % args if args else message, exc_info=True)


class HeatingControlApp(DashboardMixin, AppBase[HeatingConfig]):
    dashboard_options = AppDashboard(title="Home heating", show_logs=True)
    bridge = None
    available_artifacts: tuple[DashboardArtifact, ...] = ()

    async def initialize(self):
        await super().initialize()
        self.bridge = HeatingHomeAssistant(self.hass, os.environ["HA_URL"], os.environ["HA_TOKEN"])
        artifacts = {}
        rows = []
        for spec in heating_artifacts(self.config.demand_thermostats, self.config.legacy_heating_enabled_entity):
            entity = await spec.ensure(self.bridge, self.meta.get_app_name())
            artifacts[spec.name] = entity
            rows.append(DashboardArtifact(entity_id=entity, label=spec.label))
        self.available_artifacts = tuple(rows)
        controller = HeatingController(
            self.config, self.bridge, HeatingCallbacks(self.callbacks), HeatingLog(self.log), artifacts,
        )
        await controller.initialize()
        if self.config.schedule:
            timezone = get_main_config().get_timezone()
            schedule = TRVSchedule(
                self.config.schedule, [trv.climate_entity for trv in self.config.trvs],
                self.bridge, HeatingLog(self.log), lambda: datetime.now(timezone),
                notify=controller.notify,
            )
            self.callbacks.run_every(Interval(seconds=15), schedule.tick, start="now")

    def get_dashboard_artifacts(self) -> tuple[DashboardArtifact, ...]:
        return self.available_artifacts

    def get_dashboard_history(self, entity_id: str) -> DashboardHistoryFunction | None:
        if entity_id in self.config.demand_thermostats or any(trv.climate_entity == entity_id for trv in self.config.trvs):
            return trv_history
        return None

    async def finalize(self):
        try:
            if self.bridge is not None:
                await self.bridge.close()
        finally:
            await super().finalize()


def load_heating_config(path: Path) -> HeatingConfig:
    data = yaml.safe_load(path.read_text())
    return HeatingConfig(**{**data, "trvs": [TRVConfig(**item) for item in data.get("trvs", [])]})


register_app(
    app_class=HeatingControlApp,
    app_name="home_heating_control",
    config=load_heating_config(Path(os.environ.get("HEATING_CONFIG_FILE", "/config/heating.yml"))),
)
