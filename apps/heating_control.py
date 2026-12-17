"""Heating behavior shared by the existing and upstream runtimes."""

import asyncio
import math
from dataclasses import dataclass

from apps.heating_report import first_weekday, weekly_report_card


@dataclass(frozen=True)
class TRVEntities:
    local_temp_sensor: str | None
    external_temp_input: str
    temperature_source_entity: str | None
    use_centidegrees: bool



class HeatingController:
    def __init__(self, config, hass, callbacks, log, artifact_entities):
        self.config = config
        self.hass = hass
        self.callbacks = callbacks
        self.log = log
        self.artifact_entities = artifact_entities

    @property
    def heating_enabled_entity(self) -> str:
        return self.artifact_entities["heating_enabled"]

    @property
    def heating_required_entity(self) -> str:
        return self.artifact_entities["heating_required"]

    async def initialize(self):
        self._boiler_lock = asyncio.Lock()
        for entity_id in (self.heating_enabled_entity, self.heating_required_entity):
            self.callbacks.listen_state(entity_id=entity_id, callback=self.check_heating_state)

        self.callbacks.listen_state(
            entity_id=self.config.boiler_target_temp_input,
            callback=self.update_boiler_temp,
        )
        self.callbacks.run_every(
            period=self.config.boiler_update_interval_seconds,
            callback=self.update_boiler_temp,
        )

        await self.check_heating_state()

        registry = await self.hass.command("config/entity_registry/list")
        for trv in self.config.trvs:
            entities = self.discover_trv(trv.climate_entity, registry)
            if entities is None:
                self.log.warning("No supported external temperature input for %s", trv.climate_entity)
                continue
            self.log.info("Resolved %s to %s", trv.climate_entity, entities)
            updater = self.make_trv_updater(trv, entities)
            await updater()
            self.callbacks.run_every(period=trv.update_interval_seconds, callback=updater)
            self.callbacks.listen_state(
                entity_id=trv.temp_sensor,
                callback=self.make_room_sensor_listener(trv, updater),
            )

        self._report_weekday = None
        await self.refresh_weekly_report()
        self.callbacks.run_every(period=300, callback=self.refresh_weekly_report)

    async def refresh_weekly_report(self, *_):
        try:
            weekday = await first_weekday(self.hass)
            if weekday == self._report_weekday:
                return
            report = await weekly_report_card(
                self.hass, self.heating_required_entity, self.config.boiler_switch_entity, weekday
            )
            await self.hass.publish_heating_dashboard(self.heating_dashboard(report), report)
            self._report_weekday = weekday
        except Exception:
            self.log.exception("Could not refresh the Home Assistant heating report")

    @staticmethod
    def discover_trv(climate_entity: str, registry: list[dict]) -> TRVEntities | None:
        valve = next((entry for entry in registry if entry["entity_id"] == climate_entity), None)
        if not valve or not valve["device_id"]:
            return None
        siblings = [
            entry for entry in registry
            if entry["device_id"] == valve["device_id"] and not entry.get("disabled_by")
        ]

        def find(domain, feature):
            matches = [
                entry["entity_id"] for entry in siblings
                if entry["entity_id"].startswith(domain + ".") and (
                    entry["entity_id"].endswith("_" + feature)
                    or entry.get("translation_key") == feature
                    or entry.get("unique_id", "").endswith(f"_{feature}_zigbee2mqtt")
                )
            ]
            return matches[0] if len(matches) == 1 else None

        decimal_input = find("number", "external_temperature_input")
        centidegree_input = find("number", "external_measured_room_sensor")
        if bool(decimal_input) == bool(centidegree_input):
            return None
        return TRVEntities(
            local_temp_sensor=find("sensor", "local_temperature"),
            external_temp_input=decimal_input or centidegree_input,
            temperature_source_entity=find("select", "temperature_sensor_select"),
            use_centidegrees=centidegree_input is not None,
        )

    def heating_dashboard(self, report) -> dict:
        controls = [
            {"entity": self.heating_enabled_entity, "name": "Heating enabled"},
            {"entity": self.heating_required_entity, "name": "Heating demand"},
        ]
        thermostat_ids = dict.fromkeys([*(trv.climate_entity for trv in self.config.trvs), *(self.config.demand_thermostats or [])])
        thermostats = [{"type": "thermostat", "entity": entity_id} for entity_id in thermostat_ids]
        temperatures = list(dict.fromkeys(trv.temp_sensor for trv in self.config.trvs))
        return {"views": [
                {"title": "Heating", "path": "heating", "icon": "mdi:radiator", "cards": [
                    {"type": "entities", "title": "Heating controls", "show_header_toggle": False,
                     "entities": controls},
                    {"type": "history-graph", "title": "Heating and boiler history", "hours_to_show": 24,
                     "entities": [
                         *controls,
                         {"entity": self.config.boiler_switch_entity, "name": "Boiler RT"},
                     ]},
                    report,
                    *thermostats,
                    {"type": "history-graph", "title": "Room temperatures", "entities": temperatures},
                ]},
        ]}

    async def check_heating_state(self, *_):
        async with self._boiler_lock:
            enabled = await self.hass.states.get(self.heating_enabled_entity)
            required = await self.hass.states.get(self.heating_required_entity)
            boiler = await self.hass.states.get(self.config.boiler_switch_entity)
            if enabled is None or required is None or boiler is None:
                return

            if enabled.state == required.state == "on" and boiler.state == "off":
                service, state = "turn_on", "on"
            elif boiler.state == "on" and "off" in (enabled.state, required.state):
                service, state = "turn_off", "off"
            else:
                return

            await self.hass.services.call(
                "switch", service, target={"entity_id": self.config.boiler_switch_entity}
            )
            self.log.info("Turned boiler %s", state)

        await self.notify(f"🌡️Boiler turned {state}")

    async def notify(self, message: str) -> None:
        targets = self.config.notify_targets
        if targets:
            try:
                await self.hass.services.call(
                    "notify", "send_message", {"message": message},
                    target={"entity_id": targets},
                )
            except Exception:
                self.log.exception("Could not send heating notification")

    async def read_temperature(self, entity_id: str | None) -> float | None:
        reading = await self.hass.states.get(entity_id) if entity_id else None
        return self.parse_temperature(reading.state if reading else None)

    @staticmethod
    def parse_temperature(value: str | None) -> float | None:
        try:
            temperature = float(value)
        except (TypeError, ValueError):
            return None
        return temperature if math.isfinite(temperature) else None

    async def update_boiler_temp(self, *_):
        enabled = await self.hass.states.get(self.heating_enabled_entity)
        required = await self.hass.states.get(self.heating_required_entity)
        if enabled is None or required is None or enabled.state != "on" or required.state != "on":
            return

        return_temp = await self.read_temperature(self.config.boiler_return_temp_sensor)
        desired_temp = await self.read_temperature(self.config.boiler_target_temp_input)
        if return_temp is None or desired_temp is None:
            return

        if int(return_temp) + 3 < int(desired_temp):
            await self.hass.services.call("mqtt", "publish", {
                "topic": self.config.mqtt_topic,
                "payload": f"auto;{desired_temp};-;-;0;0;0;0;0;0",
                "qos": 1,
                "retain": True,
            })

    def make_room_sensor_listener(self, trv, updater):
        async def on_change(_entity, old, new):
            availability_changed = (
                (self.parse_temperature(old) is None) != (self.parse_temperature(new) is None)
            )
            if availability_changed or (trv.update_on_sensor_change and old != new):
                await updater()
        return on_change

    def make_trv_updater(self, trv, entities: TRVEntities):
        async def updater(*_):
            try:
                room_temp = await self.read_temperature(trv.temp_sensor)
                temperature = room_temp
                if temperature is None:
                    temperature = await self.read_temperature(entities.local_temp_sensor)

                if temperature is not None:
                    value = round(temperature * 100) if entities.use_centidegrees else temperature
                    await self.hass.services.call(
                        "number", "set_value", {"value": value},
                        target={"entity_id": entities.external_temp_input},
                    )
                    self.log.info("Updated %s to %s using %s", entities.external_temp_input, value,
                                  trv.temp_sensor if room_temp is not None else entities.local_temp_sensor)

                if entities.temperature_source_entity:
                    source = await self.hass.states.get(entities.temperature_source_entity)
                    option = "local_temperature" if room_temp is None else "remote_temperature"
                    if source and source.state != option and option in source.attributes.get("options", []):
                        await self.hass.services.call(
                            "select", "select_option", {"option": option},
                            target={"entity_id": entities.temperature_source_entity},
                        )
            except Exception:
                self.log.exception("Could not update external temperature for %s", entities.external_temp_input)
        return updater
