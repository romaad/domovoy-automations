"""Apply recurring setpoints in Domovoy's configured local time zone."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime

from domovoy.mixins.dashboard import WeeklySetpoint, setpoint_rule
from domovoy.plugins.hass.exceptions import HassError


class TRVSchedule:
    def __init__(
        self, entries: Sequence[WeeklySetpoint], entities: Sequence[str], hass, log, now: Callable[[], datetime],
        *, notify: Callable[[str], Awaitable[None]] | None = None,
    ):
        self.notify = notify
        self.entries = []
        for index, entry in enumerate(entries, 1):
            if not entry.get("enabled", True):
                continue
            at, date, days = setpoint_rule(entry)
            targets = entry["targets"] if "targets" in entry else dict.fromkeys(entities, entry["temperature"])
            name = re.sub(r"\bschedule\b", "", entry.get("name", ""), flags=re.IGNORECASE)
            name = " ".join(name.split()).strip(" :-–—") or str(index)
            self.entries.append((index, name, at, date, days, targets))
        self.hass = hass
        self.log = log
        self.now = now
        self.date = None
        self.applied: set[str] = set()
        self.lock = asyncio.Lock()

    async def tick(self):
        async with self.lock:
            now = self.now()
            if now.date() != self.date:
                self.date = now.date()
                self.applied.clear()
            minute = now.strftime("%H:%M")
            if minute in self.applied:
                return
            # Later matching rows override only the thermostats they specify.
            targets = {}
            for index, name, at, date, days, settings in self.entries:
                if at == minute and (date is None or date == now.day) and (not days or now.weekday() in days):
                    for entity, temperature in settings.items():
                        targets[entity] = (index, name, temperature)
            if not targets:
                return
            self.applied.add(minute)
            summaries = {}
            for entity, (index, name, temperature) in targets.items():
                result = await self.apply_target(entity, temperature)
                summaries.setdefault((index, name), []).append(result)
            if self.notify:
                for (_, name), details in summaries.items():
                    await self.notify(f"Schedule {name} is being executed to set {', '.join(details)}.")

    async def apply_target(self, entity: str, temperature: float) -> str:
        label = entity.removeprefix("climate.").replace("_", " ")
        unit = "°C"
        try:
            state = await self.hass.states.get(entity)
            attrs = state.attributes if state else {}
            label = (attrs.get("friendly_name") or label).replace("_", " ")
            label = re.sub(r"\btrv\b", "TRV", label, flags=re.IGNORECASE)
            label = label[:1].upper() + label[1:]
            unit = attrs.get("temperature_unit") or attrs.get("unit_of_measurement") or unit
            detail = f"{label} to {temperature:g}{unit}"
            if state is None or state.state in {"unknown", "unavailable"}:
                self.log.warning("Skipped scheduled setpoint for unavailable thermostat %s", entity)
                return f"{detail} (skipped, unavailable)"
            if temperature == attrs.get("temperature"):
                return detail
            minimum, maximum = attrs.get("min_temp"), attrs.get("max_temp")
            if (
                isinstance(minimum, (int, float)) and temperature < minimum
                or isinstance(maximum, (int, float)) and temperature > maximum
            ):
                self.log.warning("Scheduled temperature %s is outside the supported range for %s", temperature, entity)
                return f"{detail} (skipped, out of range)"
            await self.hass.services.call(
                "climate", "set_temperature", {"temperature": temperature}, target={"entity_id": entity},
            )
            self.log.info("Set scheduled target for %s to %s", entity, temperature)
            return detail
        except HassError:
            self.log.exception("Could not set scheduled target for %s", entity)
            return f"{label} to {temperature:g}{unit} (failed)"
