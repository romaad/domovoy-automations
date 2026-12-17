import os

from pydantic import BaseModel, Field

from apps.heating_control import HeatingController
from apps.heating_artifacts import heating_artifacts
from domovoy.applications import AppBase
from domovoy.lovelace import DashboardSpec, ManagedCard
from domovoy.applications.registration import register_app


class TRVConfig(BaseModel):
    climate_entity: str = Field(json_schema_extra={"entity_domain": "climate", "label": "Radiator thermostat"})
    temp_sensor: str = Field(json_schema_extra={"entity_domain": "sensor", "label": "Room temperature sensor"})
    update_interval_seconds: int = Field(gt=0, json_schema_extra={"dashboard_control": "interval", "label": "Refresh interval (minutes)"})
    update_on_sensor_change: bool = Field(False, json_schema_extra={"dashboard_control": "boolean", "label": "Send on room temperature changes"})


class HeatingConfig(BaseModel):
    boiler_switch_entity: str = Field("switch.boiler_rt_switch", json_schema_extra={"entity_domain": "switch", "label": "Boiler switch"})
    notify_targets: list[str] = Field(
        default_factory=lambda: [
            "notify.example_recipient_2",
            "notify.example_recipient_1",
        ],
        json_schema_extra={
            "entity_domain": "notify",
            "label": "Notification recipients",
            "legacy_slots": ["notify_target", "notify_target_extra"],
        },
    )
    boiler_return_temp_sensor: str = Field(
        "sensor.ebusd_bai_returntemp_temp", json_schema_extra={"entity_domain": "sensor", "label": "Boiler return sensor"}
    )
    boiler_target_temp_input: str = Field(
        "input_number.boiler_desired_flow_temperature", json_schema_extra={"entity_domain": "input_number", "label": "Flow temperature setpoint"}
    )
    mqtt_topic: str = "ebusd/bai/SetMode/set"
    boiler_update_interval_seconds: int = 600

    trvs: list[TRVConfig] = Field(default_factory=list, json_schema_extra={"item_group": "TRV"})


    demand_thermostats: list[str] = Field(
        default_factory=list,
        json_schema_extra={"entity_domain": "climate", "label": "Thermostats that can request heat"},
    )


class HeatingControlApp(AppBase[HeatingConfig]):
    @property
    def artifacts(self):
        return heating_artifacts(self.config.demand_thermostats or None)

    async def initialize(self):
        async def publish(config, report):
            await self.hass.dashboards.publish(
                DashboardSpec(url_path="domovoy-heating", title="Home Heating", icon="mdi:radiator", config=config),
                (ManagedCard(
                    dashboard_paths=("dashboard-heating", "domovoy-heating"),
                    card_type=report["type"], title=report["title"],
                    properties={"content": report["content"]},
                ),),
            )

        self.hass.publish_heating_dashboard = publish
        self.controller = HeatingController(self.config, self.hass, self.callbacks, self.log, self.artifact_entities)
        await self.controller.initialize()


register_app(
    app_class=HeatingControlApp,
    app_name="home_heating_control",
    config=HeatingConfig(
        demand_thermostats=[value.strip() for value in os.environ.get("DOMOVOY_DEMAND_THERMOSTATS", "").split(",") if value.strip()],
        trvs=[
        TRVConfig(
            temp_sensor="sensor.living_room_t1_temperature",
            update_interval_seconds=1800,
            climate_entity="climate.trv_dining_table",
        ),
        TRVConfig(
            temp_sensor="sensor.living_room_t1_temperature",
            update_interval_seconds=300,
            climate_entity="climate.living_room_window_trv",
        ),
        TRVConfig(
            temp_sensor="sensor.office_t1_temperature",
            update_interval_seconds=1800,
            climate_entity="climate.office_trv",
            update_on_sensor_change=True,
        ),
        TRVConfig(
            temp_sensor="sensor.bedroom_t1_temperature",
            climate_entity="climate.main_bed_trv",
            update_interval_seconds=1800,
        ),
        ],
    ),
)
